# characters

Authored guest profiles, in the same content-file shape as content/catalog and validated with it at startup.

`portrait_id` is the neutral portrait; `expressions` maps other allowlisted expressions (pleased, disappointed, ...) to their portraits when the art exists. Startup stops if any of them is missing from assets/manifest.json. An expression without art is shown in words.

A guest's file can also hold the guest's offline visit scripts (`visits`, T013): lines before and after serving, a line for when the player throws the drink out and starts again (`discarded`, T020), a line for when the player has gone quiet for the reply grace (`nudge`, T021), reactions (pleased, poor_fit, poorly_made since T019, unfinished) and farewell in ko and en. A visit with a named order (`recipe_id`) may list `adjustments` (T019): an ingredient and the volume the guest asked for, 0 to leave it out; the drink is judged against them.

T012 adds one offline guest, `margot_hale`, written to match the user's temporary patron art and rewritten as a present-day guest under D027 (a call-center team lead who sews her own vintage-style dresses). Her name, age and story are proposals for the user to review. She is a fixture, not a cast limit (D015).
