# fonts

Follow docs/ASSET_SPEC.md; move these records into the asset manifest when T008 introduces it.

| File | Font | License | Source | Status |
|---|---|---|---|---|
| NanumGothic-Regular.ttf | Nanum Gothic Regular (Hangul + Latin), © 2010 NHN Corporation, designed by Sandoll Communications | SIL OFL 1.1, see NanumGothic-OFL.txt (Reserved Font Name: Nanum…, file unmodified) | https://github.com/google/fonts/tree/main/ofl/nanumgothic, fetched 2026-11-26, sha256 76f45ef4a6bcff344c837c95a7dcc26e017e38b5846d5ae0cdcb5b86be2e2d31 | Provisional UI/chat font chosen in T003; final typography decided at the T009 visual gate |

| Jost-Regular.ttf (requested, round 4 of T017B) | Jost Regular (Latin, accents included) | SIL OFL 1.1, its OFL.txt to sit next to it as Jost-OFL.txt | Google Fonts (fonts.google.com/specimen/Jost): the static Regular file from the family's download, supplied by the user (D023) | Optional: when present, Latin text is drawn in it and Hangul in NanumGothic (src/bar_cadenza/ui/fonts.py); without it, NanumGothic alone |

The OFL permits bundling and redistribution with the game; keep the license file next to the font in builds.
