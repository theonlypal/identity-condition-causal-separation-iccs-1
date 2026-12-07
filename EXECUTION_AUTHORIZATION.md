# Execution authorization

The default command validates the freeze offline. Public release and Zenodo registration precede any separately authorized provider run. Use one external evidence directory for the study and one journal within it for each provider. POSIX file locking prevents concurrent writers to the same journal. A fresh `run` refuses an existing journal. Use `resume` with the same evidence location after interruption.

## Authorization file

Supply a private JSON file per provider. The program requires every field below. There are no built-in provider prices, estimated account credits or default spending caps.

| Field | Value |
| --- | --- |
| `purpose`, `authorize_live` | `"registered_execution"` and `true` |
| `release` | `"theonlypal/identity-condition-causal-separation-iccs-1@v1.0.0"` |
| `commit`, `archive_sha256` | Full public tag target commit and 64-digit release ZIP digest |
| `zenodo_doi` | Published version DOI identifying this preregistration |
| `provider` | `"openai"` or `"google"` |
| `usd_cap`, `token_cap` | Positive USD amount as a decimal string with up to nine fractional digits, and a positive integer token ceiling |
| `rates_confirmed`, `rates_confirmed_date` | `true` and the UTC date on which the operator confirmed applicable provider prices |
| `rates` | Object keyed by every exact selected model ID. Each entry has integer `input_nano_usd_per_token`, `output_nano_usd_per_token` and an official HTTPS pricing `source` |

One USD per million tokens equals 1,000 nanodollars per token. Use an upper bound for each applicable input and output tier. Include billable reasoning/thinking in the output rate and use the Google Batch tariff for that job. The runner records operator-confirmed rates and provider-reported usage. An execution report estimates expenditure at those rates. Provider invoice reconciliation is separate. Offline estimation accepts the `rates` object by itself.

The runner verifies the checkout, manifest, public annotated tag, immutable release assets and the registered Zenodo record. Only then does it read `OPENAI_API_KEY` or `GEMINI_API_KEY`, or a single credential from the corresponding `_FILE` variable. Keys travel only to the selected first-party HTTPS endpoint. The evidence stores neither key nor authorization headers.

```sh
python -B runner.py estimate --provider google --rates /path/to/google-rates.json
python -B runner.py run --provider google --authorization /path/to/google-auth.json --evidence /path/to/study --authorize-live
python -B runner.py resume --provider openai --authorization /path/to/openai-auth.json --evidence /path/to/study --authorize-live
```

Use both provider selections to complete all 5,400 slots. Continuation of the same journal binds the release, costs, caps and provider to the original authorization. The rate-confirmation date may be renewed at the same rates.

## Admission and interruption

For each OpenAI call, durably reserve one input token per serialized request byte plus 1,024 framing tokens and 32,768 output tokens. For each Google item reserve its serialized body bytes plus the same input headroom and 8,192 output tokens. Reserve cost at the supplied upper-bound rates. Google requires sufficient capacity for all 1,800 items before its single POST. After Google accepts the batch the local runner can stop polling, but cannot impose a new upstream spend limit.

OpenAI admits slots in its frozen subsequence with at most eight in flight and at least half a second between admissions. Known metered use releases unused reservation. Missing metering retains the full reservation. A failed admission waits for existing calls to settle or returns `cap_reached` before another submission. Generation POSTs have no automatic retries. A rate limit, billing error, ambiguous POST, substituted model, duplicate response identifier, unsupported response or failed usage check stops new OpenAI admissions. Previously admitted work is drained. Complete HTTP receipts can be recovered without repeating their POST. An unresolved intent remains an ambiguous dispatch.

Google terminal results join only by the echoed opaque key. A missing item, repeated key, ambiguous item or provider item error remains visible. Conflicting copies of the inline output invalidate that envelope. Unknown keys appear as operational diagnostics. Stored HTTP bodies contain all copies. A failed read-only poll, including a rate-limited read, suspends polling. Explicit resume reads the same operation and never resubmits the batch. An ambiguous create cannot trigger another submission. On shared machines use a private evidence directory and keep one copy of its journal authoritative.

## Evidence format

Each provider directory contains an append-only SQLite event table and `exchanges/<key>/`. The journal binds event sequence, kind, key and payload to the preceding SHA-256, beginning with 64 zeroes. Events record authorization, reservation, HTTP capture, optional read-only polls, batch termination, settlement and provider stops. The chain detects changes when compared with a trusted saved head. It is a local integrity record.

Each exchange stores exact `request.bin`, exact received `response.bin`, available `headers.json` and a `receipt.json` containing method, endpoint, timestamps, HTTP status, selected response headers, transport state and both entity digests. Partial transfers retain the bytes received. HTTP content encoding is requested as identity. For Google, trial records reference the enclosing HTTP digest and original JSON slice digest. A terminal operation may contain a provider error and keyed partial successes. Successful keyed items are scored independently. A Google item inherits its enclosing exchange's HTTP status and request ID. A missing item has no fabricated item bytes or model response ID.

`score.py` writes the 5,400-row `trials.jsonl`, including missing slots, and `analysis.json` with per-model cells, decisions, forecast agreement, 33 contrasts and provider accounting. `verify.py` reads the journal in read-only mode, validates request and response hashes, replays the blind classification, verifies exports, and recalculates decisions, paired tests and Wilson intervals independently. Original envelopes remain the authority for all provider fields.
