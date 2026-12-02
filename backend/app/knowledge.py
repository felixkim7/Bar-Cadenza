"""Shared knowledge for retrieval (T025; D036, docs/RAG_DESIGN.md).

The authored records, each guest fact and each recipe in Korean and in English, are embedded
by a developer command run on purpose into an immutable artifact, knowledge/index.json, that
records its model, dimensions, metric, content version, record count and checksum. At startup
the backend checks it against the content it ships and loads it into a throwaway in-memory
Chroma collection with the stored vectors: no paid call, nothing to persist. A dialogue request
pays for at most one query embedding (none while the bartender has said nothing).

Build or refresh it (embeds only new or changed texts; a full build is about 10 000 tokens):
    cd backend && uv run --env-file ../.env python -m app.knowledge
"""

import hashlib
import json
import os
import sys
import uuid
from collections.abc import Callable, Collection, Sequence
from functools import lru_cache
from pathlib import Path

import chromadb
from chromadb.config import Settings

from app import load_catalogue
from bar_cadenza.ai.dialogue import GuestFact
from bar_cadenza.domain.catalogue import Catalogue
from bar_cadenza.domain.session import Language
from bar_cadenza.persistence.saves import CONTENT_VERSION

ARTIFACT = Path(__file__).resolve().parents[1] / "knowledge" / "index.json"
FORMAT = 1
DIMENSIONS = 512  # text-embedding-3 vectors shortened by the API; plenty for this corpus
METRIC = "cosine"
LANGUAGES = ("en", "ko")
BATCH = 100  # texts per embedding call

Embed = Callable[[list[str]], list[list[float]]]  # texts -> one vector each, in order


class ArtifactError(ValueError):
    """The artifact is missing a part or does not match this deployment."""


def records(catalogue: Catalogue) -> list[dict]:
    """The documents to index: one per guest fact and one per recipe, in each language, with
    stable IDs (kind:id:language) and the hash of their text."""

    def record(kind: str, doc_id: str, lang: str, text: str, character_id: str = "") -> dict:
        digest = hashlib.sha256(text.encode()).hexdigest()
        meta = {"kind": kind, "doc_id": doc_id, "language": lang, "character_id": character_id}
        return {"id": f"{kind}:{doc_id}:{lang}", **meta, "text": text, "sha256": digest}

    out = []
    for character in catalogue.characters.values():
        for fact in character.facts.values():
            for lang in LANGUAGES:
                text = getattr(fact.text, lang)
                out.append(record("fact", fact.fact_id, lang, text, character.character_id))
    for recipe in catalogue.recipes.values():
        for lang in LANGUAGES:
            parts = (catalogue.ingredients[i.ingredient_id].name for i in recipe.ingredients)
            ingredients = ", ".join(getattr(name, lang) for name in parts)
            flavors = ", ".join(recipe.flavor_tags)
            text = f"{getattr(recipe.name, lang)}: {ingredients}. {flavors}. {recipe.method}"
            out.append(record("recipe", recipe.recipe_id, lang, text))
    return out


def _checksum(rows: list[dict]) -> str:
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def build(
    catalogue: Catalogue, embed: Embed, model: str, old: dict | None = None
) -> tuple[dict, int]:
    """The artifact for `catalogue` and how many texts were embedded: vectors of unchanged
    texts come from `old` (same model and dimensions); removed records are dropped."""
    known = {}
    if old and old.get("model") == model and old.get("dimensions") == DIMENSIONS:
        known = {(r["id"], r["sha256"]): r["embedding"] for r in old.get("records", ())}
    wanted = records(catalogue)
    todo = [r for r in wanted if (r["id"], r["sha256"]) not in known]
    for i in range(0, len(todo), BATCH):
        batch = todo[i : i + BATCH]
        vectors = embed([r["text"] for r in batch])
        if len(vectors) != len(batch) or any(len(v) != DIMENSIONS for v in vectors):
            raise ArtifactError("the embedding service returned the wrong number or size")
        for r, vector in zip(batch, vectors, strict=True):
            known[r["id"], r["sha256"]] = [round(x, 6) for x in vector]
    rows = [{**r, "embedding": known[r["id"], r["sha256"]]} for r in wanted]
    artifact = {
        "format": FORMAT,
        "model": model,
        "dimensions": DIMENSIONS,
        "metric": METRIC,
        "content_version": CONTENT_VERSION,
        "count": len(rows),
        "checksum": _checksum(rows),
        "records": rows,
    }
    return artifact, len(todo)


def check(artifact: dict, catalogue: Catalogue, model: str) -> None:
    """Raise ArtifactError unless `artifact` is whole and made for this deployment: its
    format, model, dimensions, metric, content version, count and checksum, and exactly the
    records the shipped content gives (else it is stale and must be rebuilt)."""
    expect = {
        "format": FORMAT,
        "model": model,
        "dimensions": DIMENSIONS,
        "metric": METRIC,
        "content_version": CONTENT_VERSION,
    }
    wrong = [k for k, v in expect.items() if artifact.get(k) != v]
    if wrong:
        raise ArtifactError(f"made for another {', '.join(wrong)}")
    rows = artifact.get("records")
    if not isinstance(rows, list) or artifact.get("count") != len(rows):
        raise ArtifactError("record count does not match")
    if artifact.get("checksum") != _checksum(rows):
        raise ArtifactError("checksum does not match")
    if any(len(r.get("embedding", ())) != DIMENSIONS for r in rows):
        raise ArtifactError("a vector has the wrong size")
    found = {(r.get("id"), r.get("sha256")) for r in rows}
    if found != {(r["id"], r["sha256"]) for r in records(catalogue)}:
        raise ArtifactError("stale: the content changed; rebuild it (python -m app.knowledge)")


def read(path: Path, catalogue: Catalogue, model: str) -> dict:
    """The checked artifact at `path`; ArtifactError if it is missing, unreadable or wrong."""
    try:
        artifact = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ArtifactError(f"cannot read {path.name}: {type(exc).__name__}") from None
    if not isinstance(artifact, dict):
        raise ArtifactError(f"{path.name} is not an artifact")
    check(artifact, catalogue, model)
    return artifact


class Knowledge:
    """The artifact in an in-memory Chroma collection, searched with query vectors from
    `embed`. Searches are limited to the IDs given, so ineligible facts and locked recipes
    are never candidates (eligibility first, handoff section 5)."""

    def __init__(self, artifact: dict, embed: Embed) -> None:
        client = chromadb.EphemeralClient(Settings(anonymized_telemetry=False))
        self.collection = client.create_collection(  # in-memory clients share one store
            f"knowledge-{uuid.uuid4().hex}",
            embedding_function=None,
            configuration={"hnsw": {"space": METRIC}},
        )
        rows = artifact["records"]
        meta = ("kind", "doc_id", "language", "character_id")
        for i in range(0, len(rows), 1000):
            batch = rows[i : i + 1000]
            self.collection.add(
                ids=[r["id"] for r in batch],
                embeddings=[r["embedding"] for r in batch],
                documents=[r["text"] for r in batch],
                metadatas=[{k: r[k] for k in meta} for r in batch],
            )
        # The bartender's message is embedded once for both searches of a request; the last
        # few vectors stay in this process's memory only.
        self._vector = lru_cache(maxsize=4)(lambda text: tuple(embed([text])[0]))

    def _nearest(self, query: str, ids: Collection[str], k: int) -> list[str]:
        if not query.strip() or not ids or k < 1:
            return []
        hits = self.collection.query(
            query_embeddings=[list(self._vector(query))],
            n_results=min(k, len(ids)),
            ids=list(ids),
            include=["distances"],
        )
        return hits["ids"][0]

    def retrieve(
        self, query: str, language: Language, facts: Sequence[GuestFact], k: int
    ) -> list[GuestFact]:
        """A `server.Retriever`: the eligible `facts` nearest the query, best first (the
        backend checks every one again). With nothing said, the first `k` in authored order."""
        if not query.strip():
            return list(facts[:k])
        by_id = {f"fact:{f.fact_id}:{language}": f for f in facts}
        return [by_id[i] for i in self._nearest(query, by_id, k)]

    def match(self, query: str, language: Language, recipe_ids: Sequence[str]) -> str | None:
        """A `server.Matcher`: the recipe among `recipe_ids` nearest the query."""
        by_id = {f"recipe:{r}:{language}": r for r in recipe_ids}
        best = self._nearest(query, by_id, 1)
        return by_id[best[0]] if best else None


def main() -> int:
    """Build or refresh the artifact: a paid embedding call for new or changed texts only."""
    from openai import OpenAI

    from app.provider import embedder

    key = os.environ.get("OPENAI_API_KEY", "")
    model = os.environ.get("EMBEDDING_MODEL", "text-embedding-3-small")
    if not key:
        print("OPENAI_API_KEY is not set (see .env.example)", file=sys.stderr)
        return 1
    catalogue = load_catalogue()
    old = json.loads(ARTIFACT.read_text(encoding="utf-8")) if ARTIFACT.exists() else None
    client = OpenAI(api_key=key, timeout=60, max_retries=2)
    artifact, embedded = build(catalogue, embedder(client, model), model, old)
    check(artifact, catalogue, model)
    ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
    temporary = ARTIFACT.with_suffix(".tmp")
    temporary.write_text(json.dumps(artifact, ensure_ascii=False), encoding="utf-8")
    temporary.replace(ARTIFACT)  # whole or not at all
    reused = artifact["count"] - embedded
    print(f"{ARTIFACT.name}: {artifact['count']} records, {embedded} embedded, {reused} reused")
    return 0


if __name__ == "__main__":
    sys.exit(main())
