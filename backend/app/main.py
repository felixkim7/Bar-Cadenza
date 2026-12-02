"""The Render backend's HTTP API (T025; D036; docs/RENDER_SETUP.md, handoff sections 7-9).

- GET /healthz: alive; no provider call, no secrets.
- GET /readyz: whether dialogue can be served as configured; live dialogue needs the key, a
  knowledge artifact made for this deployment and a price for each model (otherwise 503,
  never ungrounded or unpriced replies).
- POST /v1/dialogue: one guest reply (bar_cadenza.ai.server.handle), for the developer token
  (DEV_TOKEN) only.

With LIVE_AI_ENABLED off (the default) the guests' authored lines answer through the mock: no
paid call at all. On, the OpenAI model answers with vector retrieval, spending at most
DAILY_BUDGET_USD a UTC day (default 0: nothing) with MAX_CONCURRENT requests at once. Logs
hold status codes, token counts and the day's spending, never dialogue.

ponytail: the allowance lives in process memory and restarts with the process (a free service
sleeps after 15 idle minutes), so it bounds a day only while awake; T026 moves quotas and the
budget to a durable store (O013) before the endpoint goes to anyone but the developer. The
OpenAI project's budget limit is the hard backstop meanwhile.

Run locally: cd backend && uv run --env-file ../.env uvicorn app.main:create_app --factory
"""

import hmac
import json
import logging
import os
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool

from app import load_catalogue
from app.knowledge import ARTIFACT, ArtifactError, Knowledge, read
from app.provider import PRICES, embedder, generator, metered, worst_case
from bar_cadenza.ai.dialogue import DialogueContext, ErrorCode, ErrorResponse
from bar_cadenza.ai.mock import MockGuest
from bar_cadenza.ai.server import MAX_BODY, PROMPT_VERSION, STATUS, handle
from bar_cadenza.persistence.saves import CONTENT_VERSION

log = logging.getLogger("bar_cadenza.backend")


class Allowance:
    """Paid spending, in USD a UTC day, and requests at once. A request reserves the most it
    can cost before any paid call (`take`); afterwards the reservation becomes what OpenAI
    billed, or stays whole when that is not known (`settle`, conservative). So the day's
    spending never passes `daily_usd`."""

    def __init__(
        self,
        daily_usd: float,
        reserve_usd: float,
        at_once: int,
        today: Callable[[], date] | None = None,
    ):
        self.daily, self.reserve = daily_usd, reserve_usd
        self.today = today or (lambda: datetime.now(UTC).date())
        self.day, self.spent = None, 0.0
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(max(at_once, 1))

    def take(self) -> ErrorCode | None:
        """None if a request may go ahead (call `settle` after); else why not."""
        with self._lock:
            if self.day != (today := self.today()):
                self.day, self.spent = today, 0.0
            if self.spent + self.reserve > self.daily:
                return ErrorCode.BUDGET_EXHAUSTED
            if not self._slots.acquire(blocking=False):
                return ErrorCode.RATE_LIMITED
            self.spent += self.reserve
        return None

    def settle(self, billed: float | None) -> None:
        """The request is over: `billed` USD, or None if unknown (the reservation stays)."""
        with self._lock:
            if billed is not None:
                self.spent = max(0.0, self.spent - self.reserve + billed)
        self._slots.release()


def _answer(status: int, body: bytes | str) -> Response:
    return Response(body, status_code=status, media_type="application/json")


def _error(code: ErrorCode) -> Response:
    return _answer(STATUS[code], ErrorResponse(error=code).model_dump_json())


def create_app(
    env: Mapping[str, str] = os.environ, client=None, artifact: Path = ARTIFACT
) -> FastAPI:
    """The app for these settings (.env.example). `client` replaces the OpenAI client in
    tests."""
    logging.basicConfig(level=logging.INFO)
    catalogue = load_catalogue()
    live = env.get("LIVE_AI_ENABLED", "").strip().lower() == "true"
    token = env.get("DEV_TOKEN", "").strip()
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
    knowledge = generate = allowance = None
    if live and checked and not unpriced and (key or client):
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=key, timeout=30, max_retries=0)
        knowledge = Knowledge(checked, embedder(client, embedding))
        effort = env.get("LLM_REASONING_EFFORT", "low")
        generate = generator(client, llm, effort, max_output_tokens)
        reserve = worst_case(llm, embedding, max_output_tokens)
        allowance = Allowance(budget, reserve, int(env.get("MAX_CONCURRENT", "2")))
    mock = MockGuest(catalogue)

    def mock_generate(context: DialogueContext) -> str:
        return mock.reply(context).model_dump_json()

    def live_reply(body: bytes) -> tuple[tuple[int, bytes], float]:
        return metered(
            lambda: handle(
                body,
                catalogue,
                CONTENT_VERSION,
                generate,
                "live",
                knowledge.retrieve,
                knowledge.match,
            )
        )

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

    @app.post("/v1/dialogue")
    async def dialogue(request: Request) -> Response:
        sent = request.headers.get("authorization", "").encode()
        if not token or not hmac.compare_digest(sent, f"Bearer {token}".encode()):
            return _error(ErrorCode.UNAUTHORIZED)
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                return _error(ErrorCode.INVALID_CONTEXT)
        if not live:
            status, answer = await run_in_threadpool(
                handle, body, catalogue, CONTENT_VERSION, mock_generate, "mock"
            )
            log.info("dialogue answered %d", status)
            return _answer(status, answer)
        if generate is None:
            return _error(ErrorCode.PROVIDER_UNAVAILABLE)  # not ready: see /readyz
        if why := allowance.take():
            return _error(why)
        billed = None  # unknown unless the request ends normally
        try:
            (status, answer), billed = await run_in_threadpool(live_reply, body)
        finally:
            # A provider failure (503) may have been billed without a usage report.
            allowance.settle(None if billed is None or status == 503 else billed)
        log.info(
            "dialogue answered %d; billed $%.4f; today $%.4f of $%.2f",
            status,
            billed,
            allowance.spent,
            allowance.daily,
        )
        return _answer(status, answer)

    return app
