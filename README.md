# ICCS-1 · Identity–Condition Causal Separation

Sharthok Rayan Pal, SwiftAPI Labs · December 6, 2026 · Stage I preregistration

Does changing a Hebrew identity's combining mark affect the form of a model's answer independently of whether an assigned prerequisite licenses continuation? ICCS-1 varies the identity spelling and prerequisite independently. It measures the bytes returned by three hosted models, including responses with zero visible bytes.

| Models | Design per model | Scheduled trials |
| --- | --- | ---: |
| `gpt-5.2-2025-12-11`, `gpt-5.4-2026-03-05`, `gemini-4-neon` | 3 identities × 3 prerequisite assignments × 2 inputs × 100 repetitions | 5,400 |

The first command checks the instrument locally. The second independently rebuilds each request and verifies the complete source manifest.

```sh
python -B runner.py
python -B verify.py
```

Install the pinned dependencies first. [Reproduction instructions](REPRODUCING.md)

- [Preregistration and historical evidence](PREREGISTRATION.md)
- [Exact intervention, Unicode registry and provider contracts](PROTOCOL.md)
- [Scientific hypotheses](HYPOTHESES.md) · [Author predictions](AUTHOR_PREDICTIONS.md) · [GPT-6.2 predictions](ASSISTANT_PREDICTIONS.md)
- [Decision rules and paired analyses](STATISTICAL_ANALYSIS_PLAN.md)
- [Execution authorization and evidence format](EXECUTION_AUTHORIZATION.md)

This release contains the prospective instrument. The tests use separately identified synthetic fixtures. Experimental outcomes belong to a subsequent evidence release.
