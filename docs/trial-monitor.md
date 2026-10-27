# Offline trial monitoring

The independent `scripts/trial_monitor.py` runs from `/opt/pmaf/trial-monitor`, outside the frozen trial source snapshot. It uses the installed PMAF `Cloud.publish` component and the VM service account; it never invokes a forecast provider.

`pmaf-trial-monitor.timer` invokes the oneshot service every 60 seconds and is enabled at boot. The watcher reads the latest run pointer, trial status, endurance progress and systemd state. Failed trials, inactive services before successful completion, unreadable evidence and progress older than 2,100 seconds produce an unhealthy metric. The progress threshold allows a 900-second sleep plus a 900-second cycle timeout and scheduling margin. A completed 72-hour PASS remains healthy when the trial service exits.

Cloud Monitoring policies for monitor ID `pmaf-trial-72h` notify the operator email on an unhealthy condition sustained for 60 seconds or missing heartbeat for 300 seconds. Detection and email delivery have additional platform latency. A heartbeat must first reach Monitoring to establish the monitored time series. Only OPENED notifications are requested. Normal cycles do not send mail.

The watcher writes `/var/lib/pmaf/trial-monitor/last-health.json` after successful metric publication. A publication failure causes the service to fail; continued missing metrics are covered by the cloud absence policy. The timer retries on subsequent cycles. VM shutdown also stops metrics. Disable the two policies before planned maintenance.

This monitors the offline trial only. Production experiment monitoring, backups and successful receipt in the operator's mailbox require their own verification. The existing step7 policies and operations timer remain unchanged.

Validation: local behavior tests cover healthy operation, failed service/trial, stale progress, successful completion and a run pointer outside the allowed root. Deployment on 2026-10-26 confirmed periodic successful metric writes and unchanged trial process ID 42564. Local and deployed watcher SHA-256: `580fe92c9418e8895b69199fce13c9b99f86141b7a4b528feaf5165f5120ac65`.

Cloud validation: a separate test policy opened incident 0.oe9iykv0k7tl at 2026-10-26 11:05:48 JST. Its email channel is configured; mailbox receipt remains unverified. The test policy was disabled and its metric reset to zero after validation. The two trial monitoring policies remain enabled.

