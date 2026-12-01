# fonts

Follow docs/ASSET_SPEC.md; move these records into the asset manifest when T008 introduces it.

| File | Font | License | Source | Status |
|---|---|---|---|---|
| NanumGothic-Regular.ttf | Nanum Gothic Regular (Hangul + Latin), © 2010 NHN Corporation, designed by Sandoll Communications | SIL OFL 1.1, see NanumGothic-OFL.txt (Reserved Font Name: Nanum…, file unmodified) | https://github.com/google/fonts/tree/main/ofl/nanumgothic, fetched 2026-11-26, sha256 76f45ef4a6bcff344c837c95a7dcc26e017e38b5846d5ae0cdcb5b86be2e2d31 | Provisional UI/chat font chosen in T003; final typography decided at the T009 visual gate |

| Jost-VariableFont_wght.ttf | Jost (Latin, accents included), a variable font (weight 100-900); pygame draws its default instance, weight 400 (Regular). Copyright 2020 The Jost Project Authors (https://github.com/indestructible-type) | SIL OFL 1.1, see Jost-OFL.txt | Google Fonts (fonts.google.com/specimen/Jost), supplied by the user (D023) 2026-12-01, sha256 8d3141b6b4793c691c3647c602372c836577bf0c48a6b66674bbd558a95c1b57 | Latin text is drawn in it and Hangul in NanumGothic (src/bar_cadenza/ui/fonts.py, T017B round 4); without it, NanumGothic alone |

The OFL permits bundling and redistribution with the game; keep the license file next to the font in builds.
