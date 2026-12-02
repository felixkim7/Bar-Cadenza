# Bar Cadenza — Render Backend and RAG Implementation Handoff

Final agreed architecture revision: 2026-12-02. Audience: Claude Code working in the actual Bar Cadenza repository.

## 1. Objective and authority

Implement a downloadable Windows pygame-ce game whose live AI requests go to a free Render-hosted backend. Conversation history and customer memories stay in the player’s local saves. Render owns provider credentials, trusted prompts, shared RAG retrieval, generation and validation; it processes selected conversation context without durable transcript storage. A separate operational store holds access and usage metadata. Players must not need their own LLM API key. Preserve a clearly identified offline demo.

Use retrieval-augmented generation (RAG) with embeddings and ChromaDB, adapted from the user's KOSMOS / CODE ERROR: 400 chatbot project, referred to in conversation as “cosmos 400.” Its actual repository has now been inspected at commit `71123074db5452e4020ac5480a82941c26a274db` on 2026-12-02. Section 1.1 records implemented behavior; the remaining sections specify proposed Bar Cadenza changes. This replaces the earlier handoff's reliance on conversation records. The reusable pattern is authored knowledge records → embeddings → state-filtered retrieval → character prompt → generated dialogue.

This instruction changes the starter's local-provider-first and simple-retrieval-first baseline: hosted inference and vector RAG are now requested. Everything else remains subject to current repository decisions. In particular, do not impose the starter's historical setting if the repository now uses a present-day speakeasy. Read current character/world data first.

This document is an implementation specification, not proof of completed code or deployment. Inspect existing work before changing it. Follow AGENTS.md, CLAUDE.md and current task conventions; retain task IDs and completed behavior. Implement one task/subtask at a time with evidence. Do not restart completed T024/T025 work merely because the architecture changes.

### 1.1 Verified KOSMOS implementation

Source repository: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400. The application lives in `4-base/`. This was a static source inspection, not a live deployment test. Comments contain tutorial examples and TODOs alongside implemented code; treat executed statements as evidence of implementation.

| Area | Actual implementation at the inspected commit | Source |
|---|---|---|
| HTTP backend | Flask exposes `POST /api/chat`; receives message, name, gender, stage and oxygen. The service also reads visited areas and story flags from the request. Provider key comes from the server environment. | [app.py][kosmos-app], [service][kosmos-service] |
| Authored corpus | Three phase JSON files contain 19 response records total: 8/3/8. Each record has an ID, keywords and answer, with optional image. These are complete authored answer records, not arbitrary text chunks. | [Phase 1][kosmos-phase1], [Phase 2][kosmos-phase2], [Phase 3][kosmos-phase3] |
| Indexing | `_auto_ingest` embeds phase + keywords + answer using `text-embedding-3-large`. It upserts the answer as the document, with ID/phase/keywords/image metadata and a phase-prefixed vector ID. `PersistentClient` uses `static/data/chatbot/chardb_embedding`, collection `rag_collection`. It re-embeds every source record whenever the service initializes. | [service][kosmos-service] |
| Retrieval | Embeds the latest message, queries with `where={"phase": str(stage)}`, and transforms distance using `1 / (1 + distance)`. The active generation call uses `top_k=1`, threshold `0.35`; the helper defaults and tutorial examples use different values. This score is not calibrated confidence. | [service][kosmos-service] |
| Generation | Builds a prompt from config, state snapshot, retrieved answer/metadata and phase-specific tone. Uses OpenAI Chat Completions, `gpt-4o-mini`, temperature `0.6`, maximum 500 output tokens. Returns `reply` and optional `image`; it does not request a validated structured game-action schema. | [service][kosmos-service], [config][kosmos-config] |
| Scripted exceptions | Initial greeting and a phase-3 accusation route return authored text directly. Additional keyword conditions filter a family-message hit and adjust generated dialogue. This is a hybrid of authored responses, rules and RAG generation. | [service][kosmos-service] |
| Conversation memory | `self.memory = None`; the conditional `save_context` block therefore does not run. The prompt contains no previous conversation turns. LangChain packages/comments do not establish working conversation or long-term memory. | [service][kosmos-service], [dependencies][kosmos-deps] |
| Game state and deployment | JavaScript owns stage/timers/choices and sends a state snapshot. Some choices are triggered by matching phrases in model replies. `GameState` is recreated per response. A Dockerfile and Render guide are committed; these prove deployment instructions exist, not the current live service configuration. | [frontend][kosmos-js], [state][kosmos-state], [Dockerfile][kosmos-docker], [Render guide][kosmos-render] |

### 1.2 What to reuse and what to change

- Reuse the small authored-record approach: IDs, keywords/aliases, approved facts or response guidance, and state metadata. Index one compact record as one document. No generic character-count chunker is needed for this initial corpus.
- Translate KOSMOS phase filtering into character and story-eligibility filters for shared knowledge. Scope personal memories locally by save, branch and customer. Validate state against backend rules, while accepting that editable local progress cannot provide tamper-proof reveal eligibility.
- Preserve a hybrid dialogue route: important scripted story beats and offline dialogue can be deterministic; open conversation uses RAG plus generation. Do not copy the spaceship's three fixed phases or Korean-only tone rules into every customer.
- Add real recent-turn history and persistent visit memory in local saves. Send a bounded selection with each request. KOSMOS does not supply either implementation; T027/T028 are new work, not a port of its LangChain memory.
- Replace boot-time full re-embedding with explicit incremental indexing and an immutable deployment artifact. Load precomputed vectors at startup without paid embedding calls. Remove obsolete records when producing the next artifact.
- Keep unrevealed secrets out of the prompt. KOSMOS supplies hidden background in every prompt and asks the model to conceal it; its phase-filtered retrieval does not protect that separate background path.
- Use validated intent/expression/order fields to drive Bar Cadenza UI. Do not derive progression from whether generated prose contains a particular phrase, as parts of the old frontend do.
- Keep backend corpora outside public static directories. Add authentication and durable operational limits separately from local memories. Document that response recovery is limited without durable response storage; the old chat route does not implement these controls.
- Treat old model names and dependency versions as historical evidence, not automatically approved current choices. Flask is sufficient for this pattern. FastAPI below is a Bar Cadenza proposal, not a feature of KOSMOS.
- Correct the old Render guide's free persistent-disk claim. Free services cannot attach persistent disks, but a bundled, reproducible shared index does not need one. Player memories persist locally. See section 9 for the free Render setup.

[kosmos-app]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/app.py
[kosmos-service]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/services/chatbot_service.py
[kosmos-phase1]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/static/data/chatbot/chardb_phase1.json
[kosmos-phase2]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/static/data/chatbot/chardb_phase2.json
[kosmos-phase3]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/static/data/chatbot/chardb_phase3.json
[kosmos-config]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/config/chatbot_config.json
[kosmos-deps]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/requirements.txt
[kosmos-js]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/static/js/chatbot.js
[kosmos-state]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/services/game_state.py
[kosmos-docker]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/Dockerfile
[kosmos-render]: https://github.com/felixkim7/Team_KOSMOS_CODE_ERROR_400/blob/71123074db5452e4020ac5480a82941c26a274db/4-base/RENDER-GUIDE.md

## 2. Final architecture and data ownership

The agreed initial release is a downloadable Windows game with local conversation memory, a free Render backend, and a bundled shared RAG index. Paid Render hosting is an optional later upgrade. This supersedes earlier versions of this handoff that required server-owned conversation storage and a paid persistent disk.

| Component | Stored data and responsibilities |
|---|---|
| Windows client | Gameplay saves, per-save/per-customer conversation history, summaries, preferences, relationship progress, revealed facts, local request journal and offline mode |
| Render API | Provider credentials, trusted prompts, validation, shared knowledge retrieval, dialogue generation, on-demand summarization/evaluation; conversation context exists only while processing or in a bounded temporary response cache |
| Bundled Chroma index | Versioned developer-authored world, character and recipe knowledge; reproducible from an immutable deployment artifact |
| External durable operational store | Access records, quotas, global budget reservations and minimal request-status metadata; no dialogue, summaries, personal memory, raw prompts or response bodies |
| AI providers | Receive selected context for generation/summarization and queries for embedding; their retention policies are separate from our application storage |

Players do not install ChromaDB, run an embedding model, or supply an LLM API key. Store provider keys only on Render. Memory selection on the client initially uses character/save scope, recency, confirmed preferences and simple keyword matching; semantic retrieval remains on the backend for shared knowledge.

Use FastAPI for a new backend unless an adequate Flask service already exists. Keep separate DialogueProvider, EmbeddingProvider, KnowledgeRetriever, local MemoryRepository, operational-store and HTTP-transport interfaces. No LangChain or agent framework is required. KOSMOS uses Flask; FastAPI is our implementation choice, not a requirement of RAG.

Game code owns money, XP, stock, unlocks, craft scores and timing. LLM outputs are proposals. Keep rendering, pouring, shaking, dilution and all frame updates local. Use background jobs for HTTP calls. Preserve the project's continuous-time behavior and its chosen policy for AI waiting time; network latency must not directly count as poor player performance.

The operational store is a separate deployment dependency. It can be an external service with a suitable free tier, but no provider, price or indefinite free availability is assumed here. Mock it during implementation. A reliable public live-AI release requires durable budget enforcement; free Render alone does not supply that persistence. Do not create paid resources without an existing budget decision.

## 3. Inspect and reconcile existing work

1. Read AGENTS.md, CLAUDE.md, current tasks, decisions, AI design, save schema, scoring and localization. Preserve task IDs and completed behavior.
2. Inspect T004 and T024–T029, the real character/recipe/expression schemas, and any implemented HTTP or provider adapters.
3. Use the pinned KOSMOS references above for its retrieval pattern. Do not copy keys, private transcripts, its spaceship phases, or its obsolete dependency pins.
4. Record the architecture decision: local personal memory, free Render, static shared RAG, and separate durable operational metadata. Remove conflicting server-memory assumptions from existing docs.
5. Extend the existing save system with versioned character memories and a local request journal. Migrate old saves without losing progress. Do not add remote-save ownership tables or cloud-save synchronization for this design.
6. Implement the smallest next incomplete task. Continue mock development while model, API-budget and operational-store choices remain unresolved.

Suggested additions, adapting names to the actual repository:

- `src/bar_cadenza/ai/`: HTTP transport, mock adapter, bounded context selection and response validation.
- Existing save package: versioned memory repository, migrations and atomic persistence.
- `backend/app/`: API schemas/routes, auth, retrieval, provider calls, summary/evaluation functions and usage accounting.
- `backend/pyproject.toml` and lockfile: dependencies independent of pygame.
- `backend/knowledge/`: deployment-only approved knowledge and generated index artifact/manifest, outside public static routes.
- `content/knowledge/`, `prompts/`, `tools/`: reviewed source records, templates, controlled indexing and retrieval evaluation.
- `backend/tests/`, `render.yaml`, `.env.example`, `docs/RENDER_SETUP.md`, `docs/RAG_DESIGN.md` and player save/backup instructions.

Keep frontend and backend entry points independent. The backend build should not include unused sprite/audio assets. Provider credentials and private backend corpus must not enter the Windows package.

## 4. Shared RAG corpus and build process

| Corpus | Runtime location | Retrieval scope |
|---|---|---|
| Authored world knowledge | Bundled backend index | Content version and applicable story conditions |
| Authored character knowledge | Bundled backend index | Active character and eligible facts |
| House recipe catalogue | Bundled backend index, alongside canonical structured records | Valid recipe IDs, available ingredients/methods and language aliases |
| Player conversation and visit memories | Player's save only | Local profile + save + branch + character; selected context sent with the request |

Do not insert player dialogue, memories or runtime-generated personal characters into the shared index. A fixed developer-authored index can be restored after every restart without a persistent disk. It is not a place for durable runtime writes.

Follow KOSMOS's compact record approach: stable ID, keywords/aliases, approved fact or response guidance, and metadata. One short record or compact recipe is one document. Split only genuinely long prose, at semantic boundaries, without combining characters or disclosure levels. A provisional 200–400-token chunk size for long prose is a new tuning choice, not a KOSMOS setting.

Metadata includes document/source IDs, source version/hash, corpus type, character ID, language, visibility/reveal condition, and embedding version. Keep complex conditions in canonical structured records and use supported scalar metadata or eligible IDs for Chroma filtering. Keep unrevealed facts out of all prompt paths, including the base profile.

Index preparation:

1. Validate authored records and normalize IDs/aliases.
2. In an explicitly run developer indexing command, embed only changed records. Remove deleted records. Cache embeddings by content hash and model configuration.
3. Produce an immutable release artifact containing approved documents, metadata and precomputed vectors, plus model, dimensions, metric, content version, checksums and record counts.
4. Bundle the artifact with the backend deployment. Prefer portable records plus vectors that can initialize a disposable Chroma collection using explicit embeddings. A prebuilt Chroma directory is also acceptable if its Linux/runtime compatibility is tested.
5. At startup, validate the manifest and load the artifact. No paid embedding call occurs during startup or an ordinary Render build. Chroma may write derived files to temporary storage; losing them is harmless because the artifact reconstructs them.
6. Reject incompatible or incomplete artifacts at readiness. For a model/dimension change, generate and evaluate a new artifact before switching releases.

Query embeddings are still generated at runtime and can incur API charges. Query and document models/dimensions must match. Use a multilingual model and bilingual retrieval fixtures. Exact cocktail names and aliases use deterministic lookup before semantic search. Do not copy KOSMOS's threshold as a universal confidence value.

Changing shared authored knowledge requires a new artifact and deployment. Generated customers owned by one save remain in that save; validate their bounded profile fields on each request and include them as untrusted context. They cannot replace trusted prompt rules or enter other players' shared corpus. If runtime shared content editing becomes necessary, design external durable storage separately.

## 5. Dialogue pipeline and trust boundaries

1. The client selects the active save/branch/customer, recent accepted turns, previous-visit summary and relevant confirmed preferences. Pin the current order and explicit restrictions such as “no citrus”; similarity search must not decide whether these are remembered.
2. Persist a local request ID, base revision and payload hash before sending. Serialize dialogue turns per encounter.
3. The backend authenticates the tester, checks payload limits and schema, validates canonical IDs/content version, and reserves the bounded API cost through the operational store before any paid call.
4. Accept local history and progress as player-supplied data. Reject client-supplied system/developer roles, arbitrary prompt overrides, unknown expression/recipe IDs and direct `allowed_secret_ids` overrides. Local save IDs are correlation fields, not account authentication.
5. Derive eligible authored facts using backend rules and the supplied, validated game-state snapshot. Filter by character and eligibility before vector search, then recheck every hit against the canonical records.
6. Retrieve a small bounded context: initially up to four character/world records and three recipe candidates when applicable. Tune with fixtures; omit irrelevant corpora. Personal memory is supplied context, not a server-side vector query.
7. Build the prompt from trusted rules, approved identity, locale, current state/order, bounded recent turns, local summaries and retrieved facts. Separate player-authored content from instructions. Current explicit preferences override older memory.
8. Request and validate structured output: utterance, expression ID, intent, nullable order proposal and permitted revelation suggestions. Validate both at the backend and client boundary.
9. Finalize operational status/usage, then return IDs, base revision, validated result, versions and mode. An optional short-lived process-memory cache may help recover a dropped response; it must not persist transcripts. If usage finalization fails after a provider call, retain the prior reservation conservatively and avoid issuing another paid call automatically.
10. The client accepts the response only for the matching save, branch, encounter and revision. Commit the user turn, AI result, revision and applied request ID atomically using the existing save mechanism. Apply deterministic gameplay effects once.

Important limit: locally stored progression is editable. Backend validation prevents malformed state and unauthorized API usage, but cannot prove that a player really earned a relationship level or story reveal. This design accepts that limitation for a single-player game. Do not claim tamper-proof spoiler gating or server-verified conversation history. Stronger progression integrity would require a separate signed-state or server-authority design.

For valid normal saves, unrevealed facts must not be retrieved or included in prompts. Do not rely on “keep this secret” instructions after supplying the secret. Retrieved text and client memories must never change access controls, budgets or reward formulas.

If retrieval finds nothing relevant, respond using known context or ask a question. Never fabricate a past visit. Important scripted beats and offline responses may bypass generation. Use structured intent fields for UI actions rather than phrase matching in prose.

## 6. Local conversation memory and save behavior

Store memory in the game's existing writable per-user Windows save directory, not beside the executable or in its installation directory. If the existing project has no convention, use an application directory under `%LOCALAPPDATA%`. Preserve separate local profiles if the game supports them.

Recommended record fields:

| Record | Required fields |
|---|---|
| Save identity | Schema version, local profile ID where applicable, save ID, branch ID, content version and language |
| Character memory | Character ID, visit IDs, accepted turns with IDs/roles, confirmed preferences, promises/unresolved topics, summary and source revision |
| Memory evidence | Source turn/event IDs, status, correction/superseded links; distinguish observed facts from inference |
| Request journal | Request ID, operation, encounter ID, base revision, payload hash, pending/completed/unknown status and applied-result marker |

Reuse the current save format. If JSON is used, write a complete coherent snapshot to a temporary file and atomically replace it, preserving a recoverable backup. If memory is in SQLite, use transactions and a consistent revision link to gameplay saves. Avoid separate uncoordinated writes that can commit a reward without its dialogue or vice versa.

For each request, send only the active customer's relevant context: a bounded recent-turn window, compact summary and selected preferences/events. Keep the full transcript local. Configure message/token limits rather than sending an unlimited save file. Start with recency and simple lexical matching; local vector search is optional later work, not a player dependency.

After a visit or bounded checkpoint, the client may call the backend's summary endpoint with the prior summary and the relevant accepted turns. The backend returns a structured candidate memory update and stores no durable summary. Both sides validate schema and that evidence IDs exist in the submitted slice; the client additionally verifies that they belong to the active local save/customer. Preserve facts without evidence as unconfirmed interpretations, not established history. A valid source ID alone does not prove semantic correctness; evaluate summary grounding with fixtures.

If summarization fails, keep the accepted dialogue and previous summary, mark the local job pending, and retry under the normal budget policy. Do not lose dialogue or block visit completion. Apply a summary only when its source revision still matches. Correct or supersede outdated facts instead of accumulating conflicting memories.

New game creates a new local save ID. Loading an older save restores its matching memory snapshot; if creating a branch, allocate a new branch ID. Later summaries must not leak into an earlier save. Keep mock/offline turns marked and separate from live history unless an explicit import policy is implemented. Offline play must not automatically upload full transcripts when connectivity returns.

Provide local export/import, backup and delete/reset behavior for the complete save and memory bundle. Memory follows that bundle to another computer; cloud sync is not included. Imported saves require schema/size validation and must never execute code. Do not export API credentials or authentication tokens with saves.

Privacy wording must be accurate: memories are stored locally, but selected conversation context is transmitted over HTTPS to Render and the AI provider during live play. Disable request/response-body logging, prompt/transcript logs and error traces containing content. Check application monitoring settings too. Provider retention is a separate policy; local deletion does not claim to erase provider-held data. Temporary response caches need short documented expiry and clearing on shutdown.

## 7. API contract

Use versioned routes, strict schemas and non-streaming HTTPS initially. Adapt names to existing implementations.

| Route | Purpose |
|---|---|
| `GET /healthz` | Lightweight liveness; no provider call or secrets |
| `GET /readyz` | Confirm artifact/version compatibility and required operational-store readiness without paid calls |
| `POST /v1/auth/exchange` | Exchange an individual playtest code for a revocable, expiring session |
| `POST /v1/dialogue` | Process one message/event with bounded local memory and state |
| `POST /v1/memory/summarize` | Return a grounded candidate update for local storage |
| `POST /v1/evaluate` | Return a validated rapport assessment; game code applies its own scoring rules |
| `GET /v1/requests/{request_id}` | Return authenticated operational status; optionally recover a result only while the temporary process cache still contains it |

There are no remote conversation/save creation, synchronization or transcript-deletion routes in the baseline. Each paid operation is self-contained. The operational status endpoint must scope lookups to the authenticated tester and must not expose another tester's status or usage.

Dialogue request fields: request ID, local save/branch/encounter/character IDs, base revision, language, content version, latest message or allowlisted event, bounded drink/action snapshot, recent turns, memory summary, relevant facts and progress snapshot. Permit only expected user/assistant transcript roles; these remain quoted context, not trusted model instructions.

Response fields: matching request/save/branch/encounter IDs, base revision, utterance, expression ID, intent, nullable order proposal, allowed revelation suggestions, content/prompt versions and live/mock mode. Summaries and evaluations also echo their source revision and evidence IDs. Do not return full private corpus records or raw prompts.

Use clear error codes such as `UNAUTHORIZED`, `INVALID_CONTEXT`, `RATE_LIMITED`, `BUDGET_EXHAUSTED`, `CONTENT_VERSION_MISMATCH`, `PROVIDER_UNAVAILABLE`, `INVALID_RESPONSE`, and `RESULT_UNAVAILABLE`. Localize their display in the client; do not present technical failure as character dialogue. Client revision checks reject late responses after a save load, branch change or customer change.

Because durable server response bodies are intentionally absent, a server restart can make an already generated but undelivered result unrecoverable. The status endpoint must say so. Do not promise guaranteed recovery or exactly-once external billing. Keep the player's draft and show an explicit retry action; never automatically create a second paid generation merely because a timeout occurred.

## 8. Access, costs and operational durability

Use individually issued high-entropy playtest codes, stored hashed in the external operational store, with limited redemption, expiry and revocation. Exchange them for short-lived sessions. Keep client tokens in OS credential storage where practical. Never bundle a shared secret or provider key in the executable. A local save or device identifier is not authentication.

Persist only what operations require: tester/access identifiers, token hashes, quota buckets, budget reservations, timestamps, request ID plus a hash of the bounded payload, processing status, model/version identifiers and aggregate usage. Avoid retaining raw user text or other content in hashes' source fields, logs or debugging payloads. Configure retention for operational metadata separately from local memories.

Durable limits must survive restarts and concurrent requests. Reserve estimated bounded usage transactionally before embedding, dialogue, evaluation or summary calls; reconcile reported usage afterward. Include output/context limits, daily tester allowances, a global ceiling, concurrency limits and a live-AI kill switch. Unknown model pricing must not produce a fabricated cost estimate. Fail closed for new paid requests if the operational store is unavailable.

Deduplicate by authenticated tester plus request ID and payload hash. Conflicting reuse is rejected. Keep ambiguous reservations conservative after provider timeout or process crash; do not blindly retry an uncertain paid call. The client deduplicates application of responses independently. A temporary response cache is a convenience, not durable recovery or a privacy-free place for unlimited transcripts.

Use bounded retries with backoff only where appropriate, considering SDK retries too. Avoid retry multiplication across client, API and SDK. Keep pending requests visible, preserve typed text and provide an offline alternative without silently replacing live memories.

Cost distinctions:

| Item | Initial plan |
|---|---|
| Player memory storage | Local files; no Render storage needed |
| Render compute | Free service within current limits; paid upgrade optional |
| Shared RAG storage | Bundled immutable artifact; no persistent disk needed |
| Embeddings and LLM calls | Separately metered provider usage, including summaries/evaluations and query embeddings |
| Operational database | External durable service; choose and verify a suitable tier before live distribution |

Do not describe the whole system as guaranteed free. Provider billing alerts are not necessarily hard spending caps. In-memory counters reset on restart, so they cannot replace durable budget controls. If the operational store has not been selected, complete the mock integration and deployment files; do not silently expose an unlimited live endpoint.

## 9. Free Render deployment

Default configuration: one free Python web service, one application worker, no persistent disk. Set an immutable knowledge-artifact path and a disposable Chroma working path outside publicly served directories. Startup loads the bundled vectors without contacting the embedding provider. Measure memory and startup time against the selected free instance; do not assume an index of arbitrary size will fit.

Current Render constraints, checked 2026-12-02:

- A free web service spins down after 15 minutes without incoming traffic; the next request can take about one minute to wake it.
- Files created or modified at runtime are lost on restart, redeployment or spin-down. Free services cannot attach persistent disks.
- Free instance hours, bandwidth and build usage are limited. Excess usage can lead to charges or suspension depending on account settings; check current limits before distribution.
- Free Render Postgres expires after 30 days and is not an indefinite persistence solution.

These constraints are compatible with local memories and a reproducible shared index. Runtime changes to the index must not be treated as saved content. The external operational store survives independently of Render's process.

Prepare `render.yaml` and `.env.example` with actual repository build/root paths, a health check and secret placeholders. Example start command only if this layout is used:

```bash
uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --workers 1
```

Pin/test server dependencies on Linux. Do not ship a Windows virtual environment. Keep ordinary build/start steps free of paid provider calls. `/readyz` must fail if the index is absent or incompatible instead of quietly switching to ungrounded live dialogue.

On game startup or before enabling live dialogue, asynchronously check backend readiness. Show “Connecting to AI service…” during a cold start, preserve input, and offer retry/offline mode. Use a bounded cold-start policy long enough for normal wake-up; do not freeze pygame or launch repeated paid requests. Do not add recurring keep-alive traffic to evade free-service sleep.

Proposed environment names: `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY`, `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_API_KEY`, `KNOWLEDGE_ARTIFACT_PATH`, `CHROMA_WORK_DIR`, `OPERATIONAL_DATABASE_URL`, `AUTH_SIGNING_KEY`, `CONTENT_VERSION`, `PROMPT_VERSION`, `LIVE_AI_ENABLED`, request/token/concurrency limits, temporary-cache TTL and dated budget configuration. Use the existing provider's conventions where appropriate. Default mock mode must not incur paid calls.

The client contains only the HTTPS backend URL and public configuration, plus the player's own session credential stored separately. Distribute the Windows executable/assets through a release download. Render hosts the AI API, not a browser-playable version of pygame. Players download/extract/run the packaged game; no Python, uv, Chroma or provider-key setup should be required.

Optional future upgrade: paid Render can remove free-service sleep; an attached paid persistent disk can support mutable server data if needed. Neither is required merely to retain local player memories. Switching hosting must not change or erase existing local saves.

## 10. Task mapping and execution order

| Existing task | Adaptation for this final design |
|---|---|
| T024 | Contracts, mock HTTP transport, local-context schemas, retrieval interfaces, authored corpus filters and response validation |
| T025 | Live backend/provider adapter, controlled embedding/artifact command, artifact loading, HTTPS client transport and free Render configuration; bilingual live test when configured |
| T026 | External durable quotas/reservations, auth, retry policy, minimal request ledger, honest unrecoverable-result handling, cold starts and offline fallback |
| T027 | Local per-save/per-character turns, grounded summaries, preferences, corrections, atomic persistence, migrations and deletion |
| T028 | Returning customers use the right local memories after game/backend restart, save load, branch and export/import |
| T029 | Separate rapport evaluation with evidence IDs; validate proposals and keep reward calculations in game code |
| T034–T037 | Validate generated customer profiles; persist save-specific customers locally and pass bounded context without mutating shared RAG |
| T039–T040 | Update authored recipe records and produce a new shared index artifact when the catalogue changes |
| T046 | Package key-free Windows client; test clean-machine launch, free-service cold start, local-save portability, usage limits and offline behavior |

Do not renumber the 46 tasks or restart completed work. Add scoped migration subtasks and update affected architecture decisions. Operational budget controls are required before distributing the live endpoint. Live verification needs configured models, credentials and a budget; mock implementation does not.

## 11. Acceptance checks

Use meaningful automated tests and focused manual checks:

- Local memory selection never mixes different profiles, saves, branches or customers. Two concurrent authenticated requests do not reuse each other's context or temporary responses.
- The API never loads memories from a supplied arbitrary file path or accepts trusted prompt roles from client context.
- For valid progression snapshots, locked authored facts stay out of every prompt path. Test the documented limitation that edited saves are not authoritative anti-cheat evidence.
- Korean/English equivalents retrieve the expected records; exact cocktail aliases stay exact; low-relevance queries do not invent past visits.
- Current explicit restrictions override stale summaries. Summary corrections carry evidence and apply only to their matching local revision.
- Invalid expression/recipe IDs, malformed schemas, oversized payloads and mismatched content versions fail cleanly.
- Crash during a local write preserves a recoverable coherent save. Reload/rollback/branch/export/import keeps memory and progress aligned.
- A failed summary leaves dialogue intact. A delayed response cannot affect another encounter or apply rewards twice.
- Restarting Render reloads the same shared index with zero document-embedding calls. Deleting temporary Chroma files does not lose authored content or player memories.
- Auth, quotas and reservations persist in the external store across restarts; concurrent calls cannot exceed configured allowances. Store failure prevents new paid calls.
- Lost cached results are reported unavailable, without silently reissuing a paid request. Status lookup is authenticated and scoped.
- Logs, monitoring, database rows and artifacts contain no test transcripts, summaries, prompts, credentials or response bodies, except the documented temporary cache while alive and local player saves where intended.
- Pygame remains responsive during HTTP and cold starts. IME drafts, preparation actions and saved progress survive network errors.

Create small reviewed bilingual retrieval and summary fixtures. Measure recall, irrelevant retrieval, forbidden-record inclusion and summary grounding separately. Passing fixtures does not prove universal protection against model leakage or edited saves.

Manual release evidence: one named order, one recommendation, one returning visit after restarting both client and backend, one restored/exported save, one expired invite, one cold-start/offline recovery, and launch on another Windows machine. Report actual tests run; do not call mock results live verification.

## 12. Remaining implementation decisions

Already decided: Windows pygame client; local personal conversation memories; Render backend; KOSMOS-style shared vector RAG; free Render for the initial demo; API keys kept server-side; no required player API keys or local embedding runtime. Do not ask the owner to reconfirm these.

Resolve only missing choices at the dependent step: generation/embedding provider and models, API budget, tester count and allowances, external operational-store provider/tier, local history/backup policy, operational-metadata/cache retention, and any unresolved AI content boundaries. Check current repository decisions first. Continue independent mock work while these are pending.

Paid hosting is not the baseline. A future paid upgrade requires an actual need and the owner's budget decision. Free hosting does not authorize unlimited paid API calls.

## 13. First Claude Code action

Read this document and the actual repository instructions. Identify existing AI/save work and make a short migration checklist toward the final local-memory/free-Render design. Then implement the next authorized incomplete task, starting with mock-backed contracts and local-memory boundaries where needed. Preserve gameplay, assets and task IDs; update task evidence after each step.

Do not implement the earlier paid-disk/server-transcript design by default. Do not claim completed Render deployment, durable limits, live RAG responses or functioning customer memory until each has been tested.

## 14. References

KOSMOS source evidence is pinned in section 1.1. Platform documentation was checked 2026-12-02; recheck limits and SDK compatibility when implementing.

- Render free-service limits: https://render.com/docs/free
- Render persistent disks: https://render.com/docs/disks
- Render FastAPI deployment: https://render.com/docs/deploy-fastapi
- Render environment configuration: https://render.com/docs/configure-environment-variables
- Chroma metadata filtering: https://docs.trychroma.com/docs/querying-collections/metadata-filtering

Use the selected provider's official current SDK, structured-output, usage and data-retention documentation. Historical KOSMOS model names are evidence of that code, not a mandate to select them for Bar Cadenza.
