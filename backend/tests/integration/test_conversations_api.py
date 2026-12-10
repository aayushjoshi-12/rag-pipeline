"""Conversations (ticket 66): real Postgres, fake store/embedder/LLM."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from app.db.models import Conversation, Message, Trace
from app.services import conversations
from app.services.llm import Completion
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from tests.fakes import FakeEmbedder, FakeLLM, HitStore, api_client, hit, make_doc, make_settings
from tests.integration.test_auth_api import ALL, Env, env  # noqa: F401  # pytest fixture


class ThreadLLM(FakeLLM):
    """Answers both calls of a follow-up: the rewrite (``complete``) and the answer (either method)."""

    def __init__(self) -> None:
        super().__init__()
        self.rewrites: list[str] = []

    def complete(self, system: str, user: str) -> Completion:
        if "standalone search query" in system:
            self.rewrites.append(user)
            return Completion("late fee grace period", 20, 4, 0.001)
        return super().complete(system, user)

    def stream(self, system: str, user: str) -> Iterator[str | Completion]:
        done = super().complete(system, user)
        yield done.text
        yield done


class RecordingEmbedder(FakeEmbedder):
    def __init__(self) -> None:
        super().__init__()
        self.queries: list[str] = []

    def embed_query(self, text: str) -> list[float]:
        self.queries.append(text)
        return super().embed_query(text)


@pytest.fixture
async def ctx(db_session: AsyncSession) -> AsyncIterator[dict[str, Any]]:
    doc = await make_doc(db_session, "fees.pdf")
    await db_session.execute(delete(Conversation))  # the test database is shared by the run
    await db_session.commit()
    state: dict[str, Any] = {
        "llm": ThreadLLM(),
        "embedder": RecordingEmbedder(),
        "settings": make_settings(),
        "s": db_session,
    }
    store = HitStore([hit(doc, 0, "The late fee is 5% after 15 days.")])
    async with api_client(
        db_session,
        settings=lambda: state["settings"],
        embedder_dep=lambda: state["embedder"],
        store=lambda: store,
        llm_dep=lambda: state["llm"],
    ) as c:
        state["c"] = c
        yield state


async def _new(ctx: dict[str, Any], **body: Any) -> str:
    r = await ctx["c"].post("/v1/conversations", json=body)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def _ask(ctx: dict[str, Any], path: str, question: str, cid: str) -> dict[str, Any]:
    r = await ctx["c"].post(path, json={"question": question, "conversation_id": cid})
    assert r.status_code == 200, r.text
    if path.endswith("stream"):
        frame = r.text.strip().split("\n\n")[-1]
        assert frame.startswith("event: done")
        return dict(json.loads(frame.split("data: ", 1)[1]))
    return dict(r.json())


@pytest.mark.parametrize("path", ["/v1/chat", "/v1/chat/stream"])
async def test_follow_up_uses_history_and_both_turns_are_saved(ctx: dict[str, Any], path: str) -> None:
    cid = await _new(ctx)
    assert (await _ask(ctx, path, "What is the late fee?", cid))["saved"] is True
    assert ctx["llm"].rewrites == []  # no history, no extra call
    assert (await _ask(ctx, path, "and the grace period?", cid))["saved"] is True

    assert ctx["embedder"].queries == ["What is the late fee?", "late fee grace period"]
    prompt = ctx["llm"].prompts[-1]
    assert "<previous_question>\nWhat is the late fee?" in prompt
    assert "<question>\nand the grace period?" in prompt

    body = (await ctx["c"].get(f"/v1/conversations/{cid}")).json()
    assert body["title"] == "What is the late fee?"
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user", "assistant"]
    assert body["messages"][3]["sources"][0]["filename"] == "fees.pdf"

    trace = await ctx["s"].get(Trace, uuid.UUID(body["messages"][3]["trace_id"]))
    assert trace.meta["condense"]["rewritten"] is True
    assert (trace.prompt_tokens, trace.completion_tokens) == (140, 13)
    assert trace.cost_usd == pytest.approx(0.0133)


async def test_history_turns_zero_keeps_each_question_alone(ctx: dict[str, Any]) -> None:
    ctx["settings"] = make_settings(chat_history_turns=0)
    cid = await _new(ctx)
    await _ask(ctx, "/v1/chat", "one?", cid)
    await _ask(ctx, "/v1/chat", "two?", cid)
    assert ctx["llm"].rewrites == [] and "<history>" not in ctx["llm"].prompts[-1]


async def test_list_rename_delete(ctx: dict[str, Any]) -> None:
    first, second = await _new(ctx, title="first"), await _new(ctx, title="second")
    await _ask(ctx, "/v1/chat", "bump", first)  # activity moves it to the top
    c = ctx["c"]
    assert [x["id"] for x in (await c.get("/v1/conversations")).json()] == [first, second]
    assert (await c.patch(f"/v1/conversations/{first}", json={"title": " Fees "})).json()["title"] == "Fees"
    assert (await c.patch(f"/v1/conversations/{first}", json={"title": "  "})).status_code == 422
    assert (await c.delete(f"/v1/conversations/{first}")).status_code == 204
    assert (await c.get(f"/v1/conversations/{first}")).status_code == 404
    assert await ctx["s"].scalar(select(func.count()).select_from(Message)) == 0


@pytest.mark.parametrize("path", ["/v1/chat", "/v1/chat/stream"])
async def test_unknown_conversation_is_404_before_any_llm_call(ctx: dict[str, Any], path: str) -> None:
    r = await ctx["c"].post(path, json={"question": "q", "conversation_id": str(uuid.uuid4())})
    assert r.status_code == 404
    assert ctx["llm"].calls == 0


async def test_save_failure_still_returns_the_answer(ctx: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    cid = await _new(ctx)

    async def gone(*args: Any, **kwargs: Any) -> None:
        return None

    real = conversations.get
    calls = 0

    async def deleted_after_load(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        return await (real if calls == 1 else gone)(*args, **kwargs)

    monkeypatch.setattr(conversations, "get", deleted_after_load)
    body = await _ask(ctx, "/v1/chat", "q?", cid)
    assert body["answer"] and body["saved"] is False


async def test_conversations_are_private_to_their_owner(env: Env) -> None:  # noqa: F811
    c = env.client
    _, alice = await env.make_user(ALL)
    _, bob = await env.make_user(ALL)  # same permissions, even admin ones: still not his
    cid = (await c.post("/v1/conversations", headers=alice, json={"title": "mine"})).json()["id"]
    role = (await c.post("/v1/roles", headers=alice, json={"name": "chatter", "permissions": ["chat:use"]})).json()
    key = (await c.post("/v1/api-keys", headers=alice, json={"name": "bot", "role_id": role["id"]})).json()["key"]
    for other in (bob, {"X-API-Key": key}):  # Alice's own API key is a separate owner too
        assert (await c.get("/v1/conversations", headers=other)).json() == []
        for method, body in (("GET", None), ("PATCH", {"title": "x"}), ("DELETE", None)):
            r = await c.request(method, f"/v1/conversations/{cid}", headers=other, json=body)
            assert r.status_code == 404, (method, r.text)
        for path in ("/v1/chat", "/v1/chat/stream"):
            r = await c.post(path, headers=other, json={"question": "q", "conversation_id": cid})
            assert r.status_code == 404, r.text
    assert [x["title"] for x in (await c.get("/v1/conversations", headers=alice)).json()] == ["mine"]
