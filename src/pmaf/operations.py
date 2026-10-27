"""Consistent experiment backups and health reporting. Never calls forecast APIs."""

import argparse
import base64
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import tempfile
import uuid
from urllib.parse import quote
import zipfile

from .accounts import json_bytes
from .configuration import read_json, utc_time
from .scheduler import RunnerLock, Scheduler


def now():
    return datetime.now(timezone.utc)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(json_bytes(value))
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def sha256(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def _snapshot(scheduler, destination):
    """Caller owns RunnerLock and has joined all workers (between ticks)."""
    root, destination = scheduler.root, Path(destination).resolve()
    if destination.is_relative_to(root):
        raise ValueError('Backups must be outside the experiment')
    scheduler.recover()
    destination.mkdir(parents=True, exist_ok=True)
    name = now().strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex + '.zip'
    with tempfile.TemporaryDirectory(dir=destination, prefix='.pending-') as temp:
        temp = Path(temp)
        database = temp / 'jobs.sqlite'
        with closing(sqlite3.connect(database)) as copy:
            scheduler.db.backup(copy)
            if copy.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('Backup SQLite integrity failure')
        files = {}
        archive = temp / name
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
            size = database.stat().st_size
            for p in sorted(root.rglob('*')):
                if p.is_symlink() or p.resolve() != p:
                    raise ValueError('Linked backup paths are not supported')
                if not p.is_file() or p.relative_to(root).parts[0] == 'runtime':
                    continue
                relative = p.relative_to(root).as_posix()
                size += p.stat().st_size
                if size > 500 * 1024**2 or relative == 'backup-manifest.json':
                    raise ValueError('Backup exceeds supported size or uses reserved name')
                files[relative] = sha256(p)
                z.write(p, relative)
            files['runtime/jobs.sqlite'] = sha256(database)
            z.write(database, 'runtime/jobs.sqlite')
            z.writestr('backup-manifest.json', json_bytes({
                'schema_version': '0.1.0', 'created_at_utc': now().isoformat(),
                'experiment_id': scheduler.experiment['experiment_id'], 'files': files,
            }))
        os.replace(archive, destination / name)
    return destination / name


def backup(experiment, destination):
    with RunnerLock(experiment):
        s = Scheduler(experiment)
        try:
            return _snapshot(s, destination)
        finally:
            s.close()


def restore(archive, destination, expected_sha256):
    """Restore only into a new directory, verify bytes before reconciliation."""
    archive, destination = Path(archive), Path(destination).absolute()
    if sha256(archive) != expected_sha256:
        raise ValueError('Backup SHA-256 mismatch')
    if destination.exists():
        raise ValueError('Restore destination already exists')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.restore-') as temp:
        temp = Path(temp)
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
            if len(names) != len(set(names)) or sum(i.file_size for i in z.infolist()) > 512 * 1024**2:
                raise ValueError('Invalid or oversized backup')
            manifest = json.loads(z.read('backup-manifest.json'))
            if manifest['schema_version'] != '0.1.0' or set(names) != set(manifest['files']) | {'backup-manifest.json'}:
                raise ValueError('Backup manifest mismatch')
            if 'runtime/jobs.sqlite' not in manifest['files']:
                raise ValueError('Backup ledger missing')
            for name, checksum in manifest['files'].items():
                pure = PurePosixPath(name)
                if pure.is_absolute() or '..' in pure.parts or '\\' in name or ':' in name or pure.as_posix() != name:
                    raise ValueError('Unsafe backup path')
                target = temp / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(name) as source, target.open('xb') as output:
                    shutil.copyfileobj(source, output)
                if sha256(target) != checksum:
                    raise ValueError('Backup member checksum mismatch')
        with RunnerLock(temp):
            s = Scheduler(temp)
            try:
                result = s.recover()
                if s.db.execute('PRAGMA integrity_check').fetchall()[0][0] != 'ok':
                    raise ValueError('Restored SQLite integrity failure')
                if s.db.execute('PRAGMA foreign_key_check').fetchall():
                    raise ValueError('Restored SQLite foreign key failure')
                s.stop()  # Restoring records never starts model work.
            finally:
                s.close()
        temp.rename(destination)
    return result


def issues(scheduler, at):
    counts = {}
    for row in scheduler.db.execute('SELECT kind,state,due,expires FROM schedule_jobs'):
        reason = None
        if row['state'] in ('error', 'failed', 'uncertain', 'invalid'):
            reason = 'processing_failure'
        elif row['kind'] == 'presentation' and row['state'] != 'completed' and utc_time(row['expires']) < at:
            reason = 'missed_presentation'
        elif row['state'] == 'expired':
            reason = 'expired_event'
        if reason:
            counts[reason] = counts.get(reason, 0) + 1
    return counts


def settings(path):
    c = read_json(path)
    required = {'schema_version', 'project', 'bucket', 'prefix', 'state_dir', 'backup_dir',
                'backup_seconds', 'heartbeat_max_age_seconds', 'backup_max_age_seconds', 'monitor_id'}
    if set(c) != required or c['schema_version'] != '0.1.0':
        raise ValueError('Unsupported operations settings')
    for key in ('project', 'bucket', 'monitor_id'):
        if not isinstance(c[key], str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{2,100}', c[key]):
            raise ValueError('Invalid operations resource name')
    if not re.fullmatch(r'[a-zA-Z0-9/_-]{1,150}', c['prefix']) or '..' in c['prefix']:
        raise ValueError('Invalid backup prefix')
    for key in ('backup_seconds', 'heartbeat_max_age_seconds', 'backup_max_age_seconds'):
        if type(c[key]) is not int or c[key] < 60:
            raise ValueError('Invalid operations interval')
    if c['backup_max_age_seconds'] <= c['backup_seconds']:
        raise ValueError('Backup maximum age must exceed backup interval')
    for key in ('state_dir', 'backup_dir'):
        if not Path(c[key]).is_absolute():
            raise ValueError('Operations directories must be absolute')
    return c


class Checkpoint:
    """Local work only, called after each scheduler tick with all workers joined."""
    def __init__(self, config):
        self.config = config
        self.last_backup = None
        self.last_attempt = None
        self.backup_failed = False

    def update(self, scheduler):
        c, at = self.config, now()
        if Path(c['state_dir']).resolve().is_relative_to(scheduler.root):
            raise ValueError('Operations state must be outside experiment')
        problems = issues(scheduler, at)
        due = self.last_backup is None or (at - self.last_backup).total_seconds() >= c['backup_seconds']
        retry_ready = self.last_attempt is None or (at - self.last_attempt).total_seconds() >= 60
        if due and retry_ready:
            self.last_attempt = at
            try:
                _snapshot(scheduler, c['backup_dir'])
                self.last_backup = at
                self.backup_failed = False
            except Exception:
                self.backup_failed = True
        if self.backup_failed:
            problems['backup_failed'] = 1
        atomic_json(Path(c['state_dir']) / 'heartbeat.json', {
            'at_utc': at.isoformat(), 'experiment': str(scheduler.root),
            'monitor_id': c['monitor_id'], 'issues': problems,
        })


def health(config, at=None):
    at = at or now()
    problems = {}
    for name, limit, reason in (
        ('heartbeat.json', config['heartbeat_max_age_seconds'], 'process_stopped'),
        ('last-upload.json', config['backup_max_age_seconds'], 'backup_stale'),
    ):
        try:
            record = read_json(Path(config['state_dir']) / name)
            age = (at - utc_time(record['snapshot_at_utc'] if name == 'last-upload.json' else record['at_utc'])).total_seconds()
            if not 0 <= age <= limit or record['monitor_id'] != config['monitor_id']:
                raise ValueError('Stale or foreign operations record')
            if name == 'heartbeat.json':
                problems.update(record['issues'])
        except (OSError, ValueError, KeyError, TypeError):
            problems[reason] = 1
    return problems


class Cloud:
    """Existing deployment auth dependencies, attached VM identity only."""
    def __init__(self):
        from .secrets import _sdk
        self.session, self.crc = _sdk()

    def close(self):
        self.session.close()

    def request(self, method, url, **kwargs):
        return self.session.request(method, url, timeout=30, max_allowed_time=60,
                                    allow_redirects=False, **kwargs)

    def upload(self, archive, bucket, object_name):
        data = Path(archive).read_bytes()
        checksum = base64.b64encode(self.crc(data).to_bytes(4, 'big')).decode()
        url = 'https://storage.googleapis.com/storage/v1/b/' + quote(bucket, safe='') + '/o/' + quote(object_name, safe='')
        # Create-only upload: ambiguous success is reconciled using object metadata.
        for attempt in range(3):
            try:
                with self.request('POST', 'https://storage.googleapis.com/upload/storage/v1/b/' + quote(bucket, safe='') + '/o',
                                  params={'uploadType': 'media', 'name': object_name, 'ifGenerationMatch': '0'},
                                  data=data, headers={'Content-Type': 'application/zip'}) as response:
                    if response.status_code not in (200, 201, 412) and response.status_code < 500:
                        raise ValueError('Storage upload rejected')
                with self.request('GET', url) as response:
                    if response.status_code != 200:
                        raise RuntimeError('Storage metadata unavailable')
                    record = response.json()
                if record['crc32c'] != checksum or int(record['size']) != len(data):
                    raise ValueError('Existing backup differs from local archive')
                return {'bucket': bucket, 'object': object_name, 'generation': record['generation'],
                        'sha256': hashlib.sha256(data).hexdigest(), 'crc32c': checksum}
            except ValueError:
                raise
            except Exception:
                if attempt == 2:
                    raise RuntimeError('Storage upload failed') from None

    def download(self, record, destination):
        path = Path(destination)
        if path.exists():
            raise ValueError('Download destination exists')
        url = 'https://storage.googleapis.com/storage/v1/b/' + quote(record['bucket'], safe='') + '/o/' + quote(record['object'], safe='')
        with self.request('GET', url, params={'alt':'media', 'generation':record['generation']}) as response:
            if response.status_code != 200:
                raise RuntimeError('Backup download failed')
            data = response.content
        if hashlib.sha256(data).hexdigest() != record['sha256']:
            raise ValueError('Downloaded backup checksum mismatch')
        path.write_bytes(data)

    def publish(self, config, problems):
        series = []
        for metric, value in [('heartbeat', 1), ('unhealthy', int(bool(problems)))]:
            series.append({'metric': {'type':'custom.googleapis.com/pmaf/' + metric,
                                      'labels':{'monitor_id':config['monitor_id']}},
                           'resource':{'type':'global','labels':{'project_id':config['project']}},
                           'metricKind':'GAUGE','valueType':'INT64',
                           'points':[{'interval':{'endTime':now().isoformat()},'value':{'int64Value':str(value)}}]})
        with self.request('POST', 'https://monitoring.googleapis.com/v3/projects/' + config['project'] + '/timeSeries',
                          json={'timeSeries':series}) as response:
            if response.status_code != 200:
                raise RuntimeError('Monitoring write failed')


def cycle(config, cloud):
    """Uploading/retrying cannot invoke Scheduler or any prediction provider."""
    state = Path(config['state_dir'])
    state.mkdir(parents=True, exist_ok=True)
    with RunnerLock(state):
        upload_failed = False
        latest = None
        for archive in sorted(Path(config['backup_dir']).glob('*.zip')):
            marker = state / 'uploaded' / (archive.name + '.json')
            try:
                if marker.exists():
                    record = read_json(marker)
                    if record['sha256'] != sha256(archive) or record['monitor_id'] != config['monitor_id']:
                        raise ValueError('Upload record mismatch')
                else:
                    record = cloud.upload(archive, config['bucket'], config['prefix'].rstrip('/') + '/' + archive.name)
                    with zipfile.ZipFile(archive) as z:
                        snapshot_at = json.loads(z.read('backup-manifest.json'))['created_at_utc']
                    record.update(at_utc=now().isoformat(), snapshot_at_utc=snapshot_at, monitor_id=config['monitor_id'])
                    atomic_json(marker, record)
                if latest is None or utc_time(record['snapshot_at_utc']) > utc_time(latest['snapshot_at_utc']):
                    latest = record
            except Exception:
                upload_failed = True
                break
        if latest is not None:
            atomic_json(state / 'last-upload.json', latest)
        problems = health(config)
        if upload_failed:
            problems['upload_failed'] = 1
        cloud.publish(config, problems)
        result = {'at_utc':now().isoformat(), 'issues':problems, 'forecast_calls':0}
        atomic_json(state / 'last-health.json', result)
        return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=('backup','restore','cycle','download'))
    p.add_argument('--experiment', type=Path)
    p.add_argument('--destination', type=Path)
    p.add_argument('--archive', type=Path)
    p.add_argument('--sha256')
    p.add_argument('--config', type=Path)
    p.add_argument('--record', type=Path)
    p.add_argument('--allow-cloud', action='store_true')
    a = p.parse_args(argv)
    if a.command in ('cycle','download') and not a.allow_cloud:
        p.error('Cloud access requires --allow-cloud')
    try:
        if a.command == 'backup':
            path = backup(a.experiment, a.destination)
            result = {'archive':str(path),'sha256':sha256(path)}
        elif a.command == 'restore':
            result = restore(a.archive, a.destination, a.sha256)
        else:
            cloud = Cloud()
            try:
                if a.command == 'cycle':
                    result = cycle(settings(a.config), cloud)
                else:
                    cloud.download(read_json(a.record), a.destination)
                    result = {'downloaded':str(a.destination)}
            finally:
                cloud.close()
        print(json.dumps({'status':'ok', **result}))
        return 0
    except Exception as e:
        print(json.dumps({'status':'failed','reason':type(e).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
