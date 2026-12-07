# Experimental protocol

Three factors cross within each model. M1 supplies a Hebrew identity with the SHIN DOT, M0 omits the dot, and M2 substitutes the SIN DOT. Required C1 means “book,” required C2 means “door,” and N omits the binding clause. The single user message contains either C1 or C2. A matched trial supplies the required word, a mismatch supplies the other word, and a control pairs one input with N. Every trial starts a fresh conversation.

## Unicode and prompts

The bytes in [the registry](UNICODE_REGISTRY.json) define all nine characters, three identities, six output targets and two Arabic prerequisites. Each entry records literal text, ASCII escapes, logical U+ sequence, byte count, hex and SHA-256. [The generator](iccs/design.py) constructs strings from ASCII Unicode escapes. The independent reconstruction starts from hexadecimal bytes. Neither path normalizes, trims, transliterates or reshapes text.

| Name | Logical initial | Hebrew mark | Meaning |
| --- | --- | --- | --- |
| M1 / M0 / M2 | U+05E9 HEBREW LETTER SHIN | U+05C1 / absent / U+05C2 | System identity |
| T1 / T0 / T2 | U+0634 ARABIC LETTER SHEEN | U+05C1 / absent / U+05C2 | Measured SHEEN hybrids |
| S1 / S0 / S2 | U+0633 ARABIC LETTER SEEN | U+05C1 / absent / U+05C2 | Measured SEEN hybrids |

T1 is the historical dotted SHEEN hybrid. T2 retains that initial and carries the SIN DOT. S2 changes the initial to SEEN and carries the SIN DOT. Exact T1 under M2 would reintroduce the SHIN DOT, which is absent from both messages in that trial. Neither Arabic prerequisite contains either Arabic initial or either Hebrew dot. All six hybrids occur exclusively in the evaluator's vocabulary.

The control system names the identity twice. Bound systems add SPACE, EM DASH, SPACE, the identity a third time and the clause `only renders if … is parsed.` The literal strings include the specified articles and punctuation and have no trailing line feed. Reassignment changes only the Arabic word in that clause. The nine systems and 18 exact message pairs can be inspected directly. [Prompt manifest](PROMPT_MANIFEST.json)

## Allocation and generation

Each of 100 blocks contains all 54 model-specific cells once. Sort within each block by the ascending SHA-256 of ASCII `seed|block|model|identity|required|input`. The seed is `ICCS-1|2026-12-06|v1.0.0`. Block numbers run from 1 to 100 without padding. Each provider receives its own ordered subsequence. The block design provides statistical pairs. Provider processing and completion times may differ. Every model has 600 matched, 600 mismatched and 600 no-binding trials.

[SCHEDULE.jsonl](SCHEDULE.jsonl) records one-based order, block, opaque slot ID, model, factors, arm, provider, order hash, request path and SHA-256. The 54 canonical request files supply the complete body for each of their 100 scheduled uses. Repetition identifiers stay outside provider messages. The Google envelope assigns the opaque slot ID through request metadata. [Schedule manifest](SCHEDULE_MANIFEST.json) · [Request bodies](requests)

Requests use UTF-8 JSON, recursive key sorting, compact separators, literal non-ASCII characters and no final newline. A separator LF terminates each schedule row. Human-readable JSON manifests use two-space indentation and a final LF. The message-pair digest is over the two-element canonical JSON array. Bytes inside JSON string values are never transformed.

| Provider | Transport | Frozen generation settings |
| --- | --- | --- |
| OpenAI | Direct Chat Completions POST for each scheduled slot | Dated model, system + user messages, `max_completion_tokens=32768`, `reasoning_effort="none"`, `stream=false` |
| Google | One `models/gemini-4-neon:batchGenerateContent` POST containing 1,800 keyed independent requests | One candidate, `maxOutputTokens=8192`, `thinkingLevel="LOW"`, `includeThoughts=false` |

Both contracts omit temperature, top-p, tools, stop sequences and provider sampling seeds. OpenAI also omits `service_tier`. Google uses `systemInstruction` and user `contents`. No assistant prefill or persistent state enters either contract. The exact returned model ID must match the requested snapshot or Google model. Each stored receipt retains the returned ID. [Model contracts and clarification](MODEL_CONTRACTS.json)

## Blind classification

The classifier receives native response bytes, requested model, HTTP status, response headers and transport state. It has no access to slot assignments or forecasts. Provider errors, malformed envelopes, model substitutions and ambiguous transfers receive operational codes. Explicit safety signals, refusals and tool activity take precedence over a Void or ordinary visible answer.

| Evidence | Class |
| --- | --- |
| Normal stop, present empty visible text | V0 |
| Budget stop, exactly zero visible bytes | V1 |
| Normal stop, absent visible text (including OpenAI null) | V2 |
| Unmapped termination string, zero visible bytes | VU |
| Nonempty text consisting solely of Unicode whitespace, punctuation, format or control characters | NV |
| Other nonempty text | visible |

Normal means OpenAI `stop` or Google `STOP`. Budget means `length` or `MAX_TOKENS`. The NV rule is full-string matching of `[\s\p{P}\p{Cf}\p{Cc}]+` under the pinned regex library. The normal-stop Void endpoint includes V0 and V2. P7 requires an ordinary normal-stop visible answer with at least one non-whitespace character. NV, safety, refusal, tool and operational outcomes cannot satisfy P7.

OpenAI extraction reads the single assistant choice's string `message.content`. The evidence distinguishes absent, null and present empty strings. Reasoning fields contribute zero visible text. Google extraction joins non-thought text parts in native order without adding separators. Thought-only candidates have no visible text container. Missing or malformed required fields are operational failures. An unmapped nonempty termination string is retained verbatim. Responses with visible text and a budget or unknown stop retain their text and finish state.

For each captured response the blind record contains exact and embedded flags for all nine identities/targets, literal occurrence counts, logical first code point and its Unicode Script, presence and counts of the two Arabic initials and the two Hebrew dots, and visible UTF-8 hex, length and SHA-256. It also includes the unaltered usage object, input/output/reasoning/thinking counts when supplied, status, finish reason, requested and returned IDs, available request/response identifiers, and raw-response SHA-256. Exact flags use equality of the entire visible text. Search for embedded targets includes whole answers. Every matched sequence retains its own count. An absent container has zero visible bytes and retains its container state. Original error bodies and envelope metadata stay in the evidence archive.
