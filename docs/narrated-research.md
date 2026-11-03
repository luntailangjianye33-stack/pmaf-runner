# Narrated forecast assignments

Reference: [OpenHands 0.30.0](https://github.com/OpenHands/OpenHands/tree/3720e1f75b35cca65ef02888d4c7314c9fe50c86). Its MessageAction carries public text; command observations separately describe runtime output and exit status. PMAF adapts this distinction inside its existing budgeted assignment loop. It does not depend on the OpenHands server.

For a new experiment set `limits.narrated` to true **before** generating the activation limits hash. Use a new state directory. Missing or false selects the original submission protocol. Omit model_calls and tool_calls in narrated mode. Attempts have no count limit. Format errors are logged and the tool stays available for correction. Each provider call still requires a budget reservation. The response deadline, transcript size and sandbox resource limits still apply. A note attached to a tool call does not consume a separate turn.

Set `experiment.json` field `repetitions_planned` to **1** before freezing the new dataset. Set `total_answers_planned` to the number of selected questions times the number of models (192 for 32 questions and six models). Each assignment yields at most one final forecast; missing submissions remain missing. The live narrated runner rejects a frozen multi-repetition plan. The synthetic capability probe also creates one assignment per selected model.

The model may post a public progress message and select its own research steps. A tool call may include a public purpose note. Set the calculation environment to `posix-shell` for a /bin/sh script, or `python-stdlib` for Python. Approved calculations restore regular files relative to the working directory of the same assignment. The worker transfers a bounded snapshot rather than mounting a host folder. It preserves file contents (including binary data), not process state or executable permissions. Scripts can be rerun with python or sh. The workspace allows 1 MiB of file contents in total, up to 4096 files; each relative path must be portable and at most 240 characters. Links and special files are not portable workspace artifacts. Calculations with withheld results do not commit a snapshot. Use approved evidence IDs for external inputs. External research uses the screened search/fetch tools. The final action includes the numeric forecast, approved source IDs, a brief rationale, and the main uncertainty. The scoring value stays numeric. Treat notes as model statements, and the runner's review, exposure and error events as operational evidence.

On submission or hold the runner collects UTF-8 Markdown from the latest approved checkpoint into `run/notes/`. See `run/notes-manifest.json` for relative paths and hashes and `run/notes-status.json` for collection status. A collection failure is recorded separately from the forecast. Interrupted dispatch recovers committed notes without resending. An empty notes folder is valid.

Read an assignment from a VS Code terminal:

Before activation, save the complete successful probe summary and set the runtime configuration's `narrated_acceptance` to its path. Pin its exact file digest as `narrated_acceptance_sha256` in the new activation record. Startup compares the tested provider, API model ID and configuration ID to every scheduled model, and rejects partial, duplicate, failed or altered reports.

    python -m pmaf.research_timeline /path/to/assignment/audit/flight/events --follow

The report prints public notes, tool requests, review decisions, delivered evidence identifiers, errors, usage and the submission in sequence. The archived delivery records hold the exact bytes approved for inclusion in subsequent requests. Validate actual receipt in a live capability test before activation. 

Each completed shell/Python calculation on the revised worker returns CPU microseconds, elapsed nanoseconds and peak memory bytes. These are Linux cgroup v2 measurements for one calculation container. Peak memory includes the interpreter and supervisor. Install the revised worker as well as the runner when promoting a release. Previous workers can execute a calculation without returning these measurements.

The synthetic acceptance script supports `--narrated --allow-paid-probe --budget-dir PATH --budget-yen N` in addition to its models, credentials and output arguments. Run it with access to the revised sandbox socket. Use the existing preparation ledger and its cumulative cap. It requires approved search, page and calculation evidence, delivery records, and a final numeric checksum checked against the archived page. Inspect the per-model summary before starting any live forecasting experiment.

To inspect the reservation needed for one search without loading credentials, run
`python scripts/check_research_end_to_end.py --models PATH --estimate-search-reservations`.
The printed amounts use the live reservation formula. They exclude other model and review calls and are not invoice estimates. The acceptance script processes models sequentially: settled calls release unused reservations, while unsettled calls retain their reservation.
