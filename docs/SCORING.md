# Evaluation and feedback

Confirmed: conversation contributes alongside preparation. Baseline: separate craft, preference fit and rapport. Weights, visibility, tips and thresholds remain tunable proposals, not approved values.

## Deterministic drink evaluation
Craft uses recorded quantities and preparation events against the selected house recipe, including explicit requested adjustments. Normalize unit conversion, compare with configurable tolerances, and explain consequential errors. A recipe calling for less sweetness must not be penalized for deviating from the unadjusted syrup target. Recommendation mode accepts multiple suitable recipes.


Guest requests (T033B, D054, B035): each is judged once. Made as asked, nothing is lost; made the house way (ignored), a fit finding of 25; made some third way, craft's usual finding against what was asked (an amount's at most 30). A vague more is 50% to 100% more, a vague less 25% to 50% less, a splash 15 to 30 ml, a dash 1 to 2 ml, all provisional (O009). What was asked is never shown before the drink is judged: the player has to catch it in the conversation.

Preference fit uses only actionable information revealed to the player: dislikes, strengths, desired flavors, restrictions. Private character preferences may affect natural dialogue, but cannot create an unexplained deduction for information the player had no opportunity to learn. Clearly prohibited ingredients receive explicit feedback; no real-world clinical claims from the simulation.

Timing/intensity/dilution are gameplay approximations. Define and calibrate tolerances; do not claim physically exact taste simulation. Frame-rate independence is required.

## Rapport rubric
Built in T029 (B030, D044): the model gives each dimension a level from 0 to 4 with the player's lines it rests on, or null without evidence (prompts/rapport_evaluation_v1.txt); the game makes the score (systems/rapport.py) with the weights in content/catalog/balance.json: attention 25, relevance 20, boundaries 20, respect 20, continuity 15, provisional (O009).

| Dimension | Positive evidence | Avoid rewarding |
|---|---|---|
| Attention | References a specific detail accurately | Generic long sympathy paragraphs |
| Relevance | Follow-up connects to the customer's topic | Asking unrelated questions to extend chat |
| Boundaries | Respects refusal and asks before advice where useful | Extracting secrets or forcing a confession |
| Continuity | Remembers an established preference/event | Claiming unseen/private facts |
| Respect | Constructive, non-dismissive response | Automatic agreement with every claim |

Use evidence turn IDs. Accept multiple reasonable responses; no required sentiment or life decision. Do not grade the player's grammar, Korean/English choice, typing speed, or delayed response during active preparation. Do not score by number of messages.

## Feedback and rewards
End-of-visit response connects outcomes to specific actions. End-of-shift summary may show component scores and learning points. Since T030 (D045, B031) the results screen shows the drink's craft, fit and findings with their costs, and the conversation's score out of 100 with a mood word, then each judged area's note with the player's line it rests on; no number per area. Keep AI wording separate from authoritative numeric reward calculation. No AI-generated money/XP updates. Rewards are applied once per encounter transaction. Since T031 (D047, B032) a bill runs under them: the sale, the tip, what the stock used was worth, of that what was wasted, the net and the cash.

Evaluator failure must be explicit in development logs and handled without a fake failure score. Provisional reward behavior (D043, D044): not judged is the neutral tip; under 40 low, from 70 high, else neutral; settled once, when the player leaves the results screen; do not repeatedly award rewards on reevaluation. The tip (T031, D047): the band's share of the drink's price (low 5%, neutral 15%, high 25%), halved when the drink did not please, none without a sale; paid once, when the result becomes final (at once when not judged). Calibration set includes respectful disagreement, venting without advice, busy-action delay, ignored explicit preference, and prompt-injection attempts: tests/rapport_cases.json, judged live by the paid check `test_live_rapport_calibration` (backend/tests/test_backend.py).
