# systems

Gameplay coordination. Follow docs/ARCHITECTURE.md: no pygame, no provider SDK calls; scenes draw the state and forward the player's actions.

`visit.py` (T013): one offline visit on the encounter tracks: greeting, scripted replies, the drink (pick a bottle, pick any vessel, hold to pour, finish; tip a full jigger into a vessel; close the shaker (strainer, then cap), hold and move it to shake; pick the bar spoon, hold the mixing glass or the glass and circle to stir), serving, a simple reaction, talk after serving and departure. The reaction is replaced by the evaluation of T019.

`journal.py` (T023): what the player knows about each guest met, folded from the saved visits and the one under way: only facts a line revealed and tastes told.

`pouring.py` (T014): vessels with a capacity, and a held pour whose amount comes from the total game time held, so frame rate never changes it (B015).

`shaking.py` (T015): one hold of the shaker read from the pointer on two axes (up/down, front/back): strokes, active time, intensity, circularity and levels, the same at any frame rate, and the style (pattern, levels, strength) read from them: live from the last second, and for the hold as the pattern shaken longest (B016). `ShakerTop` times the strainer and cap going on and off (D029).

`stirring.py` (T016): one stir read from the pointer's angle about the stirred vessel: unwrapped across 0°/360°, with a dead middle, jumps and jitter left out, a stretch counted once it makes a full turn; full turns, active time and reversals, the same at any frame rate (B017).

`rapport.py` (T029): the conversation's score, the game's own arithmetic on a checked judgement (ai/rapport.py): weighted levels, bands, and what is not judged (B030).

`results.py` (T030): a finished visit's result, the drink's evaluation and the conversation's rapport, as the save keeps it, and how one still being judged is settled (B031); since T031 its bill and tip.

`economy.py` (T031): prices, what stock is worth, sales, tips, packs and Restock, in whole cents (B032, D047). `visit.py` takes the bar's stock: an empty bottle or garnish cannot be picked, a pour runs dry, and the visit reports what it used and wasted.

`progression.py` (T032): levels from XP, in bands; what each level opens (content/catalog/progression.json, else by rule) and the startup check; XP per visit; each guest's bond and stage; the shake style a recipe is asked at a level (`shake_style`, judged in evaluation.py with `shaking.drink_style`); the bond a return's stage needs (`needs`, for `visit.script_for`) (D052, B033). `visit.py` and `recipe_book.py` take the player's `Progress`: what the level has not opened is not offered, picked or counted.

`visit.py` since T033 (D053, B034): the night's guests (`guests_for_shift`: `guests_per_shift` of them in `guest_order`, taking turns when there are more guests than seats), the next not yet seen to (`next_guest`), each guest's script (`script_for`); `Visit.face` picks the guest's sprite.

`requests.py` (T033B, D046, D054): what a guest asks of their named drink: whether requests fit the recipe (`problems`) and the recipe a served drink is judged against (`judge`): each request made as asked is met, made the house way is a fit finding of its own, made some third way is craft's usual finding against what was asked. `evaluation.py` scores against it; the recipe card shows the house recipe only.
