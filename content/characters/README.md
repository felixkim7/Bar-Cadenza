# characters

Authored guest profiles, in the same content-file shape as content/catalog and validated with it at startup.

`portrait_id` is the neutral portrait; `expressions` maps other allowlisted expressions (pleased, disappointed, ...) to their portraits when the art exists. Startup stops if any of them is missing from assets/manifest.json. An expression without art is shown in words.

A guest's file can also hold the guest's offline visit scripts (`visits`, T013): lines before and after serving, a line for when the player throws the drink out and starts again (`discarded`, T020), a line for when the player has gone quiet for the reply grace (`nudge`, T021), how long the served drink lasts and a line for when the talk runs out while the guest still drinks (`drink_ms` and `lingering`, T022), reactions (pleased, poor_fit, poorly_made since T019, unfinished) and farewell in ko and en. A visit with a named order (`recipe_id`) may list `adjustments` (T019): an ingredient and the volume the guest asked for, 0 to leave it out; the drink is judged against them.

T012 adds one offline guest, `margot_hale`, written to match the user's temporary patron art and rewritten as a present-day guest under D027 (a call-center team lead who sews her own vintage-style dresses). Her name, age and story are proposals for the user to review. She is a fixture, not a cast limit (D015).

T022 adds a second offline guest, `theo_park` (theo_park.json), for a short visit: a line cook who stops in for one daiquiri to celebrate his first dish going on the menu, before his bus. His name, age, story and lines are proposals for the user to review; his portraits (`character_theo_neutral`, `_pleased`, `_disappointed`) are listed in the manifest and show the missing-art placeholder until the user supplies them. Guests take turns by shift: Margot on odd shifts, Theo on even ones.

T032 round 4 (D052): a return may need a relationship `stage` (from content/catalog/progression.json). Margot's and Theo's story returns (`*_return`, with their secrets) need Acquaintance; until a guest reaches it, their casual return (`margot_hale_casual`, `theo_park_casual`) plays: small talk, no secret and no new fact. Both casual returns are Claude's drafts for the user to review. A guest's visits are numbered 1, 2, …, one script per number and stage; a return that needs a stage needs a return before it (or at its number) that needs none.
