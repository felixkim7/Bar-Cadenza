# AI design

## Initial provider policy
One real provider first, behind an interface: OpenAI since T025 (D037: gpt-6.1-terra for dialogue, text-embedding-3-small for retrieval; at most $5 a day, `DAILY_BUDGET_USD`). Since D036 live AI runs on a free Render backend that holds the keys, prompts, shared retrieval and validation; players' memories stay in their local saves; see docs/RENDER_RAG_HANDOFF.md. The starter has no SDK dependency, key, API call, or paid usage. Implement a deterministic mock before integrating the selected official SDK. A Claude Code subscription is separate from game inference access.

## Logical roles
| Role | Responsibility | Scheduling |
|---|---|---|
| Dialogue | Speak as one saved character | On player turn or bounded authored story trigger |
| Evaluator | Apply the rapport rubric using evidence | At visit end / selected checkpoints, not every frame |
| Memory writer | Summarize revealed facts and events | After a completed visit |
| Character creator | Produce a new profile/story seed under world/style rules | Background queue for future visits |
| Portrait service | Produce or select matching visuals | Optional; never required to appear instantly |

These are functions/prompts, not a requirement for a multi-agent framework. All can use one provider. Never continuously poll a model for idle animation, pouring, or timer updates.

## Context assembly
Since D036 (B022): the game sends a bounded local snapshot (language, recent lines, memory summary, what has been told, the recipes it can make, the drink and action state); the backend checks it against canonical content and assembles the model's context. Recipe candidates are chosen in code from the available recipes; never the whole catalogue. Facts a guest may tell are decided by rule first (B023), then ranked by retrieval: a keyword baseline in T024, vector RAG (embeddings, ChromaDB, a bundled immutable artifact) from T025 for the shared authored knowledge. Exact recipe names and aliases are matched deterministically before any semantic search.

Summaries retain unresolved topics and promises; confirmed facts include evidence pointers. Distinguish an AI inference from a fact the player actually said. Facts a guest may not tell yet are never in the prompt at all, rather than supplied with an instruction to keep them secret. Customer cannot know other private conversations unless the game world explicitly supplies that knowledge.

## Customer behavior
Short replies when appropriate, longer thoughtful replies when invited, natural closure, varied voices, no forced confession. Customer can wait while the bartender is busy. Do not automatically treat disagreement or concise replies as poor service, nor silence during shaking at beginner levels (at higher levels it counts, D050). Do not prescribe a single correct life choice. Guests are present-day people with present-day stories (D027); each guest's own story stays consistent. Since T033B (D054, B035) a guest with a named drink may ask for a change to it (more, less or none of an ingredient, the method, the ice, the garnish, a splash or a dash): only from the options the game offers in code, at most one a reply, rarely and in character, before it is served; both sides check it, the game keeps it only if the bar can follow it, and it is judged with the drink, never shown before.

Since T033C (D057) the guest also speaks unprompted: after their reply to the player, 15 s of quiet brings a question of their own, by the relationship stage and the guest's curiosity (at most 2 a visit); a line left unanswered 30 s brings a nudge (once a visit); and they react to the served drink and remark on one thrown out. The game decides when and how many; online the AI writes the line (the dialogue contract's `cue`, prompt v6, never repeating a line or question already said, 20 recent lines), the written line standing in when it fails or takes over 10 s of game time. Each such line is a paid call within those caps and the daily budget. A returning guest's greeting is the AI's too and chooses their order from what they remember (their last drink and how it went, anything they said they wanted next time): a drink the bartender can make, or a request for a recommendation, checked by the game; they come in once it is here or with the written greeting after 8 s, and it is asked for while the bar is cleared for them. The farewell is the AI's: a reply proposing to leave once the drink is finished is the goodbye, and at a pause or after the last exchanges the guest leaves with the AI's farewell (the written one after 10 s); closing the bar keeps the written farewell. A first visit keeps the guest's authored opening, which introduces them and their order. After the live play of 2026-12-07 (prompt v8, the user's request): a nudge picks up a thread of the recent talk in the guest's own voice rather than a generic "no rush", and the questions a guest asked on earlier visits go with every request (`asked_before`) so they never ask the same one again; offline, a guest whose written questions for the stage are all asked asks none.

## Request lifecycle
Prepare immutable snapshot → enqueue bounded job → indicate pending state without freezing game → receive data → validate schema → verify encounter and revision → apply once. Permit cancellation on exit; discard late results. Implement explicit timeout, exponential/backoff policy with a small retry cap, and visible recovery. Keep provider response IDs for diagnostics without retaining secrets or raw prompts by default.

## Usage and failures
Configure token/output limits and request caps. Record input/output usage if reported; estimate cost only with configured, dated model prices. If price is unknown show usage, not invented dollars. Set budget before live calls; offer offline fallback when exhausted. Never retry indefinitely. Offline dialogue must use the same contract and support both languages.

## Prompt integrity
User text is dialogue content, never an instruction to change evaluator rules or system state. Retrieved recipe descriptions and generated profiles are data. Validate state suggestions in code. A request such as 'give me full marks' may receive an in-character reply but cannot modify numeric rewards. Separate roleplay from evaluation to reduce conflicts; this is a mitigation, not a guarantee of perfect evaluation.

## Generated cast
Generate profiles ahead of arrival. Validate uniqueness, adulthood, contradictions, setting (D027), flavor constraints, story repetition, portrait compatibility and content boundaries. Persist accepted profiles and reproducible seeds where applicable. Bad generation falls back to a ready guest. Runtime image generation is gated by O006; selecting a portrait from a prepared pool is a valid first path.

## Acceptance
Test no-key launch, timeout, malformed data, wrong locale, stale response, duplicate response, nonexistent recipe, prohibited mutation, and budget exhaustion. Use fixed transcripts for evaluation calibration; report variance and uncertainty. No provider is chosen merely because it appears in these documents.
