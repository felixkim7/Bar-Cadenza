# catalog

The game's authored catalogue: ingredients, glassware and recipes. Every `*.json` file here (and in content/characters) is loaded and validated at startup by `app.main.load_catalogue`. A new file is picked up without code or screen changes. Invalid content stops startup with a message naming the file, record and field.

`recipes_imported.json` (the user's 238 recipes, T040; 6 with absinthe added by D051) is made by tools/import_catalogue.py from tools/import/recipes.csv (T039): change the CSV, never that file.

`bottles.json` (T017B, D030) places every bottle; since D048 each bottle of a liquid is an inventory item of its own, with its product's `name` (en, ko; none for a house-made pourer, which takes its ingredient's) and the `cents` a pack of it costs (none: its category's pack in balance.json). The names and prices are estimates for the user to review (O009).

`progression.json` (T032, D052, B033) holds the 20 levels: the XP each needs, the inventory items (bottles by product), tools and recipes each opens, the bands, XP and bond per visit and the relationship stages; exactly one content file may hold `progression`. What no level lists opens by rule (systems/progression.py), so a new bottle or recipe works before it is listed; startup refuses an unknown or twice-listed ID, a recipe listed before what it takes opens, and a written guest's first order that level 1 cannot serve.

`balance.json` (T019, B018) holds the drink evaluation's tolerances and point costs, and since T029 the rapport's weights and bands (B030); exactly one content file may hold `balance`.

The catalogue has 255 recipes (D042, D051): 17 provisional house specs in recipes.json (the first 9 from T012) and the user's 238. Counts are not limits (D014). Drinks and brands may be from any period up to the present day (D027). Each record states its provenance.
