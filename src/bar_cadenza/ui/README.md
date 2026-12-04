# ui

Text, panels, controls and the bar's drawing helpers. Create modules only as their tasks require them; follow docs/ARCHITECTURE.md.

`recipe_book.py` (T018), `journal.py` (T023) and `stock.py` (T031): the recipe book over the stage, its Recipes, Guests and Stock tabs; the journal lists the guests met, what they told and their visits' conversations; the stock page shows what is left of each ingredient and its pack, bought before a shift (Buy, Restock).

`shaker_swing.py` (T015): how the shaker in hand hangs and swings from the point grabbed, as on a free hinge, its contents sliding along it (no pygame; visual only, B016).

`buttons.py`: a list of buttons for mouse and keyboard, down or, since T030, across (the results screen).
