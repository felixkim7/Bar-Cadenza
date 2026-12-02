# Asset production specification

## Visual gate before batch production
T009 assembles one scene, one patron, a bottle, jigger, shaker and dialogue/recipe panels at normal gameplay size. Confirm readability, hierarchy, perspective, contour weight and lighting before producing the catalogue. Baseline layout is 1280×720 logical pixels. Export sizes, scaling and DPI follow "Visual baseline" below (B012). The user approved the baseline, prop scale and light direction on 2026-11-28 (D024).

## Visual baseline (T009, B012; approved 2026-11-28, D024)

### Canvas and scaling
- Every scene draws on a 1280×720 logical canvas.
- The game is per-monitor DPI-aware. SDL scales the canvas once, fractionally and smoothly, to fill the window, with bars only on the axis whose ratio differs.
- The window opens at 80% of the desktop.
- The inverse pointer mapping was verified on real windows. Measured on a 2880×1800 display at 150%.
- **Limitation:** text and art are upscaled from the canvas, so they are soft rather than pixel-sharp at high DPI. Native-resolution rendering is the upgrade path (T043).

### Camera
- The view is the bartender's, across a two-tier bar. The user's counter art, 2026-11-27, set it.
- The guest stands behind the raised customer rail, whose top is at logical y 459.
- Tools stand on the lower work surface, y 513–584.
- The cabinets below, y 599–720, sit under the typing field.
- The pour view (T014) zooms 2× so the chosen vessel's rim shows at (640, 330), between the panels; it draws from the 2× exports, so supply them at no less than 2× (already required).

### Layout
- **Guest:** in the middle; the art is placed bottom-centre at (640, 600), and the rail hides about the bottom 28%.
- **Conversation transcript:** left, (16, 44, 340×548).
- **Recipe card:** right, (1060, 44, 204×332), on Champagne paper; a longer card scrolls (D030). Actions sit below it, the same width.
- **Typing field:** across the bottom, (16, 604, 1248×108).
- **Room:** drawn at about 78% brightness, so the guest and tools read first.
- **No overlap:** panels, buttons and the field never overlap a tool (tested).

### Export sizes
Supply each image at no less than 2× its logical display size; larger is fine. Keep the aspect within 1%, or the loader warns about stretching. The loader scales each image once, at load. The 2× source also serves later native-resolution rendering.

| Asset kind | Display (logical px) | Example export | Notes |
|---|---|---|---|
| Room background | 1280×720 | 2560×1440 | Opaque. |
| Counter | 1280 wide, height from the art | 2560 wide | Transparent above the rail. |
| Character | 400×500 | 800×1000 | Common canvas across all expressions. |
| Bottle | 70×210 | 140×420 or larger, 1:3 | |
| Shaker | 64×160 | 128×320 or larger, 2:5 | |
| Jigger | 38×70 | 6:11 | |
| Work station (T017, `bg_well`) | 1280×720 | 2560×1440 | Opaque; looking down at about 45° under the bar top; anchor top-left. |
| Back bar (T017B, `bg_back_bar`) | 2560×720 | 5120×1440 | Opaque; two screens wide, the back wall's shelves; anchor top-left. Bottles are separate sprites at 70% of their counter size (supplied: Bar_Cadenza_Backbar.png). |
| Fridges (T017B, `bg_left_fridge`, `bg_right_fridge`) | 1280×720 | 2560×1440 | Opaque; each open fridge seen from the work station (Left_Fridge_Open.png, Right_Fridge_Open.png): bottles, cartons, cans and jars on its wire shelves (60%), the right one's glasses and cups on its lower two shelves at the same 60%; anchor top-left. |
| Speed rack (T017B) | — | — | Painted into the work station (well.png): its bottom row of bins; bottles stand in them at 75% of their counter size. |
| Ice scoop, tongs (T017) | 110×45, 110×30 | 220×90, 220×60 | Side view, working end on the left (pivot there: they tip it down into a vessel). |
| Julep strainer (T017) | 100×35 | 200×70 | Side view; sits in the mixing glass's rim (pivot) when it strains. |
| Garnishes (T017) | 40×40 | 80×80 | Side view as it sits on a glass's rim (lemon twist, orange twist, lime wedge, lemon wedge, orange wedge, cocktail cherry, green olive; a rim coating such as the Tajín rim is a straight horizontal strip, scaled to the glass's rim and bent round it in code); anchor where it touches the rim (a wedge's slit). Margins are fine: the manifest sizes the canvas so the object is the right size. |
| Garnish containers (T017) | — | — | Painted into the work station (well.png): six open compartments along its top, two garnishes to each since T017C (the last half: the picks). |
| Muddler (T017C) | 127×142 as supplied (164 along it) | 2× | Lying diagonally, its head up right; pivot at its foot. It leans in the spoon's holder and is drawn upright in the vessel while muddling. |
| Blender (T017C) | 273×273 | 2× | Front view, whole; its jar is the top 163 px (lifted off to pour; pivot at its spout) with its inside outlined in the manifest. No brand or labels baked in (the supplied art has them: to review). |
| Cocktail picks (T017C) | 7×89, 7×86 | 2× | Upright, the point down (pivot there); garnishes are drawn on them in code. |
| Ice (T017) | big cube 35×35, small cube 18×18, crushed 128×128 | 70×70, 36×36, 256×256 | Clear or translucent; three small-cube variants; crushed is a seamless tile. Laid out in code inside see-through vessels. |

### Anchors
- **Room:** top-left (0, 0).
- **Counter:** bottom-centre at (640, 720).
- **Characters:** bottom-centre. Keep the waist line consistent across expressions.
- **Props:** bottom-centre on the base contact point, so bases rest on the work surface at y ≈ 574–580. If an export has empty space below the base, the manifest anchor's y fraction points at the base instead (the shaker uses 0.936).
- **Hit regions:** measured from the visible art, not the whole image box, so empty margins never catch the pointer.

### Prop scale
Props share about 7 logical px per cm, so a bottle, shaker and jigger agree with each other (approved, D024).

### Light direction (D024)
All new art follows this. The current images are temporary drafts and are not relit; the patron in particular stays as it is until the user supplies new art.

- **Key:** a warm amber key from above and slightly in front, from pendant lamps over the bar. Heads, shoulders, bottle shoulders and the bar top catch it, and shadows fall straight down.
- **Rim:** a restrained amber rim from the wall sconces behind the guest, on both edges.
- **Fill:** cool navy only from the windows in the room.
- **Props:** take the key highlight on top and the near (viewer-facing) side.

### Code-drawn states (not assets)
- The hover and selection outline in Whiskey Sour, with the tool name.
- The shaker while shaken (T015, B016): the whole shaker image held at the pointer by the point grabbed and going back, and its intensity meter. On the counter the shaker stands open: the tin, with the strainer and cap each in its own spot beside it (the user's part art); closing arcs the strainer, then the cap, onto the tin, and opening or serving moves them back (D029). In hand, the whole shaker image is rotated about the point grabbed as it hangs and swings (B016).
- The bar spoon while stirring (T016, B017): it rises out of its holder when picked, arcs over to the stirred vessel and back, and goes round inside it (the lying-down spoon art rotated upright about its bowl, `pivot`, which rests at the holder's `pivot` on the counter); the guide ring, its arc and dead middle, and the speed meter.
- The views and panels (T017, D030): the tilt down to the work station (the view moves down; the work station is drawn below the counter), the arrows on the panels and for looking down and up, and the panels' strips.
- The missing-asset placeholder.
- The pour view (T014, D028): the zoom, the bottle's move and tilt (the upright art rotated about its pivot), the pour stream and the liquid in a glass, in each ingredient's colour; overflow running down a vessel, its puddle on the counter and a brimming jigger's or full glass's surface. The user may replace the stream and liquid with art later.

## Naming and manifest
Use stable IDs and paths such as character_violinist_neutral, prop_jigger_idle and bg_bar_midground. Manifest records: asset_id, relative file, kind, canvas dimensions, display dimensions, anchor, draw layer, optional pivot/hit region, state/expression, source/license and approval status. Since T014 a bottle's `pivot` is its mouth and the jigger's its rim (they tilt about that point when pouring) and a vessel's `liquid` (glasses, the jigger, the shaker) is its inside outline from rim to bottom, whose top row is where overflow runs from, and `surface` (the jigger, the shaker tin and glasses) is the opening oval as x, y, w, h: a full glass fills it, a brimming jigger shows its liquid there, and overflow runs from its ends; all in display pixels and measured from the art. Since T016 the mixing glass has `liquid` and `surface` like the glasses; the spoon holder's `pivot` is where the spoon's bowl rests in it, and the bar spoon's `pivot` is its bowl's tip on the shaft's axis (the art lies flat, bowl on the left). Avoid localized words in filenames. Props sit in `assets/props/glasses`, `ingredients` (bottles named `bottle_<brand>_<product>_idle.png` from the label, e.g. `bottle_bombay_sapphire_idle.png`) and `tools`.

## Layers
Separate distant room, midground architecture, customer, counter/occluders, manipulable props, effects, and UI. The exact draw ordering depends on the camera; test hands and glasses behind/in front of the counter. Background shelf bottles may be painted decoration; usable bottles must be separate sprites. Never make a background object clickable merely because it resembles a bottle.

## Export rules
PNG RGBA for sprites needing transparency; avoid matte fringes. Keep common canvas/anchor across a character's expressions. Maintain source files separately from export assets, with provenance. Background format can be optimized after visual comparison; no automatic lossy conversion of small text/tool states. UI text remains rendered and localizable.

## Character set baseline
Neutral, speaking, listening/thoughtful, pleased, concerned and disappointed expressions are proposed starting coverage, not six required personalities. Use pose changes selectively. Blink/mouth overlays or small frame sequences are optional; do not require skeletal animation. Check hand position and counter alignment. Generated art needs the same review as authored art.

## Props
Bottle selection/highlight, measuring level, pour stream, shaker idle/active, spoon rotation, vessel liquid/ice state, glass and garnish states. Hit regions may be slightly larger than visual silhouette for usability but must not overlap ambiguously. Material read comes from few deliberate highlights, not photorealistic reflections.

## Selective animation
Allow subtle lamp/rain effects, blink, breathing or small gestures only if they preserve focus and performance. Cache loaded/scaled assets; no disk read or image generation per frame. Reduce ambient motion via settings when implemented.

## Sound (T042, B028)
WAV or OGG in assets/audio/music (music and room sound) and assets/audio/sfx, any sample rate, named for the action in snake_case; loops should have no silence at either end. Each has a record in the manifest's `sounds`: sound_id, file, kind, optional gain, source, license and approval. Sounds come from the user (D023).

## Approval checklist
Readable at normal scale; palette roles respected; same contour family; coherent perspective; matching light direction; clean transparency; correct anchor; working interaction state; no UI or localized text baked into sprites (bottle labels and brands are fine, D026); documented source/license (ChatGPT unless the user says otherwise, D025). Do not claim production approval because an image looks attractive in isolation.
