# systems

Gameplay coordination. Follow docs/ARCHITECTURE.md: no pygame, no provider SDK calls; scenes draw the state and forward the player's actions.

`visit.py` (T013): one offline visit on the encounter tracks: greeting, scripted replies, a simplified drink (one press per ingredient, hold to mix), serving, a simple reaction, talk after serving and departure. Pouring, shaking and stirring get their own systems in T014-T017; the reaction is replaced by the evaluation of T019.
