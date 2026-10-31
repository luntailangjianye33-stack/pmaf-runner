# Prospective research runtime

The source snapshot and dataset are immutable after acceptance. The runtime uses
`/etc/pmaf/research-runtime.json` and `/etc/pmaf/research-credentials.json`.
Credential values are held separately in `/etc/pmaf/research-keys.env` (root:pmaf,
0640), never in a release archive. The forecasting account has no general Docker
or sudo access. `pmaf-calc.socket` accepts only bounded calculations in the pinned
unprivileged, network-isolated container.

Services:
- `pmaf-research.service`: continuously schedules questions; overlapping response
  windows run concurrently. No calls occur before the frozen opening time.
- `pmaf-research-operations.timer`: collects official outcomes, scores, backs up
  completed batches and sends health metrics. Email alerts cover unhealthy or
  absent monitoring; routine healthy states do not send mail.

State: `/var/lib/pmaf/research-20261101`. Read `process-heartbeat.json`,
`heartbeat.json`, `operations/health.json`, `analysis/summary.json` and `analysis/rows.csv`.
An interrupted claim is held; restarting does not resend it. Reconcile provider
records before considering any explicitly documented amendment.

Official outcome review:
1. Inspect `outcomes/TARGET/acquisitions/*/receipt.json` and preserved documents.
2. Identify exact target, reference period, unit, vintage and cell/table location.
3. Prepare a JSON review with status `resolved`, dataset_manifest_sha256, target_id,
   reference_period, unit, vintage, numeric value, initial_publication_utc,
   reviewer, locator and sources. Each source carries official URL, relative path,
   acquired_at_utc and sha256 from the acquisition receipt.
4. Run `python -m pmaf.live_outcomes --dataset DATASET --state STATE --review REVIEW`.
   It validates preserved evidence and assigns the actual acceptance time.
   An existing outcome cannot be silently overwritten. Reviewers should not view
   predictions or model identities while establishing the official outcome.

UK workbooks and ECFIN annexes currently require reviewed transcription. A changed
Eurostat format enters the same queue. Unresolved cases remain missing and count
in completion denominators. After the scoring deadline, accepted late evidence
is supplementary; deadline snapshots remain unchanged.

Backups use create-only GCS objects with checksum verification. Temporary local
zip files are removed only after verified upload. A restore requires downloading
and validating the backup manifest; incomplete claims remain held. Model aliases,
provider-internal search and omitted reasoning are not fully reproducible.
