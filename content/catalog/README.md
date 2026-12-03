# catalog

The game's authored catalogue: ingredients, glassware and recipes. Every `*.json` file here (and in content/characters) is loaded and validated at startup by `app.main.load_catalogue`. A new file is picked up without code or screen changes. Invalid content stops startup with a message naming the file, record and field.

`recipes_imported.json` (the user's 232 recipes, T040) is made by tools/import_catalogue.py from tools/import/recipes.csv (T039): change the CSV, never that file.

`balance.json` (T019, B018) holds the drink evaluation's tolerances and point costs, and since T029 the rapport's weights and bands (B029); exactly one content file may hold `balance`.

The catalogue has 249 recipes (D042): 17 provisional house specs in recipes.json (the first 9 from T012) and the user's 232. Counts are not limits (D014). Drinks and brands may be from any period up to the present day (D027). Each record states its provenance.
