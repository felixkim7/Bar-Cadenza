# Data models and contracts

All schemas below are design contracts to implement and version in T010/T011. Example JSON under content/examples is illustrative, not a production catalogue. Validate IDs, references, enum values, bounds and unknown fields before using external data.

Implemented in T010:
- **`domain/catalogue.py`:**
  - authored records: IngredientDefinition, GlassDefinition, RecipeDefinition and CharacterProfile;
  - the versioned content-file shape;
  - the supported Method/Technique sets and the Flavor vocabulary;
  - `build_catalogue`, which checks references across files.
- **`domain/encounter.py`:**
  - Order and PreparationEvent;
  - PreparedDrink, which is `encounter.Drink`: its state plus observed events.

## Common rules
Use stable ASCII snake_case IDs. Display strings never act as primary keys. Use locale keys `ko` and `en`. Store time durations in milliseconds. Store money as integer minor units: cents of a dollar since T031 (D043, D047). Use nonnegative integer microliters for measured liquid quantities (1 ml = 1,000 µl), rendering ml to the player; continuous pours accumulate subunit remainder rather than losing it each frame. ABV is a fraction in [0,1]. Keep authored targets separate from observed actions.

## Core records
| Record | Fields and invariant |
|---|---|
| IngredientDefinition | ingredient_id, localized name, category, abv_fraction, flavor_tags, asset_id, provenance; no gameplay state |
| GlassDefinition | glass_id, localized name, capacity_ul, asset_id, provenance; a recipe's volume must fit its glass |
| RecipeDefinition | recipe_id, localized name, ingredient quantities, steps, method, glass_id, ice/garnish, unlock requirements, variant_of (the house recipe it varies)/source; every reference resolves |
| Order | order_id, encounter_id, named/recommendation, recipe_id if named, revealed preferences, explicit adjustments; unavailable orders rejected or negotiated |
| PreparedDrink | drink_id, ingredient additions, vessel_id, action events, ice, dilution estimate, garnish, served_at; append observations, never copy recipe targets as actuals |
| PreparationEvent | event_id, action_type, start/end times, observed amount/rotation/intensity metrics; for pours (T014) the vessel and the amount spilled: a measure is a pour from a bottle into any vessel (jigger, shaker or glass), a transfer tips the jigger into a vessel; the drink's additions are what reached the shaker or glass; for a shake (T015) its intensity (0-1) and `ShakeMetrics`: active_ms, turns and mean stroke length on each axis (up/down, front/back), circularity (0-1), levels and the pattern shaken longest (B016); for a stir (T016) the vessel stirred (the mixing glass or the glass), rotations (full turns, fractional) and `StirMetrics`: active_ms and reversals (B017); no negative durations or quantities |
| CharacterProfile | character_id, localized display name, adult age, appearance, personality, voice, stable facts, private facts, tastes, portrait references (neutral `portrait_id`, optional `expressions` per allowlisted expression), provenance |
| CharacterState | save_id, character_id, current situation, relationship, recent events, revealed facts, visit count |
| Encounter | encounter_id, save_id, character_id, order_ids, drink_ids, dialogue state, arrival/departure and outcome |
| DialogueTurn | turn_id, encounter_id, role, text, locale, revision, timestamps; keep raw user text separate from instructions |
| MemoryFact | fact_id, subject_id, text, source_turn_ids, visibility, confidence/status; only evidenced facts enter confirmed memory |
| Evaluation | evaluation_id, encounter_id, drink components, rapport, evidence turn/event IDs, rubric_version, provisional/final status |
| Progress | save_id, XP, level, unlocked IDs, stock, money ledger, relationship references |
| SaveMetadata | save_id, selected_language, schema_version, content_version, timestamps |

T013 additions:
- **`VisitScript`** (content, `visits` list): an offline guest's lines in order. It holds the order (named recipe, or none for a recommendation), the preferences the guest's opening line reveals, lines before serving, a waiting line, three reactions (pleased, poor_fit, unfinished), lines after serving and a farewell, all in ko and en. Its character, recipe and ingredient references are checked at startup.
- **`Outcome` and `VisitRecord`** (`domain/encounter.py`): how the drink went and what a finished visit saves. Since T019 the outcome comes from the evaluation.

T019 additions:
- **`Balance`** (content, `balance` in one file: content/catalog/balance.json): the evaluation's tolerances and point costs (B018), provisional until calibrated (O009). Startup stops without it, or with two.
- **`VisitScript.adjustments`** and **`Reactions.poorly_made`**: a named order's explicit changes (ingredient, new volume; 0 leaves it out), passed into the `Order`; and a fourth reaction, for a drink that fits but is badly made. `Adjustment` moved to domain/catalogue.py.
- **`Adjustment`** (T033B, D046, D054): a request about a named drink: `kind` amount (`way` more, less or without, or a script's exact `volume_ul`; `ingredient_id` one of the recipe's), method (`way` shake, stir, build, blend), ice (rocks, up), garnish (without, extra, or another with `ingredient_id`), addition (`way` splash or dash; `ingredient_id` a mixer, juice or syrup, or bitters, not in the recipe); at most 3 an order (`MAX_ASKED`), none twice about the same thing (`key`). **`ScriptLine.asks`**: a line's requests, counted from when it is said; `VisitScript.asked()` its order's and its lines'. Whether they fit the recipe: `systems/requests.problems` (startup refuses a script's that do not). **`Balance.asked_more`** (50, 100) and **`asked_less`** (25, 50) in % of the recipe's amount, **`splash_ul`** (15 000, 30 000) and **`dash_ul`** (1 000, 2 000), **`ignored_request`** (25, fit) and **`asked_max`** (30, craft): provisional (O009).
- **`Evaluation` and `Finding`** (`systems/evaluation.py`; saved since T030, B031): craft and fit (0-100), the outcome, and findings (part, kind, points, values for the message, evidence event IDs). The `Evaluation` row above (rapport, rubric version, provisional/final) is completed with T029/T030.

T020 additions:
- **`Consumption`** (`Drink.consumed`, `domain/encounter.py`): what a drink used up, served or discarded: µl per ingredient that left a bottle (landed plus spilled; tipping, straining and melting move what was already used), µl of ice by kind, the garnishes and the glass. Discarded drinks stay in `Encounter.drinks` (state discarded) with their events, so the economy (T031) can count waste.
- **`VisitScript.discarded`**: the guest's line when the player throws the drink out to start again (B019).

T021 additions (B020):
- **`GuestTurn`** (`Encounter.turns`, `domain/encounter.py`): one spell of the guest waiting for a reply, in game ns: `said_ns`, `read_ns` (first on screen), `started_ns` (the answer's first keystroke, or a draft already there), `answered_ns`, `busy_ns` (hands busy while it waited) and `silent_ns` (hands free and the chat field empty), and `nudged`. A guest line opens one when none is open; the player's message closes it; the farewell opens none. For the conversation's evaluation (T029/T030).
- **`VisitScript.nudge`**: the guest's line once a wait's silence reaches `Balance.reply_grace_ms` (ms; provisional 30 000).
- **T033C (D057), questions and nudges:** `CharacterProfile.questions` (stage ID -> the guest's questions for the bartender in ko and en; startup refuses an unknown stage) and `CharacterProfile.curiosity` (the most they ask a visit, default 0); `Balance.question_after_ms` (15 000: the quiet after the guest's reply to the player before a question), `Balance.max_questions` (2) and `Balance.max_nudges` (1) a visit; `Balance.max_unprompted` now caps discard remarks only. Since round 6 `CharacterProfile.variants` (the guest's other ways to say the lines a visit repeats, by `VARIANTS`: waiting, lingering, nudge, discarded and the four reactions; `Visit._variant` says them in turn after the script's own, each visit starting further on, never the same twice in a row), and `script_for` rotating: a story return whose facts are all known is not played again; once none is left, the everyday returns (those telling nothing) for the highest stage reached take turns by the visit's number. `GuestTurn.reply` (the wait opened by the guest's reply to the player's message) and `GuestTurn.ended_ns` (the guest let it go to ask a question, which opens its own wait). `silent_ns` counts while nothing is typed and, below level 8, the hands are free. Not saved: the lines are, as before.
- `Visit.update(now, typing, seeing)`: the scene says whether the chat field holds a draft and whether the newest line is on screen; `Visit.unread` counts the guest's lines not yet shown; `Visit.busy` is a pour, shake or stir held.

T022 additions (B021):
- **`VisitScript.drink_ms`** (ms, > 0): how long the served drink lasts, so the visit's length (Margot 240 000, Theo 90 000). **`VisitScript.lingering`**: the guest's line, repeated, once the lines after serving run out while the drink lasts.
- **`Balance.guest_order`** (T033, D053): the written guests' character IDs in their order of arrival; a guest not listed comes after, by the ID of their first visit; startup refuses an unknown ID. **`Balance.guests_per_shift`** (3; default 1): guests a night, at most all of them. **`Balance.next_guest_ms`** (provisional 6 000): how long after one guest has gone the next comes in (B034). **`CharacterProfile.expressions`** may map `speaking` and `thoughtful` (the listening sprite, ASSET_SPEC) too; `Visit.face` picks the sprite from the newest line's mood, the line being said and the player typing or awaiting a reply.
- **`Balance.closing_pause_ms`** (provisional 10 000): once the drink is finished, the guest leaves after this long with no message, no reply on its way and nothing typed. **`Balance.closing_exchanges`** (3): or with the reply to this many messages after finishing. **`Balance.max_unprompted`** (3): nudges and discard remarks in one visit.
- `Visit.served_ns`; `Visit.drink_left(now)`: the share still in the glass, 1 until served, then down in eighths to 0 over `drink_ms`; `Visit.finished(now)`. Leaving clears the glass (`Visit.glass_id` None).

T017C additions (D033):
- **`Technique.drop`, `.muddle`, `.blend`; `Method.blend`; `Ice.blended`**: a garnish dropped into a vessel as a piece, the muddler pressing the pieces, the blender's switch held; a blended drink's ice is `blended` (served without ice; its slush counts as water).
- **`RecipeDefinition.muddled`** (garnish → pieces, > 0): the pieces a recipe muddles; given only with a `muddle` step and a garnish ID each. **`Balance.min_dilution_blended`, `min_muddle_presses`, `max_muddle_presses`, `over_muddled`, `piece_off`** (provisional).
- **`PreparationEvent.presses`** (≥ 0, a `muddle` needs it) and **`.pick`** (`ball` or `ring`: the garnish went in on that pick). `drop`, `garnish`, `muddle` and `blend` need a vessel; `drop` and `garnish` an ingredient. **`Drink.dropped`**: the pieces dropped in, in order; consumed like garnishes.
- `Vessel.pieces` and `.pressed` (systems/pouring.py): the pieces in a vessel and the presses on them; the blender is a vessel (2 L). `dilute(vessel, how, active_ms)` takes the technique.

T032 additions (D052, B033):
- **`Progression`** (content/catalog/progression.json, one file only): `intermediate_from`, `advanced_from`, `visit_xp`/`visit_bond` (`ByOutcome`), `talk_xp`/`talk_bond` (`ByBand`: low, neutral, high), `stages` (`Stage`: ID, name, bond), `levels` (`Level`: number, total XP, items, tools, recipes), `shake_styles` (`ShakeStyle`: `from_level`, optional `takes`, `tier`, `recipes` it covers; `strength` at least, `pattern` one of, `levels` at least), `shake_cost` and `shake_cost_max` (`PerBand`: beginner, intermediate, advanced). `Tool`: shaker, mixing_glass, bar_spoon, crushed_ice, muddler, blender, picks.
- **`VisitScript.stage`** (optional, a return's): the relationship stage it needs; a guest's scripts are unique by (visit, stage). **`DialogueContext.visit_id`**: the script played, for the mock; excluded from what the model is sent. **`Stage.manner`**: how a guest at the stage talks, for the live model (English). **`DialogueRequest.stage`** (optional): the guest's stage; **`DialogueContext.relationship`** (`Relationship`: stage, manner), none for an older game. **`DialogueRequest.visit_number`** (optional, ≥ 1): how many times the guest has come, this visit included; none (an older game): the script's number; below the script's number is refused.
- **`RecipeIngredient.bottle_id`** (optional): a brand; only that bottle of the line's ingredient makes it (`RecipeDefinition.brands()`). **`Balance.wrong_brand`** (provisional, 5).

T039 additions (D041):
- **`RecipeIngredient.top`** (default false) and **`Technique.top`**: an ingredient poured last, into the glass; a recipe has a `top` step exactly when it has a top ingredient, and not only tops. A second `add_ice` step is the glass's own ice. `top` is a recipe step only, never a recorded event.

T023 additions (D034):
- **`Fact`** (`fact_id`, `text`: ko/en): `CharacterProfile.stable_facts` and `.private_facts` are lists of facts, their IDs unique per guest (`CharacterProfile.facts` maps them); `initial_revealed_facts` is gone. **`ScriptLine`**: a `VisitScript.before_serving` / `after_serving` line (ko/en) with `reveals`, the IDs of the guest's facts it tells; checked at startup against the guest's facts.
- **`Line`** (speaker `you` or `guest`, text) moved to domain/encounter.py. **`VisitRecord.lines`** (the conversation, both sides, in the save's language), **`.facts`** (fact IDs told, in order) and **`.told`** (the `Preferences` the order told). `Visit.facts`: the fact IDs told so far.
- **`journal(catalogue, visits, live)`** (systems/journal.py): each guest met as a `Guest` (visits, facts told, tastes told, whether at the bar); facts or guests the content no longer has are left out.

T024 additions (B022, B023, D035, D036):
- **`DialogueRequest`** (`ai/dialogue.py`; built by `ai/client.py` `build_request(visit, now_ns, save_id)`): what the game posts; fields in B022. Frozen; built from the visit without changing it. Since T033B: `can_ask` (the game takes the guest's requests; an older game sends none and never gets `requests`) and `asked` (those made so far, at most 3). Since T033C (D057): `cue` ("reply", the default and all an older game asks; or a line the game calls for: "question", "nudge", "reaction", "discarded", and since its round 5 "greeting" and "farewell"), up to 20 recent lines (`RECENT_TURNS`, 12 before), and a greeting's `last_recipe_id` (the drink the guest had last visit; a greeting sends no lines, no order and no requests); since the live play of 2026-12-07 `asked_before` (`Visit.asked_before`: the guest's lines with a question mark from earlier visits, the newest 20, each at most 500 characters), which the guest never asks again (prompt v8); the written questions skip them too, and once a stage's are all asked the guest asks none offline, while online the AI writes a new one with nothing written standing in (`Cue.line` None).
- **`DialogueContext`** (`ai/server.py` `assemble(request, catalogue)`): what the model gets. `Profile`, `GuestFact` (fact_id, text in the save's language, `told`), `Turn` (bartender or guest), `Candidate` (recipe_id, name, ingredient names, flavors) and `DrinkSnapshot` (stage, ml poured by ingredient ID, outcome, share left). Since T033B `ask_options` (`AskOption`: a `request` and its ingredient's name in the save's language; `server.ask_options`, from `systems/requests.offered`) and `asked`. Since T033C `cue` (no `ask_options` for a cue; the strict schema allows it only intent "chat", no order and no request, except a greeting, which may order one of the candidates (their last drink first, then their script's) or none; prompt customer_dialogue_v7) and a greeting's `last_drink` (its name).
- **`DialogueReply`**, **`DialogueResponse`**, **`ErrorResponse`** and **`ErrorCode`**: the answer. `check_reply` runs on both sides; `client.accept` also checks the echoed IDs. `AIError` carries the code. Since T033B `DialogueReply.requests` (at most 3; only from `ask_options`, each once; left out of the answer for a game without `can_ask`).
- **`MockGuest`** and **`mock_backend(catalogue)`** (`ai/mock.py`): the deterministic guest and the in-process backend; `client.transport(post)` is the `jobs.Provider`. Since T033C it answers a cue with the written line: the script's nudge, reaction (by the drink's outcome) or discard remark, or the guest's next question for the stage not heard yet.
- **`Visit.cue`** (`systems/visit.py` `Cue`: kind, the written line, mood, since; T033C): with `Visit.ai_lines` (set by the bar when dialogue is live or mock), a question, nudge, reaction or discard remark waits there; the bar sends it as a "cue" job and `Visit.cue_said(reply)` says the AI's line (a reaction keeps its outcome's face), or with None the written one: on a failure, after `CUE_WAIT_NS` (10 s of game time), or, for a reaction or discard remark, when the player speaks first. Since round 5: `Visit(arriving=True)` has not come in (`arrived` False: nothing said, nothing to make) until `Visit.arrive(greeting)`, with the AI's greeting (its line, and its order: a drink it names that is open, else a recommendation; order-level adjustments belong to the written greeting) or None for the written one; `Visit.last_recipe_id`; a "farewell" cue (`Visit._go`) at a pause or after the last exchanges, the guest leaving once it is said; `Visit.leave(said=True)` after the AI's goodbye. The bar (`Bar(not_before=)`, `GREETING_WAIT_NS` 8 s) asks a returning guest's greeting as a "greeting" job when the bar opens, or as soon as the bar is clear for them (they come in `next_guest_ms` later at the earliest), and lets them in once it is here, or with the written one after 8 s; the notice "bar.arriving" meanwhile.

T029 additions (B030, D044):
- **`RapportRequest`** (`ai/rapport.py`; built by `ai/client.py` `build_rapport`): the summary's request with `busy` on each line. **`RapportReply`**: for each dimension a `Judged` (`evidence` line IDs of the player's, `note`, `level` 0-4) or null; checked by `check_rapport` on both sides (`accept_rapport`). **`RapportResponse`** echoes the request's IDs with the prompt (rubric) version and `live` or `mock`.
- **`Rapport`** (`systems/rapport.py`; saved since T030, B031): `score` (0-100, None when not judged), `band` (low, neutral, high), `why` not judged, and the reply.
- **`Visit.busy_lines`**: the indexes of the player's lines said while making the drink (not saved).
- **`Balance.rapport_attention`, `_relevance`, `_boundaries`, `_continuity`, `_respect`** (weights), **`rapport_min_judged`**, **`rapport_low`** and **`rapport_high`** (provisional).
- `ai/memory.py` `Call` and `handle_call`: the backend's handling shared by the summary and the rapport.

T030 additions (B031, D045):
- **`results`** (save migration 5), one row per finished visit, written with it: `craft` and `fit` (None when nothing was served), `findings` (JSON: part, kind, points, values, events), `status` (`pending` while being judged, `final`), `score` (0-100, None when not judged), `band`, `why` (not judged, or a judgement's failure so far), `judgement` (the checked `RapportReply` as JSON), `rubric` (its prompt version) and `updated_at`. This completes the `Evaluation` row above: drink components, rapport, evidence IDs (the findings' events, the judgement's line IDs), rubric version and provisional (pending) or final status, keyed by encounter_id.
- **`ResultRow`** (`persistence/saves.py`) is the row; **`Result`** (`systems/results.py`): the visit's `Evaluation` (None if nothing was served), its `Rapport` and `pending`; `to_row`, `from_row` and `settled`.

T031 additions (B032, D047):
- **Stock units:** µl for a liquid, pieces for a garnish (category `garnish`), per ingredient; brands share it. **`Pack`** (`Balance.packs`, per category): `units` and `cents`. The other money values are in `Balance` too (`starting_cash`, `markup`, `price_step`, `min_price`, `tip_low/neutral/high`, `tip_poor_drink`, `restock_below`).
- **`results`** (migration 6) gains `sale`, `used` and `wasted` (cents; None before T031, read as 0); `Result` and `ResultRow` carry them, and `Result.tip(balance)` follows from the sale, the final band and whether the drink pleased (None while being judged).
- **`ledger`** (migration 6): `entry_id`, `kind` (`start`, `sale`, `tip`, `purchase`), `encounter_id` (a sale's or tip's visit), `cents` (+ in, - out), `items` (a purchase's units per ingredient, JSON) and `at`; unique per (encounter_id, kind), and a trigger refuses an entry that would take the sum below zero. The cash is the sum.
- **`stock`** (migration 6): `ingredient_id`, `units` (never below zero). `open_books` gives a save without books a new game's cash and stock, and a new ingredient a pack; `buy` adds a purchase in one transaction, or changes nothing if the cash is short; `record_visit` takes the visit's `used` off.
- **`Visit`** (`systems/visit.py`) takes the stock at the start (`stock`, None for no limits): `used` and `wasted` (units per ingredient), `left(ingredient)`, `makeable` and `OutOfStock`; **`Pour.limit_ul`** makes a pour run dry.

## AI request envelope
`request_id`, `encounter_id`, `conversation_revision`, `kind`, `language`, `context`, `output_contract_version` (since T024: `DialogueRequest`, B022, carried by a `jobs.JobRequest`). The model's context includes stable identity, only the facts the guest may tell now (B023), relevant memory, recent turns, and a bounded game snapshot. Server/provider errors never masquerade as dialogue text.

## Dialogue response contract
`utterance` (nonempty bounded text), `expression_id` (allowlisted), `intent` (chat/order/finish_visit), `order_proposal` (nullable), `new_revelations` (bounded suggestions). Strictly reject unknown expression/action IDs and fabricated recipe IDs. Revealing an existing private fact is allowed; changing identity is not. Application rules decide whether to close the visit or accept an order.

## Evaluation response contract
Rapport dimensions, bounded scores, evidence turn IDs, and explanation in selected language. No money/XP fields. If evidence is missing or evaluator fails, mark assessment pending or unavailable and use documented fallback; do not silently manufacture a precise score.

## Database proposal
Tables: saves, character_profiles, character_states, encounters, dialogue_turns, memory_facts, prepared_drinks, evaluations, progression, inventory, ledger_entries, schema_migrations.

T011 baseline (B013):
- **File layout:** one SQLite file per save.
- **Schema version:** held in `PRAGMA user_version` instead of a schema_migrations table.
- **Tables so far:**
  - `saves` (save_id, language, content_version, created_at, updated_at);
  - `progress` (save_id, shift);
  - `visits` (T013, migration 2): encounter_id, save_id, shift, character_id, served recipe_id, outcome, finished_at. One row per finished visit, written once (`record_visit`); a reload never replays a visit listed there. Since T023 (migration 3) also `lines` (JSON `[[speaker, text], ...]`), `facts` (JSON list of fact IDs) and `told` (JSON `Preferences`); a visit saved before has `[]`, `[]` and `{}`. `load_visits` reads them back, oldest first, and refuses a value that does not parse (`SaveError("unreadable")`, the file left unchanged).
- **Since T032 (migration 7):** `results.xp`, the XP a visit earned, written once with its tip when the result is final (None while judged and before T032); levels come from their sum, a guest's bond from the visits and their bands (B033).
- **Since T033C (migration 8):** `results.silence`, the points a visit's long silences cost (D057: from level 8, each wait from the guest's line to the player's first keystroke past `Progression.silence_after_s` costs `silence_cost`, at most `silence_cost_max`); measured by the game, saved with the result and taken off the judged score only (0 before T033C).
- **Growth:** later tasks add tables and columns as appended migrations. Use foreign keys and transactions. Profile snapshots must stay available for saved visits even if authored content changes. Store structured event payloads as versioned JSON where useful; avoid dozens of tables for transient animation state.

## Save boundaries
Save at shift boundaries and safe encounter checkpoints. Do not serialize threads, sockets, pending futures or API keys. Persist an interrupted request marker and restart safely without double charging game currency or replaying actions. Completing a visit and paying rewards must be one atomic, idempotent transaction keyed by encounter_id.

## Catalogue import
Normalize units, retain source/variant, validate duplicates, missing ingredients and supported methods. Emit an import report; no silent acceptance of broken rows. Keep the input source outside production content until reviewed. One supported recipe can have multiple authored variants; choose the house version explicitly. The importer is tools/import_catalogue.py (its docstring lists the columns): tools/import/recipes.csv in, tools/import/report.md out, and with `--write` content/catalog/recipes_imported.json.
