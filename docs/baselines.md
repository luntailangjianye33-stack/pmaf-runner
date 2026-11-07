# Baseline forecasts

Two offline methods are implemented in `pmaf.baselines`:

- `naive_last_observation_v1`: point forecast equals the observation with the latest reference period in the frozen material. Values already use the target unit; the source multiplier is not applied again. The current adapter accepts monthly histories, rejects missing/nonfinite latest values, duplicate periods, and observations at or after the target period.
- `constant_probability_0_5_v1`: binary probability equals 0.5, independent of the threshold.

References: Hyndman and Athanasopoulos, *Forecasting: Principles and Practice*, section 5.2, https://otexts.com/fpp3/toolbox.html ; Karger et al., *ForecastBench*, section 5, https://arxiv.org/html/2409.19839v1 .

## Preparation

Run with the installed runner environment:

```powershell
python -m pmaf.baselines --dataset PATH_TO_DATASET --out PATH_OUTSIDE_DATASET/prepared.json
```

The command verifies every manifest hash, matches question and material identity, and writes a new output file. Existing output is preserved. Records include question IDs, methods, values, material hashes, dataset manifest hash, implementation hash and the actual preparation timestamp. No model API is called.

Preparation records carry `prepared_only`, `dispatch_enabled: false`, and `not_submitted`. Preparation does not establish that the input snapshot predates a forecast cutoff. Before production, fix these rules in the experiment protocol and verify source availability at the information cutoff. Keep the endurance trial and its frozen code unchanged.

## Timed local submission

`python -m pmaf.baseline_submission --dataset DATASET --out RUN_DIRECTORY --manifest-sha256 PIN`
submits these same baseline values using the actual wall clock. Invoke it periodically;
before opening it waits, after closing it records a missing submission. It checks the
pinned manifest, formal freeze timestamp, all-question eligibility and time constraints
before writing receipts. It uses the configured repetition count. The command preserves
the question's `probability` or `prediction` response key and shares `store.assess` with
the legacy runner. Output is kept outside the dataset, under `baseline_submissions/`.

Completed receipts are reused on restart. A start without a receipt requires review.
Records are labelled `local_baseline` and await validation against actual publication
times. This command is separate from the legacy mock scheduler; production outcome
joining and deployment of periodic execution remain acceptance tasks. It refuses the
current HOLD dataset and performs no network forecast call.

`baseline_losses(question, record, outcome_value)` reuses `pmaf.score.losses` for Brier score, squared error and normalized squared error. It computes numerical losses only; publication vintage, eligibility and timing must be checked by the experiment's outcome/submission workflow. No outcomes or scores are fabricated during preparation.

The November dataset was used for local preparation on 2026-10-28: 16 binary and 16 point records. Its HOLD status and unresolved presentation times remain unchanged. The generated file is separate from the frozen dataset. This addition has not been deployed to the VM.
