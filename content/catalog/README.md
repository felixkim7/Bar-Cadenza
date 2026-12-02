# catalog

The game's authored catalogue: ingredients, glassware and recipes. Every `*.json` file here (and in content/characters) is loaded and validated at startup by `app.main.load_catalogue`. A new file is picked up without code or screen changes. Invalid content stops startup with a message naming the file, record and field.

`recipes_imported.json`, once written, is made by tools/import_catalogue.py from tools/import/recipes.csv (T039): change the CSV, never that file.

`balance.json` (T019, B018) holds the drink evaluation's tolerances and point costs; exactly one content file may hold `balance`.

T012 provides a small representative fixture set: 19 ingredients, 3 glasses, and 9 recipes covering shake, stir and build, plus one variant. These counts are fixtures, not final limits (D014). Recipes are provisional house specs. Drinks and brands may be from any period up to the present day (D027); this first set happens to use older classics. Each record states its provenance.
