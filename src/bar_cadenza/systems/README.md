# systems

Gameplay coordination. Follow docs/ARCHITECTURE.md: no pygame, no provider SDK calls; scenes draw the state and forward the player's actions.

`visit.py` (T013): one offline visit on the encounter tracks: greeting, scripted replies, the drink (pick a bottle, pick any vessel, hold to pour, finish; tip a full jigger into a vessel; close the shaker (strainer, then cap), hold and move it to shake; hold the glass to stir), serving, a simple reaction, talk after serving and departure. Stirring gets its own system in T016; the reaction is replaced by the evaluation of T019.

`pouring.py` (T014): vessels with a capacity, and a held pour whose amount comes from the total game time held, so frame rate never changes it (B015).

`shaking.py` (T015): one hold of the shaker read from the pointer on two axes (up/down, front/back): strokes, active time, intensity, circularity and levels, the same at any frame rate, and the style (pattern, levels, strength) read from them: live from the last second, and for the hold as the pattern shaken longest (B016). `ShakerTop` times the strainer and cap going on and off (D029).
