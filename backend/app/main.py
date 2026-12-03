"""The Render backend's HTTP API (T025, T026; D036, D038; docs/RENDER_SETUP.md, handoff
sections 7-9).

- GET /healthz: alive; no provider call, no secrets. An outside pinger calls it every 10
  minutes so the free service does not sleep (D038).
- GET /readyz: whether dialogue can be served as configured; live dialogue needs the key, a
  knowledge artifact made for this deployment and a price for each model (otherwise 503,
  never ungrounded or unpriced replies).
- GET /v1/auth: 200 if the bearer is accepted (the game checks a pasted playtest code).
- POST /v1/dialogue: one guest reply (bar_cadenza.ai.server.handle), for the developer token
  (DEV_TOKEN) or a playtest code (app/access.py).
- POST /v1/memory/summarize (T027): the guest's memory after a visit
  (bar_cadenza.ai.memory.handle_summary): the same access, budget and Ledger; nothing stored.
- POST /v1/evaluate (T029): how the player talked with the guest
  (bar_cadenza.ai.rapport.handle_rapport), likewise.

With LIVE_AI_ENABLED off (the default) the guests' authored lines answer through the mock: no
paid call at all. On, the OpenAI model answers with vector retrieval, spending at most
DAILY_BUDGET_USD a UTC day (default 0: nothing), at most TESTER_DAILY_USD of it for each
playtest code, with MAX_CONCURRENT requests at once. A request sent again with the same ID
and body (the game's Retry) gets the first one's reply at no cost while it is kept (`Ledger`).
Logs hold status codes, testers' labels, token counts and spending, never dialogue.

ponytail: the allowance and the kept replies live in process memory (D038: no operational
store; the pinger keeps the process awake), so a restart (a deploy, or Render's own) starts
the day's count again. The OpenAI project's budget limit is the hard backstop; durable counts
need an external store (docs/RENDER_RAG_HANDOFF.md section 8).

Run locally: cd backend && uv run --env-file ../.env uvicorn app.main:create_app --factory
"""

import asyncio
import hashlib
import json
import logging
import math
import os
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool

from app import load_catalogue
from app.access import DEV, Access
from app.knowledge import ARTIFACT, ArtifactError, Knowledge, read
from app.provider import PRICES, embedder, generator, judge, metered, summarizer, worst_case
from bar_cadenza.ai.dialogue import DialogueContext, ErrorCode, ErrorResponse
from bar_cadenza.ai.memory import handle_summary, mock_summaries
from bar_cadenza.ai.mock import MockGuest
from bar_cadenza.ai.rapport import handle_rapport, mock_rapports
from bar_cadenza.ai.server import MAX_BODY, PROMPT_VERSION, STATUS, handle
from bar_cadenza.persistence.saves import CONTENT_VERSION

log = logging.getLogger("bar_cadenza.backend")
RESULT_TTL_S = 600  # a reply kept for a Retry (the user's choice, 2026-12-02)
Answer = tuple[int, bytes]  # HTTP status, body


class Allowance:
    """Paid spending, in USD a UTC day, overall and for each tester, and requests at once. A
    request reserves the most it can cost before any paid call (`take`); afterwards the
    reservation becomes what OpenAI billed, or stays whole when that is not known (`settle`,
    conservative). So the day's spending never passes `daily_usd`, nor a tester's
    `tester_usd`."""

    def __init__(
        self,
        daily_usd: float,
        reserve_usd: float,
        at_once: int,
        today: Callable[[], date] | None = None,
        tester_usd: float = math.inf,
    ):
        self.daily, self.reserve, self.tester = daily_usd, reserve_usd, tester_usd
        self.today = today or (lambda: datetime.now(UTC).date())
        self.day, self.spent = None, 0.0
        self.by: dict[str, float] = {}  # today's spending of each tester
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(max(at_once, 1))

    def take(self, tester: str | None = None) -> ErrorCode | None:
        """None if a request may go ahead (call `settle` after); else why not. `tester`
        None: only the day's budget applies (the developer)."""
        with self._lock:
            if self.day != (today := self.today()):
                self.day, self.spent, self.by = today, 0.0, {}
            mine = self.by.get(tester, 0.0) + self.reserve
            if self.spent + self.reserve > self.daily or (tester and mine > self.tester):
                return ErrorCode.BUDGET_EXHAUSTED
            if not self._slots.acquire(blocking=False):
                return ErrorCode.RATE_LIMITED
            self.spent += self.reserve
            if tester:
                self.by[tester] = mine
        return None

    def settle(self, billed: float | None, tester: str | None = None) -> None:
        """The request is over: `billed` USD, or None if unknown (the reservation stays)."""
        with self._lock:
            if billed is not None:
                self.spent = max(0.0, self.spent - self.reserve + billed)
                if tester:
                    self.by[tester] = max(0.0, self.by.get(tester, 0.0) - self.reserve + billed)
        self._slots.release()


class Ledger:
    """Each tester's recent requests by ID (T026, handoff section 8). One sent again with the
    same body waits for the first, or gets its reply while that is kept (`ttl_s`), and costs
    nothing; the same ID with another body is refused. A request that failed is forgotten, so
    a Retry asks again. In memory: after a restart a request sent again is answered anew (a
    new paid call, only on the player's explicit Retry)."""

    def __init__(self, ttl_s: float = RESULT_TTL_S, clock: Callable[[], float] = time.monotonic):
        self.ttl_s, self.clock = ttl_s, clock
        self._kept: dict[tuple[str, str], tuple[str, asyncio.Future, float]] = {}

    async def once(self, tester: str, body: bytes, answer: Callable[[], Awaitable[Answer]]):
        now = self.clock()
        for key in [k for k, (_, _, until) in self._kept.items() if until <= now]:
            del self._kept[key]
        try:
            request_id = json.loads(body)["request_id"]
        except ValueError, TypeError, KeyError:
            request_id = None
        if not isinstance(request_id, str):
            return await answer()  # not a request: `handle` refuses it
        key, digest = (tester, request_id), hashlib.sha256(body).hexdigest()
        if kept := self._kept.get(key):
            if kept[0] != digest:
                return _failure(ErrorCode.INVALID_CONTEXT)
            return await asyncio.shield(kept[1])
        future = asyncio.get_running_loop().create_future()
        self._kept[key] = (digest, future, math.inf)  # in flight: kept until it ends
        result = _failure(ErrorCode.PROVIDER_UNAVAILABLE)
        try:
            result = await answer()
        finally:
            future.set_result(result)
            if result[0] == 200:
                self._kept[key] = (digest, future, self.clock() + self.ttl_s)
            else:
                del self._kept[key]
        return result


def _answer(status: int, body: bytes | str) -> Response:
    return Response(body, status_code=status, media_type="application/json")


def _failure(code: ErrorCode) -> Answer:
    return STATUS[code], ErrorResponse(error=code).model_dump_json().encode()


def _error(code: ErrorCode) -> Response:
    return _answer(*_failure(code))


def create_app(
    env: Mapping[str, str] = os.environ, client=None, artifact: Path = ARTIFACT
) -> FastAPI:
    """The app for these settings (.env.example). `client` replaces the OpenAI client in
    tests."""
    logging.basicConfig(level=logging.INFO)
    catalogue = load_catalogue()
    live = env.get("LIVE_AI_ENABLED", "").strip().lower() == "true"
    access = Access(env.get("DEV_TOKEN", ""), env.get("PLAYTEST_CODES", ""))
    key = env.get("OPENAI_API_KEY", "").strip()
    llm = env.get("LLM_MODEL", "gpt-6.1-terra")
    embedding = env.get("EMBEDDING_MODEL", "text-embedding-3-small")
    max_output_tokens = int(env.get("MAX_OUTPUT_TOKENS", "1000"))
    budget = float(env.get("DAILY_BUDGET_USD", "0"))
    index = pricing = "ok"
    try:
        checked = read(artifact, catalogue, embedding)
    except ArtifactError as exc:
        checked, index = None, str(exc)
    if unpriced := [m for m in (llm, embedding) if m not in PRICES]:
        pricing = f"no price for {', '.join(unpriced)} (app/provider.py PRICES)"
    knowledge = generate = summarize = evaluate = allowance = None
    if live and checked and not unpriced and (key or client):
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=key, timeout=30, max_retries=0)
        knowledge = Knowledge(checked, embedder(client, embedding))
        effort = env.get("LLM_REASONING_EFFORT", "low")
        generate = generator(client, llm, effort, max_output_tokens)
        summarize = summarizer(client, llm, effort, max_output_tokens)
        evaluate = judge(client, llm, effort, max_output_tokens)
        # A summary's or a rapport's input has the same bound and no embedding: this covers both.
        reserve = worst_case(llm, embedding, max_output_tokens)
        at_once, each = int(env.get("MAX_CONCURRENT", "2")), env.get("TESTER_DAILY_USD", "1")
        allowance = Allowance(budget, reserve, at_once, tester_usd=float(each))
    mock = MockGuest(catalogue)
    ledger = Ledger()

    def mock_generate(context: DialogueContext) -> str:
        return mock.reply(context).model_dump_json()

    def mock_dialogue(body: bytes) -> Answer:
        return handle(body, catalogue, CONTENT_VERSION, mock_generate, "mock")

    def live_dialogue(body: bytes) -> Answer:
        return handle(
            body, catalogue, CONTENT_VERSION, generate, "live", knowledge.retrieve, knowledge.match
        )

    def live_memory(body: bytes) -> Answer:
        return handle_summary(body, catalogue, CONTENT_VERSION, summarize, "live")

    def live_rapport(body: bytes) -> Answer:
        return handle_rapport(body, catalogue, CONTENT_VERSION, evaluate, "live")

    routes = {  # what: (mock, live)
        "dialogue": (mock_dialogue, live_dialogue),
        "memory": (mock_summaries(catalogue, CONTENT_VERSION), live_memory),
        "rapport": (mock_rapports(catalogue, CONTENT_VERSION), live_rapport),
    }

    async def reply(tester: str, body: bytes, what: str) -> Answer:
        mock_call, live_call = routes[what]
        if not live:
            status, answer = await run_in_threadpool(mock_call, body)
            log.info("%s answered %d for %s", what, status, tester)
            return status, answer
        if generate is None:
            return _failure(ErrorCode.PROVIDER_UNAVAILABLE)  # not ready: see /readyz
        limited = None if tester == DEV else tester  # the developer: the day's budget only
        if why := allowance.take(limited):
            log.info("%s refused (%s) for %s", what, why, tester)
            return _failure(why)
        billed = None  # unknown unless the request ends normally
        try:
            (status, answer), billed = await run_in_threadpool(metered, lambda: live_call(body))
        finally:
            # A provider failure (503) may have been billed without a usage report.
            allowance.settle(None if billed is None or status == 503 else billed, limited)
        log.info(
            "%s answered %d for %s; billed $%.4f; today $%.4f of $%.2f",
            what,
            status,
            tester,
            billed,
            allowance.spent,
            allowance.daily,
        )
        return status, answer

    ready = not live or generate is not None
    log.info("dialogue %s; knowledge %s; pricing %s", "live" if live else "mock", index, pricing)
    app = FastAPI(title="Bar Cadenza AI", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> Response:
        state = {
            "ready": ready,
            "mode": "live" if live else "mock",
            "knowledge": index,
            "pricing": pricing,
            "content_version": CONTENT_VERSION,
            "prompt_version": PROMPT_VERSION,
        }
        return _answer(200 if ready else 503, json.dumps(state))

    @app.get("/v1/auth")
    def auth(request: Request) -> Response:
        if access.tester(request.headers.get("authorization", "")) is None:
            return _error(ErrorCode.UNAUTHORIZED)
        return _answer(200, '{"ok": true}')

    async def route(request: Request, what: str) -> Response:
        tester = access.tester(request.headers.get("authorization", ""))
        if tester is None:
            return _error(ErrorCode.UNAUTHORIZED)
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                return _error(ErrorCode.INVALID_CONTEXT)
        return _answer(*await ledger.once(tester, body, lambda: reply(tester, body, what)))

    @app.post("/v1/dialogue")
    async def dialogue(request: Request) -> Response:
        return await route(request, "dialogue")

    @app.post("/v1/memory/summarize")
    async def memory(request: Request) -> Response:
        return await route(request, "memory")

    @app.post("/v1/evaluate")
    async def rapport(request: Request) -> Response:
        return await route(request, "rapport")

    return app
