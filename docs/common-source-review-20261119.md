# Common source reviewer — 19 November 2026

All six forecasters use OpenAI `gpt-6.1-sol` as the source-screening helper.
The helper uses a fresh context for each evidence item, no search tools, a
1,024-token output limit, a 96,000-byte evidence limit, a 120-second request
timeout bounded by the assignment deadline, and the existing provider-default
generation settings. There is no fallback to the evaluated model.

The helper screens prohibited crowd forecasts, prediction-market information and
their derivatives. It does not choose the forecast, grade methodology, or score
the prediction. It receives evidence bytes, URLs and provenance; calculation
checks additionally receive the question, approved inputs and submitted code.
The runner does not add the forecaster identity, conversation history or final
answer to review requests. Evidence and code can themselves contain identifying
text; this is not a guarantee of perfect blinding.

The same model is also one of the evaluated forecasters. Fixed common screening
removes the per-forecaster helper assignment; it does not establish model-family
independence or absence of reviewer bias. Record allowed/withheld rates, helper
errors, latency and costs by forecaster when reporting results. Uncertain reviews
remain withheld. Costs use the existing shared experiment budget; review usage
and returned model identifiers are recorded with role `source_review`.

`pmaf.review_policy.fingerprint()` binds the model, limits and normalized reviewer
source (including prompts). Runtime configuration and activation must both carry
this value as `source_review_policy_sha256`. Every acceptance row must carry the
same value. Earlier acceptance reports cannot authorize this release. The
synthetic preflight script and production runtime both use the common factory.

This release also preserves the local preflight fixes for lock contention,
DeepSeek empty-response recovery, and outcome/operations handling. Historical
data and registrations are not rewritten. A new local test/registration package
does not by itself activate or deploy a VM service.
