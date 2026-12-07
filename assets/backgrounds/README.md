# backgrounds

Production asset slot. No production assets yet. Follow docs/ASSET_SPEC.md and record source/license/approval in the asset manifest introduced in T008.

`well.png`: the work station under the bar top (T017, D030), the user's temporary painting (2212×1245, supplied 2026-12-01); the game's places are measured from it (scenes/shell.py), so a new painting needs them measured again. Its bottom row of eight bins holds the speed rack (bins 2-6, T017B) and the rocks and highball glasses (bins 7-8); the bins' front (y 533-569) is cut from it and drawn over the bottles.

`Bar_Cadenza_Backbar.png` (`bg_back_bar`): the back bar (T017B, D030), the user's painting (5120×1440, supplied 2026-12-01), shown 2560×720, two screens wide: its left half at the first turn round, its right half at the second. Each half has three shelves (tops at y 215, 371 and 534 at display size, under a cornice ending at y 65) split by a pillar (x 617-660); the bottles stand on the sections between the panels (x 376-600 and 676-1040 of each half) at 70% of their counter size, the most that fits the tallest under the shelf above. A new painting needs these measured again (scenes/shell.py SHELF_SPANS).

`menu_background.png` (`bg_menu`, the manifest's `menu` scene): the bar from the street on a rainy night, behind the main menu, language choice, settings, the pre-shift screen and the results (D058); the user's painting (1672×941, supplied 2026-12-07), shown at 1280×720 and dimmed to ~43% (scenes/shell.py MENU_DIM) so the buttons and text read first. No text is baked in.

Awaited from the user (T017B, D030; the game shows the missing-asset placeholder until then):
- `Left_Fridge_Open.png` (`bg_left_fridge`) and `Right_Fridge_Open.png` (`bg_right_fridge`): inside each open fridge (well.png's left and right doors), seen from the work station, 1280×720 (2560×1440), opaque, anchor top-left (user's, 2026-12-01). Bottles, cartons, cans and jars stand on the wire shelves (bases at y 255, 405 and 557; x 376-990 in the left one, 376-1016 in the right, clear of the conversation) at 60% of their counter size; the right fridge keeps the glasses on its bottom shelf.
