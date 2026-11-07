# PMAF runner

## Update: 1 November 2026

[Audit supplement and production-start record](docs/operations-20261101/README.md): post-freeze corrections are documented; the frozen dataset is unchanged. Services were confirmed active on 1 November, with the first question opening scheduled for 2 November at 19:00 JST.


PMAF builds prospective economic forecasting questions and preserves forecasts, official outcomes, and loss records. Python 3.12 is required.

## EU main study, 20 November–22 December 2026

The 32-question EU main study uses a separate frozen dataset and excludes the November preflight sessions. Runner checks the French Agreste and Czech Statistical Office release schedules before opening and preserves evidence for each decision. At release time, it looks for official workbooks and queues their values and actual publication times for reviewed entry via `python -m pmaf.live_outcomes`. Where source identity or early publication remains uncertain, affected questions stay on hold.

The local dataset manifest binds questions, inputs and policy. Activate this study using an external record with the matching manifest hash, verified OSF registration ID and submission time, and acceptance results. Build and inspect the schedule with `python -m pmaf.runtime_plan --dataset DATASET --out PLAN.json`.

## Current execution scope

The 31 October 2026 operational release connects scheduled dispatch, six provider
models, native search, independent returned-source review, downloads, isolated
calculation, baseline submission, official outcome collection, scoring, backup,
and health monitoring. The legacy mock scheduler remains available separately.

The November version 1.2 evaluation set contains 32 questions across eight fields,
with six models and three repetitions (576 assignments). OSF registration
[ud2jz](https://osf.io/ud2jz/) is approved and embargoed until 31 January 2027.
The deployed service passed startup and restart checks on 31 October and was
waiting for its first opening, 2 November at 10:00 UTC. This is an operational
readiness observation, not a report of completed forecasting results.

The Linux acceptance run passed 265 tests. Six synthetic VM API probes passed;
provider-native search was also checked separately. Some UK workbooks and ECFIN
annexes require reviewed transcription. Provider-internal browsing and private
reasoning are unavailable to the recorder; returned evidence and observable
actions are recorded. See [release verification](docs/release-20261031.md) and
the [research runbook](deploy/RESEARCH_RUNBOOK.md).

## Installation and tests

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r build-requirements.lock -r requirements.lock -r deploy/requirements-research.lock
python -m pip install --no-deps --no-build-isolation .
python -m unittest discover -s tests -q
```

On Windows use `.venv\Scripts\python.exe` for each Python command. Build a new Linux environment on the VM; transfer source or wheels rather than a Windows venv. Dataset construction has its own dependency (openpyxl 3.1.5) and separate scripts.

## Baseline preparation and submission

Preparation verifies the dataset manifest and writes values outside the dataset:

```sh
python -m pmaf.baselines --dataset DATASET --out prepared-baselines.json
```

After formal acceptance and freezing, invoke this command periodically during the response windows. It uses actual UTC timestamps, preserves missing windows, and detects interrupted records. It makes no forecast API calls.

```sh
python -m pmaf.baseline_submission --dataset DATASET --out RUN_DIRECTORY --manifest-sha256 PINNED_SHA256
```

The command rejects HOLD questions, unpinned inputs, absent times and datasets without formal acceptance. Received records await actual-publication validation before scoring. The November version 1.2 content is formally frozen and registered; the runtime uses its pinned manifest and activation record. See [baseline contracts](docs/baselines.md).

## Analysis contract

`pmaf.analyze` exports `analysis/scores.csv`, `summary.json`, and `comparison.json`. The comparison report uses all assigned forecasters within each forecast format and repetition. It retains assignments without valid scores in the denominators. Mean loss uses the common scored question set; an empty set produces `null`. The cutoff is the earlier of the report's as-of time and the experiment end time. Brier score and scaled squared error are reported separately. Individual squared errors remain available for diagnosis. Repetitions are never pooled automatically.

## Source map

- `src/pmaf/build.py`, `validate.py`, `reproduce.py`: legacy dataset construction.
- `accounts.py`, `store.py`, `scheduler.py`: legacy experiment loading and mock execution.
- `providers/`, `credentials.py`, `secrets.py`: transport and credential interfaces.
- `baselines.py`, `baseline_submission.py`: deterministic forecasts and guarded receipts.
- `resolve.py`, `score.py`, `aggregate.py`, `analyze.py`: outcomes, losses and comparison exports.
- `operations.py`, `scripts/trial_monitor.py`, `deploy/`: operational components.
- `tests/`: offline regression and integration tests.
- `research_audit.py`, `flight_recorder.py`: research provenance and observable activity; see [research recording](docs/research-recording.md).
- `research_loop.py`, `research_tools.py`, `session_workspace.py`: per-question calculations, working files and collection of forecast notes; see [narrated forecast assignments](docs/narrated-research.md).

See [deployment instructions](deploy/README.md) and [release preparation](src/pmaf/release.py). The [stage-6 README](docs/README-stage6-archive.md) is retained as a historical record; its version numbers, counts and pending-work statements describe that stage. Production activation requires current model configuration, verified publication routes, a formally frozen dataset, live execution integration and acceptance evidence.
