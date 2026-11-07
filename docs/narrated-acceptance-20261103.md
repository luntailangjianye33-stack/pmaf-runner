# Live capability test, 3 November 2026

Six API models were each assigned the same synthetic task once. No economic forecast was dispatched. Each model could choose additional actions within its assignment. The VM stored the original report at `/var/lib/pmaf/qa-single-20261103/run/summary.json` and one flight log per model under the same directory. The source archive used for the live run had SHA-256 `87c17cae7beb1d6c49c3a1e676c985e1285007640f2781e5faaf9070de49c182`.

| Model | Received final value | Original / revised offline check | Observation |
|---|---:|---|---|
| OpenAI Sol | — | Fail / Fail | Found and fetched the page. The calculation produced 3901033. The reviewer received the input ID but could not inspect the page bytes, and withheld the output. |
| OpenAI Luna | — | Fail / Fail | The first model response exhausted the output token allowance. |
| Anthropic Sonnet | 3901033 | Fail / Pass | The correct integer followed a full SHA-256 digest on stdout. |
| Google Flash | 3901033 | Fail / Pass | The search provider returned a redirect to the official page. The calculation printed the labelled result after the hash. |
| DeepSeek Flash | — | Fail / Fail | The API returned 3901033 in a final action, but one of three cited IDs had not been delivered. The runner withheld that submission. The page and calculation were recorded, with no approved search receipt. |
| Alibaba Qwen | — | Fail / Fail | Search activity was recorded; no final submission was received. |

The original task required an integer submission and links to the search, retrieved page and calculation. Post-run scoring now accepts a provider redirect recorded in the acquisition chain and supplementary stdout lines when the independently verified final numeric result agrees. This replay used saved evidence and did not call a model. Keep both verdicts and do not treat the diagnostic replay as prospective acceptance of a new release.

The VM recorded 52 reservations with no outstanding unsettled calls. The conservative ledger total was JPY 331.705461 against the newly authorized JPY 2,000 probe cap. Provider invoices may differ. The production experiment remained inactive. The revised reviewer and recovery logic have not been evaluated in a second paid run.
