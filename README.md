# PMAF Runner

PMAF Runner implements the execution workflow for **Prospective Macroeconomic Announcement Forecasting (PMAF)**: prepare an evaluation set, schedule forecast requests, retain responses, resolve outcomes from official releases, and calculate scores.

The repository contains the Python runner, JSON schemas, configuration templates, deployment scripts, and synthetic tests. Evaluation datasets and experiment outputs are managed separately.

## Current status

Version **0.8.1** is a development candidate. The scheduler, submission store, and analysis workflow currently support **simulated forecasts**. HTTPS provider adapters and credential-loading components are available, while their integration into a production execution workflow remains pending.

The repository includes a 72-hour offline VM trial and a separate health monitor. Trial completion must be established from the run's evidence; the presence of these scripts does not establish that a trial has passed. Production acceptance also requires live API tests, verified publication timing, outcome extraction checks, and confirmed notification delivery.

## Workflow

```text
Official sources and experiment settings
    -> Evaluation-set construction and validation
    -> Pinned questions, materials, and model settings
    -> Scheduled mock forecasts and response records
    -> Outcome resolution from official release material
    -> Brier score / squared error / normalized squared error
    -> CSV analysis and operational evidence
```

The code retains the term `qb` (question bank) for the evaluation set and `account` for an individual question record. Responses, outcomes, scores, and execution state are stored outside the pinned `qb/` directory.

Implemented components include:

- Source acquisition with provenance records and content hashes.
- Evaluation-set construction, schema validation, input previews, and offline reconstruction.
- SQLite job tracking and response-file reconciliation after interruptions.
- Simulated scheduling, deadline checks, budget reservations, and duplicate-send prevention.
- Official-release parsing, outcome records, scoring, and CSV export.
- Backup and restore utilities, Google Cloud monitoring, and Ubuntu/systemd deployment files.
- Candidate manifests that detect changes in code, configuration, and evaluation inputs.

## Requirements and installation

Use **Python 3.12**. The package declares `>=3.12,<3.13`. Run the following commands from the repository root.

### Linux or macOS

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock -r build-requirements.lock
.venv/bin/python -m pip install --no-deps --no-build-isolation .
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -v
```

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.lock -r build-requirements.lock
.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation .
.venv\Scripts\python.exe -m pip check
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The installation uses the existing distribution name `pmaf-qb-prototype`; Python modules are imported as `pmaf`. For development, replace the package-install command with `pip install --no-deps --no-build-isolation -e .` using the same virtual environment.

## Run the offline acceptance checks

The acceptance matrix uses bundled synthetic fixtures and blocks socket creation during its tests. It exercises forecast collection through score export, backup restoration, invalid and missing responses, schedule changes, acquisition failures, budget exhaustion, and recovery behavior.

Choose a new output directory for each invocation:

```sh
.venv/bin/python scripts/check_step8.py --out ../pmaf-check-new
```

On Windows, use `.venv\Scripts\python.exe` in place of `.venv/bin/python`.

Read `result.json` and `tests.txt` in the output directory. A successful matrix reports `status: PASS`, `paid_model_calls: 0`, and `live_connections_verified: false`.

For a repeated offline trial:

```sh
.venv/bin/python scripts/soak_step8.py --out ../pmaf-soak-new --hours 72
```

The trial checks source consistency between cycles. Each restarted run measures its own duration and retains a separate evidence directory. See [the VM trial guide](docs/trial-72h.md) for the 32-question preview workflow, systemd service, restart handling, and completion criteria.

## Evaluation sets and execution records

A runner-compatible experiment has the following structure:

```text
experiment/
├── qb/                       # Pinned questions, materials, rules, and manifest
├── protocol/                 # Experiment, model, runtime, and scheduler settings
├── runtime/                  # SQLite ledger and execution state
├── submissions/<run_id>/     # Requests, attempts, raw responses, and receipts
├── outcomes/<target_id>/     # Resolved values and extraction evidence
└── analysis/                 # Scores and CSV summaries
```

External evaluation datasets require conversion and validation against the runner's schemas. The archived English 32-question dataset used by `trial_32.py` provides input previews; the repeated acceptance cycles use separate synthetic fixtures.

Model configuration templates preserve planned model identities. Verify provider availability, exact API model IDs, parameters, prices, and authentication before enabling any paid connection. The current production-freeze command deliberately rejects production certification while the live execution path and acceptance evidence remain incomplete.

## Repository layout

| Path | Contents |
| --- | --- |
| `src/pmaf/` | Collection, validation, scheduling, storage, outcome resolution, scoring, and operations |
| `src/pmaf/providers/` | Provider request/response formats, mock transport, and guarded HTTPS transport |
| `schemas/` | JSON schemas installed with the `pmaf_schemas` package |
| `config/` | Collection settings, series registry, and unverified model templates |
| `scripts/` | Acceptance checks, endurance trials, calendar checks, and monitoring helpers |
| `deploy/` | Ubuntu installation scripts, systemd units, and configuration examples |
| `tests/` | Unit tests and small synthetic or archived fixtures |
| `docs/` | Workflow, deployment, recovery, and readiness notes |

## Credentials and deployment

Keep API keys, private keys, credential files, and experiment outputs outside Git. Local credential settings reference a private file by absolute path. Google Cloud deployments can reference pinned Secret Manager versions through the VM's service account. Credential checks report configuration status; provider authentication requires a separate connection test.

The HTTPS transport disables paid calls by default. Review the [credential guide](docs/credentials.md) before a connection test. Treat systemd files as deployment-specific examples: review project identifiers, installation paths, experiment paths, permissions, and monitoring settings before installation.

The 72-hour trial service isolates network access. Its separate monitor publishes health metrics to Cloud Monitoring. Cloud VM charges still apply during an offline trial.

## Documentation

Some detailed development notes are currently in Japanese.

- [Linux deployment](deploy/README.md)
- [Scheduling and recovery](docs/scheduler.md)
- [Provider adapters](docs/providers.md)
- [Credential loading](docs/credentials.md)
- [Outcome resolution and scoring](docs/outcomes.md)
- [Backups, restoration, and monitoring](docs/operations.md)
- [Candidate preparation and production blockers](docs/release.md)
- [Offline VM trial](docs/trial-72h.md)
- [Trial health monitoring](docs/trial-monitor.md)
- [Experiment postponement](docs/postponement.md)

## License

[MIT](LICENSE).
