# 0010 - Chat conversations and follow-ups

- Status: **Accepted** (owner decisions 2026-12-07: server-side storage per user, multi-turn context)
- Date: 2026-12-10

## Context

The Chat page held one question and one answer: a new question replaced the last, and a follow-up such as "what about
section 4?" was retrieved and answered with no idea what it referred to.

## Decision

- **Storage:** Postgres tables `conversations` and `messages` (migration 0011). Owner = `(user_id, api_key_id)`;
  anything else is `404`. No new permission: `chat:use` covers it.
- **Writing:** the client sends `conversation_id`; the server appends question and answer together once the answer is
  complete. Failures and cancellations store nothing, so a thread never ends half-way.
- **Follow-ups:** the last `CHAT_HISTORY_TURNS` pairs (a) feed one small LLM call that rewrites the question into a
  standalone retrieval query and (b) go into the answer prompt in a `<history>` block. A failed rewrite falls back to
  the question as typed.
- **Safety:** history is untrusted text. It gets the ADR-0009 treatment (delimiters escaped, injected instructions
  neutralised), old `[n]` markers are removed, and the system prompt says facts come from this turn's passages.
- **Cache:** unchanged. The answer key hashes the whole user prompt, so history is part of it.

## Rejected

- *Browser-only history*: lost across devices, and the server could not build follow-up context itself.
- *Client sends the history*: lets a caller forge "earlier answers", and every client would reimplement it.
- *Retrieve with the raw follow-up, or with all questions concatenated*: no extra call, but pronouns retrieve badly and
  old topics pollute the query.

## Consequences

- A follow-up costs one more LLM call and its latency before the first token.
- Stored sources keep passage text; deleting a document does not scrub old conversations. There is no automatic expiry.
- Not included: sharing, search across history, export.
