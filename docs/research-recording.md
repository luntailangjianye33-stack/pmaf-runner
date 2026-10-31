# Research tools and flight recording

## Research condition

The 29 October revision v1.1.0 permits external search, documents/data downloads,
coding and calculations. The six selected models are gpt-6.1-sol, gpt-6-luna,
claude-sonnet-5-5, gemini-3.8-flash, deepseek-flash and qwen3.5-397b-a17b.
API access and generation settings still require runtime acceptance. An alias may
change provider-side weights; record returned versions and provider notices.

Crowd forecasts and prediction markets cannot be viewed, acquired, used or cited.
The same applies to copied quotes, market odds, summaries and derived probabilities.
An absent citation does not excuse prohibited use. Domain blocking is an initial
filter; content review is required before model exposure, including search snippets.

## Implemented interfaces

`ResearchAudit.execute` wraps an injected tool operation and records start, failure
or completion. Adapters return raw bytes, content type and source URLs. Completed
results remain quarantined until an independent review allows them. `record` also
supports import of downloads, searches, calculation outputs and extracted text.
`review` records classification, reviewer and reason. `deliver` checks approval,
time window and exact byte correspondence before returning text for a model turn.
PDF/XLSX originals and extracted text use separate linked events. Calculation
inputs refer to approved event IDs. A trusted adapter must capture code, environment,
stdout/stderr, exit status and output artifacts; registering an event does not
execute code or validate the mathematical method.

`FlightRecorder.append` stores observable events with sequence numbers, UTC time,
correlation IDs and previous-event hashes. Text artifacts are content-addressed.
`invoke` captures a model/tool call and sanitized failure. `verify(checkpoint)`
detects changed or missing events relative to a saved checkpoint. Preserve head
checkpoints off-VM to detect tail deletion; local chaining alone is not an external
timestamp, signature or protection against full privileged rewriting.

`HttpTransport(..., recorder=recorder)` records the provider/model, exact request
body, returned body, request ID, elapsed time and errors. It redacts its active
credential before saving, including echoed credentials. Supply other secrets through
`FlightRecorder(..., secrets=...)`. Never pass authorization headers, cookies or
signed credential URLs as ordinary tool metadata. Binary evidence has its own hash;
sanitized log content has a distinct hash. UTF-8 decoding of response bodies uses
replacement on invalid input, so the displayed text is not a byte-exact binary archive.

## Per-assignment storage

```text
run/<experiment>/<question>/<model>/<repetition>/
  binding.json
  attempts/<id>/start.json, finish.json
  events/<id>/payload.bin, receipt.json, review.json, delivery.json
  flight/
    identity.json
    events/00000001.json ...
    artifacts/<sha256>.bin
    runtime/scheduler.lock
```

Record prompts, API-visible responses, tool choices and results, code and files,
errors/retries, usage and cost (unknown values remain null), budget stops,
source-selection summaries when actually returned, and the final answer.
Private hidden model reasoning is unavailable. Do not fabricate a reasoning trace.
Observational replay does not promise bit-identical model regeneration.

## Research runtime components (30 October)

`research_loop.run_assignment` implements a bounded multi-turn JSON action loop.
It requires the assignment recorder, independent evidence review, and cost
reservation/settlement callbacks. It saves a final answer once; an interrupted
assignment is held for review before any resend. This component is not yet wired
to the production scheduler.

`research_budget.ResearchBudget` persists shared integer micro-yen reservations
under an OS lock. A call reserves its verified maximum cost before sending.
Unknown charges keep the reservation across restarts. Settled costs release the
unused portion; a price-bound overrun blocks further reservations. The production
adapter must supply verified rates, exchange-rate assumptions and all tool costs.

`public_research` implements bounded HTTPS acquisition with public-address checks
and redirect checks. The direct-search prototype has not passed live relevance
acceptance and must remain disabled in production.

## Acceptance still required

Search relevance, extraction adapters, credential-free isolated computation,
live six-provider multi-turn execution, cost pricing, remote backups and scheduler
integration still require acceptance. The legacy scheduler remains mock-only.
The loop enforces recording; the reusable HTTP transport retains optional recording.
Nine bounded connectivity calls were made on 29 October using a separate "OK"
probe. All six selected endpoints returned successful responses across the initial
calls and rechecks. One recheck returned "OK." rather than exactly "OK"; that is
a format-check failure. No real prospective question was sent in those probes.

Offline verification: 7 recorder tests, 8 research audit tests and 14 existing
provider tests passed. The revised dataset passes manifest and 51-file reproduction
checks; original target histories, thresholds, scales and schedules are unchanged.
# Provider-native search integration

`run_assignment` now defaults to each forecast provider's own search service.
See [native-search.md](native-search.md) for routing, evidence boundaries, costs,
acceptance receipts and remaining production gates. The frozen question set is
unchanged; runtime search configuration must be versioned with the release.
