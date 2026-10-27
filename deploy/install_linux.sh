#!/usr/bin/env bash
# First installation only. Does not create cloud resources, start a service,
# fetch secrets, or call model APIs. Run on Ubuntu 24.04 with Python 3.12.
set -euo pipefail
umask 022

if [[ ${EUID} -ne 0 || $# -ne 1 ]]; then
    echo 'Usage: sudo bash deploy/install_linux.sh /absolute/path/pmaf_qb_prototype-0.7.0-py3-none-any.whl' >&2
    exit 2
fi
source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
wheel_path="$(realpath -- "$1")"
release_dir=/opt/pmaf/0.7.0
[[ "$(basename -- "$wheel_path")" == pmaf_qb_prototype-0.7.0-py3-none-any.whl ]]
[[ -f "$wheel_path" ]]
[[ ! -e "$release_dir" ]] || { echo 'Release already exists; preserve it and inspect before retrying.' >&2; exit 2; }
[[ ! -e /etc/systemd/system/pmaf.service ]] || { echo 'Existing pmaf service must be reviewed before installation.' >&2; exit 2; }
command -v python3.12 >/dev/null
command -v systemctl >/dev/null
command -v systemd-analyze >/dev/null
python3.12 -c 'import sys; assert sys.version_info[:2] == (3,12)'

# Create a dedicated account only if it does not already exist.
if ! getent passwd pmaf >/dev/null; then
    useradd --system --user-group --home-dir /var/lib/pmaf --shell /usr/sbin/nologin pmaf
fi
getent group pmaf >/dev/null
install -d -m 0755 "$release_dir"
python3.12 -m venv "$release_dir/venv"
"$release_dir/venv/bin/python" -m pip --disable-pip-version-check install --only-binary=:all: --no-deps \
    -r "$source_dir/requirements.lock" -r "$source_dir/deploy/requirements-gcp.lock"
"$release_dir/venv/bin/python" -m pip --disable-pip-version-check install --no-deps "$wheel_path"
"$release_dir/venv/bin/python" -m pip check
install -d -m 0755 "$release_dir/qa"
cp -R -- "$source_dir/tests" "$source_dir/scripts" "$source_dir/deploy" "$source_dir/schemas" "$release_dir/qa/"
install -m 0644 "$source_dir/requirements.lock" "$release_dir/qa/requirements.lock"
install -m 0644 "$wheel_path" "$release_dir/$(basename -- "$wheel_path")"
install -d -m 0700 -o pmaf -g pmaf /var/lib/pmaf
install -d -m 0750 -o root -g pmaf /etc/pmaf
install -m 0640 -o root -g pmaf "$source_dir/deploy/secrets.example.json" /etc/pmaf/secrets.example.json
install -m 0644 "$source_dir/deploy/pmaf.service" /etc/systemd/system/pmaf.service
systemd-analyze verify /etc/systemd/system/pmaf.service
systemctl daemon-reload
echo 'Installed. Service remains disabled and stopped. Follow deploy/README.md for the smoke test.'
