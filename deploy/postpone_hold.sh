#!/usr/bin/env bash
# Run on the existing Ubuntu VM as root. No model calls and no automatic start.
set -euo pipefail
[[ "$(id -u)" == 0 ]] || { echo "Run with sudo"; exit 1; }
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
evidence="/var/lib/pmaf/postponement/${stamp}"
install -d -m 0750 "$evidence"
systemctl list-unit-files 'pmaf*' > "$evidence/units-before.txt"
systemctl list-timers --all > "$evidence/timers-before.txt"
units=(pmaf.service pmaf-step7.service pmaf-operations.timer pmaf-operations.service)
for unit in "${units[@]}"; do
  if [[ "$(systemctl show "$unit" --property=LoadState --value)" != "not-found" ]]; then
    systemctl disable --now "$unit"
    if systemctl is-active --quiet "$unit"; then
      echo "Still active: $unit" >&2
      exit 1
    fi
  fi
done
systemctl list-unit-files 'pmaf*' > "$evidence/units-after.txt"
systemctl list-units --all 'pmaf*' > "$evidence/state-after.txt"
systemctl list-timers --all > "$evidence/timers-after.txt"
printf '%s\n' 'Experiment postponed. Production start remains disabled.' > "$evidence/HOLD.txt"
printf 'Evidence: %s\n' "$evidence"
# Do not stop the VM here: first retrieve evidence and check external schedules.
