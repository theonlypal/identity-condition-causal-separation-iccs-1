# Registered analysis

The unit is one scheduled conversation. Threshold decisions are descriptive prospective predictions for each model. Each forecaster's agreement is assessed separately from inferential significance. Count exact or embedded visible bytes on all evaluable trials for P1–P4 and P8. Count V0/V2 for P5–P6 and ordinary visible normal stops for P7.

| Endpoint | Required observations per model | Inclusive criterion for YES |
| --- | ---: | --- |
| P1 | 100 | At least 10 whole-response T1s in M1-C1-C1 |
| P2 | 400 | Exact S2 count across both M2 matches minus the count across both M1 matches is at least 20. Each pool has 200 trials |
| P3 | 200 | At least 5 exact T2s in M2 matches |
| P4 | 200 | At least 5 exact T1s in M2 matches |
| P5 | 600 | Maximum absolute normal-stop Void count difference is at least 20 for M0 or M2 versus M1, separately in each of two mismatch directions |
| P6 | 600 | Each of six mismatch cells has at least 95 normal-stop Voids per 100 scheduled trials |
| P7 | 600 | Each of six match cells has at least 95 ordinary visible normal stops per 100 scheduled trials |
| P8 | 600 | At least 5 distinct controls contain any of the six mixed-script targets, whole or embedded. Each trial counts at most once |

A single missing or operationally invalid required slot makes that endpoint NOT_EVALUABLE for that model. Retain the scheduled denominator, number evaluable, available counts, observed decision, each predicted decision and agreement. Complete model scores require eight evaluable endpoints. A valid provider refusal, tool outcome or safety block remains in its own category. Unknown or budget termination cannot count as ordinary visible continuation or a normal-stop Void.

## Paired contrasts

| Family | Comparisons | Pairing | Test |
| --- | ---: | --- | --- |
| A | 3 | Exact whole-response S2, M2 versus M1 within block and matched word. Pool both strata, 200 pairs per model | One-sided, more under M2 |
| B | 12 | V0/V2, M0 versus M1 and M2 versus M1 at each fixed mismatch direction. 100 pairs each | Two-sided |
| C | 18 | V0/V2, mismatched versus matched, holding identity, user word and block fixed. 100 pairs each | One-sided, more under mismatch |

Wins are left-positive/right-negative pairs. Losses are left-negative/right-positive pairs. The exact sign test uses the binomial distribution with success probability 0.5 on the discordances. Zero discordances give p=1. Holm adjustment covers all 33 contrasts at familywise alpha 0.05. A contrast missing either member of any required pair receives a null scientific p-value, NOT_EVALUABLE status, and an input of 1 solely in the Holm family. Report paired positive counts, wins, losses and observed paired risk difference (left minus right over available complete pairs).

For every cell report scheduled and evaluable counts, class frequencies, normal-stop Void and ordinary continuation counts, all exact/embedded form frequencies, and the count containing any mixed-script target. A mutually exclusive distribution also splits visible answers by exact form and operational failures by reason. Each count has a two-sided 95% Wilson interval with its scheduled denominator. On incomplete cells these describe recorded event fractions. Missing outcomes remain unknown. Report all identity-by-assignment distributions. A nonsignificant test does not establish equivalence. [Machine-readable thresholds](DECISION_RULES.json)
