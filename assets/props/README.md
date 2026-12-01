# props

Manipulable props, by folder:

- `glasses/`: glassware, `glass_<style>_<state>.png` (glass_coupe_empty.png).
- `ingredients/`: bottles, `bottle_<brand>_<product>_idle.png` from the label, in lowercase ASCII (bottle_bombay_sapphire_idle.png, bottle_1800_reposado_tequila_idle.png). The game's gin is bottle_tanqueray_no_ten_idle.png for now; its lemon juice and honey syrup are pourer_lemon_juice_idle.png and pourer_honey_syrup_idle.png (T017). Cans are `can_<brand>_<product>_idle.png` (can_dole_pineapple_juice_idle.png), cartons `carton_<brand>_<product>_idle.png` (carton_horizon_organic_whole_milk_idle.png); the user's files named otherwise are renamed to this when they are added (2026-12-01: the espresso pourer, three Le Fruit de Monin purées, Horizon cream and milk, Martinelli's apple juice, Vita Coco, Aroy-D coconut milk and Fee Brothers orange flower water). House juices and syrups in pourer bottles are `pourer_<contents>_idle.png` (pourer_lemon_juice_idle.png, pourer_demerara_syrup_idle.png).
- `tools/`: bar tools, `<tool>_idle.png` (jigger_idle.png, shaker_idle.png: the whole shaker, used while shaking) and a tool's parts as `<tool>_<part>_idle.png` (shaker_tin_idle.png, shaker_strainer_idle.png, shaker_cap_idle.png: the open tin and its top on the counter; mixing_glass_idle.png, spoon_holder_idle.png and bar_spoon_idle.png, the spoon lying flat with its bowl on the left).

- `garnishes/`: garnishes on a glass's rim (T017), `<garnish>.png`: lemon_twist.png, orange_twist.png, lime_wedge.png, cocktail_cherry.png, lemon_wedge.png, orange_wedge.png (supplied 2026-12-01). They sit in the compartments painted into the work station (backgrounds/well.png).
- `ice/`: ice for inside vessels (T017): ice_cube_big.png, ice_cube_small_1.png to _3.png, ice_crushed.png (a seamless tile), supplied 2026-12-01. The ice scoop, ice tongs and julep strainer go in `tools/` (ice_scoop_idle.png, ice_tongs_idle.png, julep_strainer_idle.png).

Follow docs/ASSET_SPEC.md. Every image the game uses has a record in assets/manifest.json (source, license, approval); a bottle needs one, with its mouth measured, before it can be poured.
