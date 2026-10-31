# Provider-native search

The research loop defaults to `native_search=True`. A search action uses the
forecast model's provider and model ID; its `backend` field must equal that
provider. There is no cross-provider fallback. Search uses a separate retrieval
call with the model-generated query; experimental question text is not added to
that retrieval call. This is a provider-native retrieval helper, not a single
uninterrupted provider conversation. DeepSeek uses its dedicated Search API.

| Forecast provider | Search interface |
| --- | --- |
| OpenAI | Responses `web_search`, one maximum tool call |
| Anthropic | Messages `web_search_20250305`, one maximum use |
| Google | GenerateContent `google_search` |
| DeepSeek | `/v1/tools/search`, five results with page content requested |
| Alibaba Cloud | Singapore multimodal-generation API, SSE, native web search |

The adapter uses the assignment's credential source and flight recorder.
`reserve(call_id, wire)` runs before the request and must include tool/search fees
as well as model tokens in its upper bound. `settle` receives the raw response and
an explicit native-search marker. A pricing adapter must retain the reservation
when it cannot establish charges; missing token usage is never zero cost. Google
and Alibaba may execute multiple internal queries in one call. Their bounds must
cover that behavior before production activation. HTTP failures and interrupted
calls are not retried automatically.

The raw API response/SSE packets, timestamps, request body, provider, model,
returned search metadata and source URLs are recorded. The result is quarantined
by ResearchAudit and delivered only after the independent reviewer approves it.
Known prediction-market/crowd domains are blocked. Content review must also cover
republications, quotations and derived probabilities on otherwise ordinary sites.
URL fragments are retained in original evidence and removed only from fetch URLs.
No structured sources, truncated replies, incomplete SSE or prohibited URLs cause
the search to be held rather than treated as successful research.

Provider-side retrieval models can encounter sources before PMAF receives their
results. The recorder covers API-visible evidence; it cannot establish all pages
read internally or prevent every internal exposure. Strict end-to-end prohibition
of such exposure requires a retrieval interface that permits pre-delivery review.
Record this limitation in the experimental conditions. Independent content review
and production pricing remain required integrations; this adapter does not certify
their readiness.

## Acceptance on 2026-10-30 (Japan time)

Seven bounded paid calls used a public Eurostat GDP-definition query, not an
experimental question. OpenAI Sol, OpenAI Luna, Gemini and Qwen passed in the first
round. Claude initially reached its output limit, then passed with a concise
retrieval instruction and 2048-token ceiling. DeepSeek's live response passed
after reparsing its saved response with fragment normalization (no additional
call). Provider/model availability and actual search results were confirmed;
production scheduling, source-content decisions and billing settlement require
separate acceptance.

Receipts: `../live_acceptance_20261030/native_search_all/`,
`../live_acceptance_20261030/native_search_anthropic_recheck/`.
Run `scripts/check_native_search.py --help` for the bounded probe command.

## Official interface references

- https://platform.openai.com/docs/guides/tools-web-search
- https://github.com/anthropics/anthropic-sdk-python/blob/main/examples/web_search_stream.py
- https://ai.google.dev/gemini-api/docs/generate-content/google-search
- https://api-docs.deepseek.com/guides/search/
- https://help.aliyun.com/en/model-studio/web-search

Documentation was checked with Context7 and official provider documentation.
Saved live responses are the evidence for the selected API IDs and endpoints.
