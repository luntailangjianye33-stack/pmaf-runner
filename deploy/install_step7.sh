#!/usr/bin/env bash
# Side-by-side installation. Preserve 0.7.0 and all stage-6 records.
set -euo pipefail
umask 022
[[ ${EUID} -eq 0 && $# -eq 1 ]]
source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
wheel_path="$(realpath -- "$1")"
release_dir=/opt/pmaf/0.8.0
[[ "$(basename -- "$wheel_path")" == pmaf_qb_prototype-0.8.0-py3-none-any.whl ]]
[[ ! -e "$release_dir" && ! -e /etc/systemd/system/pmaf-step7.service ]]
getent passwd pmaf >/dev/null
python3.12 -m venv "$release_dir/venv"
"$release_dir/venv/bin/python" -m pip --disable-pip-version-check install --only-binary=:all: --no-deps \
  -r "$source_dir/requirements.lock" -r "$source_dir/deploy/requirements-gcp.lock"
"$release_dir/venv/bin/python" -m pip --disable-pip-version-check install --no-deps "$wheel_path"
"$release_dir/venv/bin/python" -m pip check
install -d -m 0755 "$release_dir/qa"
cp -R -- "$source_dir/tests" "$source_dir/scripts" "$source_dir/deploy" "$source_dir/schemas" "$release_dir/qa/"
install -m 0644 "$source_dir/requirements.lock" "$release_dir/qa/requirements.lock"
install -m 0644 "$wheel_path" "$release_dir/$(basename -- "$wheel_path")"
install -d -m 0700 -o pmaf -g pmaf /var/lib/pmaf/operations-step7 /var/lib/pmaf/backups-step7
for unit in pmaf-step7.service pmaf-operations.service pmaf-operations.timer; do
  [[ ! -e "/etc/systemd/system/$unit" ]]
  install -m 0644 "$source_dir/deploy/$unit" "/etc/systemd/system/$unit"
done
systemd-analyze verify /etc/systemd/system/pmaf-step7.service /etc/systemd/system/pmaf-operations.service /etc/systemd/system/pmaf-operations.timer
systemctl daemon-reload
echo 'Installed 0.8.0. Services remain stopped. Supply operations.json and prepare a new stage-7 experiment.'
