# 72-hour offline VM trial

This trial runs the existing synthetic acceptance matrix repeatedly on the GCP VM under systemd. It also verifies the archived English 32-question dataset and saves read-only prompt/material previews. It exercises mock scheduling, answer storage, outcome extraction, scoring, CSV export and recovery assertions. Live model authentication, real publication retrieval, failure email delivery and production acceptance require separate tests.

## Inputs

- Dataset: `/var/lib/pmaf/datasets/pmaf_multidomain_32_20261023/dataset`.
- Dataset manifest SHA-256: `e1c54b359c86691085129c08a57bd302e01f6dfd0f5f61fd99cd8d6d52794aa8`.
- Preview: all 32 original questions, unchanged, each with its archived material and response field. These previews are not submitted and receive no synthetic outcomes.
- Executed fixtures: the existing test trade-balance target, with binary and conditional-mean questions. The synthetic release contains 14.2 billion EUR. The fixture threshold is 14.1908. This is test data, not an observed release.
- Failure cases: missed submission, invalid response, publication postponement/all-day time, source acquisition failure, budget exhaustion, restart deduplication, uncertain response and provider-format contracts.
- Runner: isolated source snapshot at `/opt/pmaf/trial-20261023`, using the installed Linux Python environment at `/opt/pmaf/0.8.0/venv`.

## Execution and evidence

Service: `pmaf-trial-72h.service`. Default duration: 72 elapsed hours. Pause between acceptance cycles: 900 seconds. Each cycle has a 900-second process timeout. The runner checks code consistency each cycle and dataset integrity before and after the trial. The service limits total runtime to 74 hours and isolates network access. API keys are not loaded.

The service is prepared but not automatically started or enabled at boot. Start after reviewing the smoke result:

```sh
sudo systemctl start pmaf-trial-72h.service
sudo systemctl show pmaf-trial-72h.service -p ActiveState -p SubState -p Result -p ExecMainStatus
sudo cat /var/lib/pmaf/trial-20261023/runs/latest.json
sudo journalctl -u pmaf-trial-72h.service --no-pager -n 40
```

Stop:

```sh
sudo systemctl stop pmaf-trial-72h.service
```

Output: a unique directory under `/var/lib/pmaf/trial-20261023/runs/`, located using `runs/latest.json`. Input previews are in `input-previews.json`. Trial status is in `trial.json`; cycle counts and elapsed seconds are in `endurance/soak.json`. Each cycle preserves its acceptance result, test log, mock answers, extracted outcome and score export. Explicit --out still refuses an existing directory. The service uses --runs-root to allocate a new directory automatically on restart and begins a fresh 72-hour period.

Success requires service exit status 0, trial status PASS and `offline_72h_completed=true`. The separate `production_ready=false` field remains false. A power interruption or forced kill can leave a RUNNING record; check systemd state and journal as well as JSON. Never interpret an old RUNNING record as a live process or successful completion.

## Preparation checks

Local gate tests cover changed materials, replaced manifests, short trial duration and failed acceptance cycles. A short VM service test uses `/var/lib/pmaf/trial-20261023/smoke/`; its status is separate from the 72-hour record. The short service uses the same code, permissions and network isolation as the prepared service, with a shortened duration and separate output path.

Cloud VM operating charges continue while the VM is running. Model API calls in this offline trial are zero. Real API and notification tests remain in the production readiness work.

Systemd settings reference: https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html and https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html (Context7 systemd documentation consulted during preparation).

## Restart correction (2026-10-26)
The service now uses --runs-root. Each invocation creates a unique run directory and updates runs/latest.json with its path. Interrupted evidence is retained. Every new run must independently complete 72 hours; durations are never added across restarts. The legacy run-72h directory remains untouched. OS security updates remain enabled. Restart=no still makes unexpected failures visible rather than repeatedly retrying failures.


