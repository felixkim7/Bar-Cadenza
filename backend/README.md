# backend

The Bar Cadenza AI backend (T025, D036, D037, B024): a FastAPI service for a free Render web service. It runs the game's own dialogue code from `src/bar_cadenza` (no pygame), holds the OpenAI key, and serves GET /healthz, GET /readyz and POST /v1/dialogue. `app/main.py` (routes, token, allowance), `app/provider.py` (OpenAI calls), `app/knowledge.py` (the knowledge artifact, Chroma and the vector retriever; `python -m app.knowledge` builds the artifact), `knowledge/index.json` (the artifact, committed), `tests/`.

```
uv sync
uv run pytest
uv run --env-file ../.env uvicorn app.main:create_app --factory
```

Setup and deployment: docs/RENDER_SETUP.md. Retrieval: docs/RAG_DESIGN.md.
