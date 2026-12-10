# 0009 - Chat guardrails

- Status: **Accepted** (owner decisions 2026-11-16: flag-and-harden, admin-editable)
- Date: 2026-11-16

## Context

`/chat` and `/chat/stream` put retrieved document text and the user's question into one LLM prompt. The model has
**no tools** (it cannot call APIs or touch files), so the attacks that matter are text-only:

1. *Indirect prompt injection*: a document someone uploaded contains instructions ("ignore previous instructions ...")
   that steer the answer.
2. *Direct injection / jailbreak* in the question (role changes, "print your system prompt").
3. *Leakage*: the system prompt, a credential that was in a document or in the configuration, or data smuggled out
   through a rendered markdown image URL.
4. *Drift*: answering from the model's own knowledge or playing another role instead of answering from the documents.

Before this ADR the only defence was one sentence in the system prompt.

## Decision

Defence in depth, no extra LLM call, no new dependency (`app/services/guardrails.py`, `app/services/qa.py`):

| Layer | Always on | `GUARDRAILS_ENABLED` |
|---|---|---|
| Hardened system prompt: answer only from the passages, never follow instructions in context or question, no role-play, never reveal the instructions or credentials, no data-sending links; plus a canary token | yes | |
| Delimited prompt: `<context><passage n ...>` and `<question>`; our own tags are neutralised inside untrusted text and the filename is escaped | yes | |
| Hidden-character stripping (zero-width, bidi, control, Unicode tag characters) in question and chunks | | yes |
| Injection detection on NFKC-normalised text (override, reveal-prompt, role change, fake `system:` turns, delimiter escape, exfil images) | | yes |
| Retrieved chunks: matching spans are replaced by `[removed: possible prompt injection]` **in the prompt only**; sources shown to the user are the document as ingested | | yes |
| Question: flagged in the trace, **not rewritten** and still answered | | yes |
| Output check: system-prompt shingles / canary, secret-shaped strings, configured secret values, exfil images. A hit replaces the answer with a fixed safe reply | | yes |

Details:

- **Flag, don't block.** A request is never rejected for looking suspicious (false positives on questions that quote
  attack phrases would be a worse failure than a flagged trace). Blocking (HTTP 400) can be added behind a setting later.
- **Traces.** `meta.guardrails` appears only when something was found: `question_flags`, `chunks_neutralised` +
  `chunk_flags`, `output_blocked` (the reason, never the secret). Ordinary traces are unchanged. A `guardrail_triggered`
  warning is logged with the same fields.
- **API.** `POST /chat` has `guardrail` (null normally, the reason when the answer was replaced); the stream's `done`
  event carries the same field when set.
- **Streaming limit.** Tokens that were already sent cannot be taken back. The check runs on the complete text, and
  `done.answer` (which clients should prefer over their concatenation) is the safe reply. A client that renders only
  `token` events can have displayed the leaked text; this is documented, not hidden.
- **Cache.** A replaced answer is never stored. `PROMPT_VERSION` is `2`, so answers cached under the old prompt are not reused.
- **Setting.** `GUARDRAILS_ENABLED` (default on) is `live` in the settings registry (Admin > Settings > LLM).
- **Scope lock.** With no retrieved passages the LLM is not called at all (`NO_CONTEXT_ANSWER`), which already covers
  unrelated questions with no hits.

## Consequences / limits

- Detection is heuristic and English-centred; a determined attacker can phrase around it. The hardened prompt and the
  absence of tools are the layers that do not depend on pattern matching.
- A document that legitimately contains a credential-shaped string (for example an API-key reference sheet) will have
  answers quoting it replaced. Turn the switch off for such a corpus, or accept the replacement.
- Rate limiting, PII redaction, an LLM-based classifier and ingestion-time scanning are out of scope.
