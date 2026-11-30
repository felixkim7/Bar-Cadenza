# systems

Gameplay coordination. Follow docs/ARCHITECTURE.md: no pygame, no provider SDK calls; scenes draw the state and forward the player's actions.

`visit.py` (T013): one offline visit on the encounter tracks: greeting, scripted replies, the drink (pick a bottle, pick any vessel, hold to pour, finish; tip a full jigger into a vessel; hold the shaker to mix), serving, a simple reaction, talk after serving and departure. Shaking and stirring get their own systems in T015-T016; the reaction is replaced by the evaluation of T019.

`pouring.py` (T014): vessels with a capacity, and a held pour whose amount comes from the total game time held, so frame rate never changes it (B015).
