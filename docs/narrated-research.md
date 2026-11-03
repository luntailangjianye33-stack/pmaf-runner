# Narrated forecast assignments

Reference: [OpenHands 0.30.0](https://github.com/OpenHands/OpenHands/tree/3720e1f75b35cca65ef02888d4c7314c9fe50c86). Its MessageAction carries public text; command observations separately describe runtime output and exit status. PMAF adapts this distinction inside its existing budgeted assignment loop. It does not depend on the OpenHands server.

For a new experiment set `limits.narrated` to true **before** generating the activation limits hash. Use a new state directory. Missing or false selects the original submission protocol. Omit model_calls and tool_calls in narrated mode. Attempts have no count limit. Format errors are logged and the tool stays available for correction. Each provider call still requires a budget reservation. The response deadline, transcript size and sandbox resource limits still apply. A note attached to a tool call does not consume a separate turn.

Set `experiment.json` field `repetitions_planned` to **1** before freezing the new dataset. Set `total_answers_planned` to the number of selected questions times the number of models (192 for 32 questions and six models). Each assignment yields at most one final forecast; missing submissions remain missing. The live narrated runner rejects a frozen multi-repetition plan. The synthetic capability probe also creates one assignment per selected model.

For the November 6 protocol, submit one finite numeric forecast and at least one nonempty English Markdown note. For example, send `{"action":"note","markdown":"I used the supplied history."}` followed by `{"probability":0.4}`. A point forecast can use `{"prediction":2.1,"markdown":"I used the latest supplied observation."}`. A note can also be a regular .md file under notes/ in the approved workspace. Notes can be any length within the session resource limits, in any structure. The runner archives them before accepting the result. Missing notes and invalid values elicit a warning within the original assignment.

Research steps, citations, formatting of intermediate calculations and the substantive quality of the notes are reviewed later. Search and calculation are optional. Existing screening of retrieved information and the prohibition on crowd forecasts and prediction markets continue to apply. The deadline and budget remain binding.

This local revision makes notes mandatory where the November 3 OSF amendment described them as optional. Record the amended rule and the new acceptance specification before deployment. Preserve earlier results under their original criteria.

Before activation, save the complete successful probe summary and set the runtime configuration's `narrated_acceptance` to its path. Pin its exact file digest as `narrated_acceptance_sha256` in the new activation record. Startup compares the tested provider, API model ID and configuration ID to every scheduled model, and rejects partial, duplicate, failed or altered reports.

    python -m pmaf.research_timeline /path/to/assignment/audit/flight/events --follow

The report prints public notes, tool requests, review decisions, delivered evidence identifiers, errors, usage and the submission in sequence. The archived delivery records hold the exact bytes approved for inclusion in subsequent requests. Validate actual receipt in a live capability test before activation. 

Each completed shell/Python calculation on the revised worker returns CPU microseconds, elapsed nanoseconds and peak memory bytes. These are Linux cgroup v2 measurements for one calculation container. Peak memory includes the interpreter and supervisor. Install the revised worker as well as the runner when promoting a release. Previous workers can execute a calculation without returning these measurements.

The synthetic acceptance script supports `--narrated --allow-paid-probe --budget-dir PATH --budget-yen N` in addition to its models, credentials and output arguments. Run it with access to the revised sandbox socket. Use the existing preparation ledger and its cumulative cap. The model receives a synthetic forecasting question. The probe accepts a valid result and a saved Markdown note. The IANA checksum verifier is retained only for interpreting earlier trials. Inspect the per-model summary before starting any live forecasting experiment.

To inspect the reservation needed for one search without loading credentials, run
`python scripts/check_research_end_to_end.py --models PATH --estimate-search-reservations`.
The printed amounts use the live reservation formula. They exclude other model and review calls and are not invoice estimates. The acceptance script processes models sequentially: settled calls release unused reservations, while unsettled calls retain their reservation.
