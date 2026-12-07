# RAG design: shared knowledge for the guests

How the backend picks what a guest may say about themselves and which recipes they may propose (T024, T025; D036; docs/RENDER_RAG_HANDOFF.md section 4). The code is in `src/bar_cadenza/ai/server.py` (rules, shared with the game) and `backend/app/knowledge.py` (the index).

## What is indexed

The developer-authored records only, each as one short document in each language:

| Kind | ID | Text | Metadata |
|---|---|---|---|
| Guest fact | `fact:<fact_id>:<en\|ko>` | the fact as authored | kind, doc ID, language, character ID |
| Recipe | `recipe:<recipe_id>:<en\|ko>` | name: ingredients. flavors. method | kind, doc ID, language |

Player conversations, memories and save-specific guests (T034) are never indexed. They stay in the player's save and travel as bounded request context. There is no world-knowledge corpus yet: when authored world records exist (content/knowledge), they become a third kind.

## The artifact

`backend/knowledge/index.json` is built by a developer command run on purpose (`python -m app.knowledge`; docs/RENDER_SETUP.md section 2). It holds:

- format, `model` (`text-embedding-3-small`), `dimensions` (512, shortened by the API), `metric` (cosine), `content_version`, `count`, and `checksum` (SHA-256 of the records);
- the records with their text, the text's SHA-256 and the vector.

Rebuilding embeds only records whose text changed, or everything when the model or dimensions change. Records that no longer exist are dropped.

At startup the backend checks the artifact against the content it ships: the same format, model, dimensions, metric and content version; a matching count and checksum; and exactly the current records by ID and text hash. Then it loads the vectors into a throwaway in-memory Chroma collection, with no embedding call. Any mismatch keeps live dialogue off and `/readyz` at 503 with the reason. The backend never answers live without its grounding.

## One request

1. **Eligibility first (B023).** `eligible_facts` decides in code which of the guest's facts they may tell now. Facts not eligible are not searched, not ranked, and never in the prompt. Since T032 it follows the script the visit plays: a private fact opens from this script's lines as the visit reaches them, or from an earlier visit's script that needs no higher a relationship stage, so a casual return never tells the story return's secret (B033).
2. **Facts.** The bartender's last message is embedded once, and the eligible facts in the save's language are ranked by cosine distance. The search is limited to those IDs. At most 4 are kept and each hit is checked again against the eligible set. With nothing said yet, the facts keep their authored order and no embedding is paid.
3. **Recipes.** Only recipes the bartender can make are candidates. Ranking, at most 3 kept:
   1. the recipe the guest named;
   2. recipes whose exact name (Korean or English, ignoring case, accents and spaces, as words of its own) is in the last message, deterministic before any semantic search;
   3. the one recipe nearest the message (vector search over the available IDs, reusing the same query vector);
   4. the guest's tastes, equals in an order of the visit's own (D042).

   Recipes with an ingredient the guest avoids are left out.
4. **Prompt.** The trusted instructions (`prompts/customer_dialogue_v1.txt`; v2 since T028, v3 since T032) go separately from the context JSON: profile, eligible facts, recent lines, summary, candidates and drink, and since T032 the relationship (the guest's stage and how to talk at it). The reply schema sent to the model lists only this turn's candidate recipe IDs and untold eligible fact IDs.

## Bounds and costs

- At most 4 facts and 3 recipe candidates per turn; 20 recent lines of at most 500 characters each (12 before T033C); a context under about 12 000 characters of JSON.
- One query embedding per request at most. The last few query vectors stay in process memory only, so the fact and recipe searches share one.
- No relevance threshold: none is calibrated. The KOSMOS threshold is not reused, and the single semantic recipe slot keeps a weak match from crowding out the guest's tastes.

## Evaluation

- `backend/tests/test_backend.py` runs with a deterministic fake embedder (letter trigrams), no network. It covers:
  - artifact checks: model, dimensions, count, checksum, tampering, stale content, incremental rebuild;
  - eligibility before search, including a query in the secret fact's own words;
  - recipes kept within the available ones;
  - no embedding when nothing was said;
  - ranking in both languages.
- The same file has two paid checks, run only with `BAR_CADENZA_LIVE_TESTS=1` and `OPENAI_API_KEY`: bilingual fact retrieval with the real embeddings and the built artifact, and one live reply in each language.
- Passing fixtures do not prove that the model never leaks or invents. They show that ineligible facts are absent from every prompt path for valid saves. Edited saves are not anti-cheat evidence (handoff section 5).

## Limits

- Exact names are matched without aliases: recipes have no alias field (the vector search covers other wordings). A name that is also an ordinary word (Alaska) counts as named.
- Chroma runs in memory and is rebuilt at every start. Changing knowledge means a new artifact and a deploy.
- Generated guests (T034) are validated and sent as bounded, untrusted context, never indexed.
