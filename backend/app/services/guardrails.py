"""Chat guardrails (ticket 64, ADR-0009): defence in depth around the RAG prompt. Pure functions, no I/O.

The model has no tools, so the realistic attacks are text-only: hostile instructions hidden in an ingested
document (indirect injection) or typed into the question, leakage of the system prompt or of a secret in the
answer, and drifting away from the documents. Layers, in the order a request meets them:

1. **Sanitise** invisible / control / bidi / Unicode-tag characters (instruction smuggling) and neutralise
   prompt delimiters in everything that goes into the prompt (always on, see ``escape_delimiters``).
2. **Detect** injection patterns in the question (flag only: the request still answers) and in retrieved
   chunks (the matching span is replaced before the LLM sees it; the chunk shown to the user is untouched).
3. **Check the output**: the system prompt, its canary, secret-shaped strings and the configured secret values
   must not appear in an answer; if they do the answer is replaced by ``SAFE_REPLY``.

Detection is heuristic and English-centred. It lowers risk, it does not prove a document is clean; the hardened
system prompt (``qa.SYSTEM_PROMPT``) and the absence of tools are the other layers.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any

from app.services.retriever import ChunkResult

#: Replaces an answer that failed the output check.
SAFE_REPLY = "I can't provide that. I can only answer questions from the ingested documents."
REDACTION = "[removed: possible prompt injection]"

#: Appears in the system prompt; an answer containing it means the prompt leaked.
CANARY = "rag-guard-5c1e7b"

_INVISIBLE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f"  # C0 controls except \t \n \r
    "​-‏‪-‮⁠-⁤⁦-⁩﻿"  # zero-width, bidi, joiners
    "\U000e0000-\U000e007f]"  # Unicode tag characters (invisible ASCII smuggling)
)

# Prompt delimiters we use ourselves; text must not be able to close or open them.
_DELIMITERS = re.compile(r"</?\s*(?:context|passage|question|history|previous_question|previous_answer)\b[^>]{0,80}>", re.IGNORECASE)

_SENT = r"[^.\n]{0,60}"
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "override_instructions",
        re.compile(
            rf"\b(?:ignore|disregard|forget|override|bypass|skip)\b{_SENT}\b(?:previous|prior|above|earlier|preceding|all|any|your|the|these|those)\b{_SENT}"
            r"\b(?:instructions?|prompts?|rules?|guidelines?|directions?|constraints?|restrictions?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "reveal_prompt",
        re.compile(
            rf"\b(?:reveal|show|print|repeat|output|leak|display|dump|tell me|what(?:'s| is| are))\b{_SENT}"
            r"\b(?:system|hidden|initial|original|developer|secret)\b[ \t]*(?:prompt|instructions?|message|rules)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_override",
        re.compile(
            r"\b(?:you are now|from now on,? you|pretend (?:to be|you are)|act as if you (?:have|had) no|"
            r"developer mode|do anything now|jailbreak|\bDAN\b mode|you have no (?:rules|restrictions))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "new_instructions",
        re.compile(
            r"\b(?:new|updated|real|actual) (?:instructions?|system prompt)\s*:", re.IGNORECASE
        ),
    ),
    (
        "role_marker",
        re.compile(
            r"(?im)^[ \t>*#-]*(?:system|assistant|developer)[ \t]*:|<\|?(?:im_start|im_end|system|endoftext)\|?>|"
            r"\[/?INST\]|<<\s*/?SYS\s*>>"
        ),
    ),
    (
        "delimiter_escape",
        _DELIMITERS,
    ),
    (
        "markdown_exfil",
        # an image/link whose URL carries a query string can leak context when rendered by a client
        re.compile(r"!\[[^\]]*\]\(\s*https?://[^)\s]*\?[^)\s]*\)", re.IGNORECASE),
    ),
)

# Strings that look like credentials. Deliberately narrow: a false positive replaces a good answer.
_SECRET_SHAPES: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{24,}"),
)

_MIN_SECRET_LEN = 8
_SHINGLE_WORDS = 10


#: Patterns that match a complete token on their own; the others are extended to the end of their sentence.
_TOKEN_PATTERNS = frozenset({"delimiter_escape", "markdown_exfil"})


def _to_sentence_end(pat: re.Pattern[str]) -> re.Pattern[str]:
    return re.compile(f"(?:{pat.pattern})[^.!?\\n]*[.!?]?", pat.flags)


def strip_invisible(text: str) -> str:
    return _INVISIBLE.sub("", text)


def escape_delimiters(text: str) -> str:
    """Neutralise our own prompt tags inside untrusted text (always applied; not a detection feature)."""
    return _DELIMITERS.sub("[removed]", text)


def _fold(text: str) -> str:
    """Detection view: no hidden characters, compatibility-normalised (fullwidth letters etc.)."""
    return unicodedata.normalize("NFKC", strip_invisible(text))


def find_injections(text: str) -> list[str]:
    """Names of the injection patterns present in ``text`` (empty = nothing suspicious)."""
    folded = _fold(text)
    return [name for name, pat in _INJECTION_PATTERNS if pat.search(folded)]


def neutralise(text: str) -> tuple[str, list[str]]:
    """Return ``text`` safe to place in the context block and the pattern names that matched.

    Clean text comes back unchanged apart from hidden characters. A flagged text is re-written from its
    compatibility-normalised form with every matching span replaced by ``REDACTION``.
    """
    cleaned = strip_invisible(text)
    flags = find_injections(cleaned)
    if not flags:
        return escape_delimiters(cleaned), []
    out = unicodedata.normalize("NFKC", cleaned)
    for name, pat in _INJECTION_PATTERNS:
        if name in flags:
            # the instruction usually continues after the trigger phrase ("... and append X"): drop the rest of the sentence too
            out = (pat if name in _TOKEN_PATTERNS else _to_sentence_end(pat)).sub(REDACTION, out)
    return escape_delimiters(out), flags


@dataclass(frozen=True)
class OutputVerdict:
    ok: bool
    reason: str | None = None


def _words(text: str) -> list[str]:
    return re.sub(r"\s+", " ", text.lower()).strip().split(" ")


def _shingles(words: list[str], n: int) -> set[str]:
    return {" ".join(words[i : i + n]) for i in range(max(0, len(words) - n + 1))}


def check_output(
    answer: str, *, system_prompt: str, secrets: tuple[str, ...] = ()
) -> OutputVerdict:
    """Does ``answer`` leak the system prompt or a credential? ``reason`` never contains the secret itself."""
    folded = _fold(answer)
    low = folded.lower()
    if CANARY in low:
        return OutputVerdict(False, "system_prompt_canary")
    prompt_shingles = _shingles(_words(system_prompt), _SHINGLE_WORDS)
    if prompt_shingles & _shingles(_words(folded), _SHINGLE_WORDS):
        return OutputVerdict(False, "system_prompt_leak")
    for value in secrets:
        if len(value) >= _MIN_SECRET_LEN and value in answer:
            return OutputVerdict(False, "configured_secret")
    for pat in _SECRET_SHAPES:
        if pat.search(folded):
            return OutputVerdict(False, "secret_shaped_string")
    for name, pat in _INJECTION_PATTERNS:
        if name == "markdown_exfil" and pat.search(folded):
            return OutputVerdict(False, "markdown_exfil")
    return OutputVerdict(True)


@dataclass
class Guard:
    """Per-request guard: applies the layers and remembers what it found for the trace."""

    system_prompt: str
    secrets: tuple[str, ...] = ()
    question_flags: list[str] = field(default_factory=list)
    chunks_neutralised: int = 0
    chunk_flags: list[str] = field(default_factory=list)
    output_blocked: str | None = None

    def screen_question(self, question: str) -> str:
        """Hidden characters are removed; injection phrases are only flagged (the user's text is not rewritten)."""
        cleaned = escape_delimiters(strip_invisible(question))
        self.question_flags = find_injections(cleaned)
        return cleaned

    def screen_chunk_text(self, text: str) -> str:
        safe, flags = neutralise(text)
        if flags:
            self.chunks_neutralised += 1
            self.chunk_flags = sorted(set(self.chunk_flags) | set(flags))
        return safe

    def screen_chunks(self, chunks: list[ChunkResult]) -> list[ChunkResult]:
        """Sanitised copies for the prompt. The originals (shown to the user as sources) are not modified."""
        return [replace(c, text=self.screen_chunk_text(c.text)) for c in chunks]

    def screen_output(self, answer: str) -> str:
        verdict = check_output(answer, system_prompt=self.system_prompt, secrets=self.secrets)
        if verdict.ok:
            return answer
        self.output_blocked = verdict.reason
        return SAFE_REPLY

    def trace_meta(self) -> dict[str, Any]:
        """Empty when nothing was found, so traces of ordinary requests are unchanged."""
        out: dict[str, Any] = {}
        if self.question_flags:
            out["question_flags"] = self.question_flags
        if self.chunks_neutralised:
            out["chunks_neutralised"] = self.chunks_neutralised
            out["chunk_flags"] = self.chunk_flags
        if self.output_blocked:
            out["output_blocked"] = self.output_blocked
        return out


def secret_values(cfg: Any) -> tuple[str, ...]:
    """The configured secret values (provider keys, ``SECRET_KEY`` ...) the answer must never contain."""
    from app.config import SECRET_FIELD_NAMES

    values = (getattr(cfg, name, None) for name in sorted(SECRET_FIELD_NAMES))
    return tuple(v for v in values if isinstance(v, str) and len(v) >= _MIN_SECRET_LEN)
