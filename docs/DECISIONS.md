# Decision register

Status vocabulary: **confirmed** = user decision; **baseline** = reversible implementation proposal; **open** = not selected. Baselines may be refined with evidence; never silently override a confirmed choice.

## Confirmed
| ID | Decision |
|---|---|
| D001 | pygame-ce and other libraries are allowed. |
| D002 | Aim for the full game within the existing deadline; preserve playable phase checkpoints for submission if incomplete. |
| D003 | Windows is the first target. |
| D004 | Korean and English options; language chosen when a new game starts. |
| D005 | Primarily free typing; suggested replies later. |
| D006 | Time does not pause during chatting or busy preparation. Player can answer afterward. |
| D007 | Start with one AI provider and allow later expansion. |
| D008 | Personal/course demo first; leave architectural room for broader audiences and Steam. |
| D009 | Characters: flat-color Western cartoon, recognizable adults, varied silhouettes and expression. |
| D010 | Props: matching flat-color illustration; legible silhouettes/materials. |
| D011 | Background: classic 2D animation painting with limited Art Deco editorial influence. |
| D012 | Oxblood, burgundy, navy, charcoal; aged brass/amber accents; emerald sparingly. |
| D013 | 1920s–1930s speakeasy atmosphere; layered raster assets. Content need not be period-correct (D027). |
| D014 | Vast recipe/ingredient collection rather than a six-drink cap. |
| D015 | More than three characters; each has a story; conversation is a major activity. |
| D016 | Short and long conversations, including during mixing and after service. |
| D017 | Chat behavior affects the result alongside the drink. |
| D018 | Levels unlock drink possibilities, ingredients, richer encounters, and earning potential. |
| D019 | Python 3.14 instead of the 3.12 baseline (user decision 2026-11-26; 3.14 is installed locally, 3.12 is not). |
| D020 | Deadline 2026-12-01. Go as far as possible in dependency order; do not reduce the dev plan or scope (user decision 2026-11-26). |
| D021 | Chat input: Enter sends at once, including a syllable still being composed; Shift+Enter inserts a line break; held Backspace/Delete/arrows repeat; no composition underline. Supersedes 'composition Enter must not submit' (user decision 2026-11-26, after the T003 IME test). |
| D022 | Game time measures physical actions (pour duration, shake/stir duration and intensity, ice/dilution) and lets bartending and conversation run at once; it is not a countdown on the whole evening (user statement 2026-11-26). Resulting O008 policy: typing, reading, recipe browsing, busy actions and pending AI never pause time; Esc opens a pause menu (Resume / Main menu) that stops time; losing window focus or minimizing opens the same menu and ends any held action; a window drag/resize stall adds no time; other gaps stay capped at 1 s. |
| D023 | All artwork and assets (images, character images/portraits, backgrounds, props, icons, animation frames, fonts, audio) are supplied by the user. Claude always asks for each needed asset with its spec and location, and never generates, draws, downloads or otherwise sources assets itself. Code-drawn UI and the runtime missing-asset placeholder are not assets (user decision 2026-11-26). |
| D024 | T009 visual baseline approved (user check 2026-11-28): the B012 composition, text readability in ko/en, window resizing and the prop scale of about 7 px/cm. **Light direction for all new art:** a warm amber key from above and slightly in front (pendant lamps), shadows straight down; a restrained amber rim from the wall sconces behind the guest; cool navy fill only from the windows; props highlighted on top and on the viewer-facing side. All current images are temporary drafts; the user may supply relit art later. Do not relight or rework the current patron now. Supersedes O007 except palette values. |
| D025 | Temporary images the user supplies are ChatGPT-generated unless the user says otherwise; record that as their source without asking (user statement 2026-11-28). |
| D026 | The game aims to be realistic. Bottles and other props may carry real label text and brands, as long as the art style stays consistent with the flat-colour props (ART_DIRECTION). UI and localized text are still never baked into sprites (user decision 2026-11-28). Trademark clearance for a public or Steam release (D008) is not decided. |
| D027 | Setting (user decision 2026-11-30; settles O004). **Look and atmosphere:** a Prohibition-era (1920s–1930s) speakeasy bar, as in D011–D013 and ART_DIRECTION. **Guests:** every guest is a present-day person with a present-day job, life and story (modern technology and topics included); Margot was rewritten this way (user decision 2026-11-30). **Drinks and brands:** classic or modern, from any time up to the present day. Content is not checked for period accuracy. |
| D028 | Pouring rules (user decisions 2026-11-30, T014). **Pour flow:** pick an ingredient, then the place to pour it; the bottle comes over, the view zooms in on that vessel, holding it tilts the bottle and pours, releasing sets the bottle upright, and Finish pour zooms out. **Vessels:** the player may pour into any vessel on the counter, not only the one the recipe names; the choice is recorded and judged later. **Liquid:** the pour stream and the liquid in glasses are drawn in code for now, in each ingredient's colour; the user may supply art later. **Overflow (2026-11-30):** an overflowing vessel shows liquid running down its sides and a puddle on the counter that grows with the spill and stays until the drink is served; a nearly full jigger shows its liquid at the rim (brimming), a full glass fills its top oval, and the shaker overflows from the seam under its strainer. Code-drawn too. **Free pours:** pouring straight into the shaker or a glass shows no amount (the jigger still shows what it holds). **Overpour:** shown since T014 (the spill as it happens; after serving, each ingredient's ml and how far over or under its target, the total and the spill). Spills and overpours will cost both points (T019) and money (T031), provisionally; not applied yet. |

## Engineering baselines
| ID | Baseline | Revisit when |
|---|---|---|
| B001 | Python 3.14 (D019), uv, Pydantic, SQLite, pytest, Ruff | Compatibility experiment shows a concrete issue |
| B002 | One desktop process; network worker + bounded queue; main thread owns UI/state | Distribution requires a server |
| B003 | Authored JSON catalogue, SQLite runtime saves, stable IDs | Import scale justifies a different storage layer |
| B004 | One foreground customer at a time; background ambience only | User requests simultaneous service |
| B005 | Regulars plus expandable newcomers; generated text profiles as a planned later module | Cast policy finalized |
| B006 | Separate craft, preference-fit, and rapport results | Playtesting/calibration |
| B007 | 1280×720 logical layout, scalable window; export sizes, scaling and DPI set in B012 (T009) | T009 visual test |
| B008 | Persist language per save; do not translate past transcripts on load | User chooses mid-save language switching |
| B009 | Busy-action-aware reply grace; no automatic pause; network delay never directly penalizes rapport | Timing playtest |
| B010 | Main-menu and explicit pause behavior left separate from the no-chat-pause rule; pause policy settled in D022 (T007) | Playtest shows the pause menu or focus pause misfires |
| B011 | PyInstaller one-folder windowed build; resources via app/paths.resource_root (bundle or repo root, never cwd); user data in %LOCALAPPDATA%/BarCadenza via platformdirs (T005) | A Windows build or distribution issue appears |
| B012 | Visual baseline (T009, details in ASSET_SPEC "Visual baseline"). **Canvas:** scenes draw on the 1280×720 logical canvas. **Scaling:** the game is per-monitor DPI-aware and SDL scales the canvas once, fractionally and smoothly, to fill the window; bars appear only on the axis whose ratio differs. **Opening window:** 80% of the desktop. **Camera:** the bartender's view across a two-tier bar. **Exports:** art at ≥2× its logical display size, with the aspect within 1%. **Anchors:** bottom-centre for characters and props. **Props:** a shared scale of about 7 logical px per cm. | Text or art looks too soft at a tested DPI (render at native resolution, T043), or the user changes the camera |
| B013 | Saves (T011). **Files:** one SQLite file per game in %LOCALAPPDATA%/BarCadenza/saves. **Schema:** the version is held in `PRAGMA user_version`; append-only migrations are applied inside the load's transaction. **When:** at shift boundaries, when a game starts and when a shift ends (storing the next shift). **Continue:** loads the newest file by modification time. **Failures:** a save that cannot be read, or comes from a newer version, is reported and left byte-for-byte unchanged; a failed write rolls back and shows a notice instead of claiming success. | A save/load menu is added, or migration testing (T045) needs backups before upgrading |
| B014 | Offline visit (T013). **Script:** each guest's offline visit is authored content (`visits` in the guest's character file); the guest answers each player message with the next line, whatever was typed, and repeats a waiting line until served. **Drink:** one drink per visit, chosen from recipes unlocked at level 1; one press adds the next ingredient at its recipe volume, holding the shaker shakes or stirs (3 s counts as mixed). **Reaction:** pleased if the drink is finished and fits what the guest said (named recipe, or the revealed dislikes, avoided ingredients and spirit); otherwise poor_fit or unfinished. **Departure:** after the guest's lines after serving run out, or when the bar closes. **Checkpoint:** a finished visit is saved once by encounter_id, so a reload does not replay it; leaving mid-visit saves nothing and the visit starts over. **Guests:** scripts rotate by shift, so with one script the same guest comes every night. | Pouring, shaking, stirring and finishing (T014-T017), evaluation (T019), visit pacing (T022), live dialogue (T024-T026) or returning guests (T028) replace the matching part |
| B015 | Measured pouring (T014, D028). **Pick:** an ingredient row on the recipe card or a bottle on the counter that has art (picking it again puts it down). **Target:** then click a vessel: the jigger (60 ml), the shaker (750 ml) or the recipe's glass (its capacity). **Pour view:** the view zooms 2× on the vessel's rim, drawn from the 2× art; the bottle comes over (0.3 s), tilts 130° about its mouth while the vessel is held (0.2 s) and stands upright on release; the recipe card stays usable, so the next bottle can be picked without leaving the view; Finish pour zooms out and puts the bottle back. **Amount:** 20 ml/s from the moment of the press, computed from the total game time held, so it is the same at any frame rate and no fraction is lost; the tilt is only drawn. Releasing anywhere or losing focus stops it. **Overflow:** what does not fit spills and is recorded (`spilled_ul`). **Jigger:** a full jigger is clicked, then clicked onto a vessel to tip it in, all at once (user decision 2026-11-30: click to tip): a transfer event per ingredient at the click; on screen it comes over, tilts about its rim, empties and goes back (1.15 s), and the view stays on that vessel. **Drink:** what was poured straight into the shaker or glass, or tipped in from the jigger; serving pours the shaker into the glass (straining: T017). **Mixing:** holding the shaker with nothing picked, once the drink has anything in it. | Playtests need per-bottle rates, dashes for bitters or a double jigger; T016/T017 add the mixing glass, glass choice and straining |

## Open decisions and latest responsible task
| ID | Decision | Needed by | Default approach until answered |
|---|---|---|---|
| O001 | Submission requirements (deliverable format); deadline is confirmed in D020 | T046 | Ask before T046; keep dependency order |
| O002 | First AI provider, model, key ownership and spending cap | T004 live branch / T025 | Mock provider; zero paid calls |
| O003 | Final catalogue source and target size | T039 | Curated fixtures and importer contract |
| O005 | Authored/generated cast balance and whether runtime story generation is mandatory for submission | T034 | Plan generation module without counting it as confirmed scope |
| O006 | Runtime image generation vs prepared/modular portraits | T035 | Prepared portrait pool supplied by the user (D023) |
| O007 | Still open: any exact palette values beyond the five named roles. The visual baseline and light direction were approved as D024 (T009); resolution, scaling and asset sizes are baseline B012. | T041 | The five named palette roles only; no invented approved colors |
| O009 | Currency/world location, progression thresholds, and score weights | T031 | Configurable illustrative values clearly labeled |
| O010 | Human-only or mixed species cast | T034 | Human fixtures only; no anthropomorphic cast assumed approved |
| O011 | Content boundaries and intended rating | T024 / T034 | Adult patrons and everyday issues; sensitive themes reviewed explicitly |
| O012 | Voice, multiple simultaneous guests, alternative controls | Future expansion | Out of initial committed implementation |

Do not turn every open decision into an upfront blocker. Ask at its dependency boundary; preserve work that can proceed. New user decisions supersede older proposals. Update this register and affected docs/tasks together.
