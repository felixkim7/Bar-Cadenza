# backend

The Bar Cadenza AI backend (T025, T026; D036, D037, D038, B024, B025): a FastAPI service for a free Render web service. It runs the game's own dialogue code from `src/bar_cadenza` (no pygame), holds the OpenAI key, and serves GET /healthz, GET /readyz, GET /v1/auth, POST /v1/dialogue, POST /v1/memory/summarize (T027) and POST /v1/evaluate (T029). `app/main.py` (routes, the allowance, the ledger of requests sent again), `app/access.py` (the developer token and playtest codes; `python -m app.access <label>` makes a code), `app/provider.py` (OpenAI calls), `app/knowledge.py` (the knowledge artifact, Chroma and the vector retriever; `python -m app.knowledge` builds the artifact), `knowledge/index.json` (the artifact, committed), `tests/`.

```
uv sync
uv run pytest
uv run --env-file ../.env uvicorn app.main:create_app --factory
```

Setup and deployment: docs/RENDER_SETUP.md. Retrieval: docs/RAG_DESIGN.md.
