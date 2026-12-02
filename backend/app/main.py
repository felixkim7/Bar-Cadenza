"""The Render backend's HTTP API (T025; D036; docs/RENDER_SETUP.md, handoff sections 7-9).

- GET /healthz: alive; no provider call, no secrets.
- GET /readyz: whether dialogue can be served as configured; live dialogue needs the key and
  a knowledge artifact made for this deployment (otherwise 503, never ungrounded replies).
- POST /v1/dialogue: one guest reply (bar_cadenza.ai.server.handle), for the developer token
  (DEV_TOKEN) only.

With LIVE_AI_ENABLED off (the default) the guests' authored lines answer through the mock: no
paid call at all. On, the OpenAI model answers with vector retrieval, at most
DAILY_REQUEST_CAP requests a UTC day (default 0: none) and MAX_CONCURRENT at once. Logs hold
status codes and token counts, never dialogue.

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
from app.provider import embedder, generator
from bar_cadenza.ai.dialogue import DialogueContext, ErrorCode, ErrorResponse
from bar_cadenza.ai.mock import MockGuest
from bar_cadenza.ai.server import MAX_BODY, PROMPT_VERSION, STATUS, handle
from bar_cadenza.persistence.saves import CONTENT_VERSION

log = logging.getLogger("bar_cadenza.backend")


class Allowance:
    """Paid dialogue requests: at most `daily` a UTC day and `at_once` together. A request
    counts when it starts, whatever happens after (conservative)."""

    def __init__(self, daily: int, at_once: int, today: Callable[[], date] | None = None):
        self.daily, self.today = daily, today or (lambda: datetime.now(UTC).date())
        self.day, self.used = None, 0
        self._lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(max(at_once, 1))

    def take(self) -> ErrorCode | None:
        """None if a request may go ahead (call `release` after); else why not."""
        with self._lock:
            if self.day != (today := self.today()):
                self.day, self.used = today, 0
            if self.used >= self.daily:
                return ErrorCode.BUDGET_EXHAUSTED
            if not self._slots.acquire(blocking=False):
                return ErrorCode.RATE_LIMITED
            self.used += 1
        return None

    def release(self) -> None:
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
    allowance = Allowance(
        int(env.get("DAILY_REQUEST_CAP", "0")), int(env.get("MAX_CONCURRENT", "2"))
    )
    index = "ok"
    try:
        checked = read(artifact, catalogue, env.get("EMBEDDING_MODEL", "text-embedding-3-small"))
    except ArtifactError as exc:
        checked, index = None, str(exc)
    knowledge = generate = None
    if live and checked and (key or client):
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=key, timeout=30, max_retries=0)
        model = env.get("EMBEDDING_MODEL", "text-embedding-3-small")
        knowledge = Knowledge(checked, embedder(client, model))
        generate = generator(
            client,
            env.get("LLM_MODEL", "gpt-6.1-terra"),
            env.get("LLM_REASONING_EFFORT", "low"),
            int(env.get("MAX_OUTPUT_TOKENS", "1000")),
        )
    mock = MockGuest(catalogue)

    def mock_generate(context: DialogueContext) -> str:
        return mock.reply(context).model_dump_json()

    ready = not live or generate is not None
    log.info("dialogue %s; knowledge %s", "live" if live else "mock", index)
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
        elif generate is None:
            return _error(ErrorCode.PROVIDER_UNAVAILABLE)  # not ready: see /readyz
        elif why := allowance.take():
            return _error(why)
        else:
            try:
                status, answer = await run_in_threadpool(
                    handle,
                    body,
                    catalogue,
                    CONTENT_VERSION,
                    generate,
                    "live",
                    knowledge.retrieve,
                    knowledge.match,
                )
            finally:
                allowance.release()
        log.info("dialogue answered %d", status)
        return _answer(status, answer)

    return app
