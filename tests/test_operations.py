import copy
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from test_deploy_records import prepare
from pmaf import operations as op
from pmaf.configuration import read_json, utc_time
from pmaf.scheduler import Scheduler, RunnerLock


class Operations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = prepare(self.base / 'experiment')
        self.config = {'schema_version':'0.1.0','project':'test-project','bucket':'test-bucket',
                       'prefix':'backups','monitor_id':'smoke','state_dir':str(self.base/'state'),
                       'backup_dir':str(self.base/'backups'),'backup_seconds':3600,
                       'backup_max_age_seconds':7200,'heartbeat_max_age_seconds':600}
        s = Scheduler(self.root)
        try:
            s.plan()
            at = next(iter(s.accounts.values()))['time']['presentation_utc']
            s.tick(at)
        finally:
            s.close()

    def test_restore_preserves_responses_and_cannot_overwrite(self):
        path = op.backup(self.root, self.base/'backups')
        restored = self.base/'restored'
        result = op.restore(path, restored, op.sha256(path))
        self.assertEqual(result['receipts'], 12)
        for p in (self.root/'submissions').rglob('*'):
            if p.is_file():
                self.assertEqual(p.read_bytes(), (restored/p.relative_to(self.root)).read_bytes())
        s = Scheduler(restored)
        try:
            self.assertTrue(s.stopped())
            self.assertEqual(s.db.execute('select count(*) from attempts').fetchone()[0],12)
        finally:
            s.close()
        with self.assertRaisesRegex(ValueError,'exists'):
            op.restore(path, restored, op.sha256(path))

    def test_running_scheduler_blocks_manual_backup(self):
        with RunnerLock(self.root), self.assertRaises(RuntimeError):
            op.backup(self.root,self.base/'backups')

    def test_checksum_and_path_traversal_rejected_without_publishing_restore(self):
        path = op.backup(self.root,self.base/'backups')
        with self.assertRaisesRegex(ValueError,'SHA-256'):
            op.restore(path,self.base/'restored','0'*64)
        bad = self.base/'bad.zip'
        with zipfile.ZipFile(bad,'w') as z:
            z.writestr('../escape',b'x')
            z.writestr('runtime/jobs.sqlite',b'x')
            z.writestr('backup-manifest.json',json.dumps({'schema_version':'0.1.0','files':{'../escape':'x','runtime/jobs.sqlite':'x'}}))
        with self.assertRaisesRegex(ValueError,'Unsafe'):
            op.restore(bad,self.base/'restored',op.sha256(bad))
        self.assertFalse((self.base/'restored').exists())
        self.assertFalse((self.base/'escape').exists())

    def test_upload_failure_and_retry_never_resend_predictions(self):
        archive = op.backup(self.root,self.base/'backups')
        class FakeCloud:
            fail = True
            calls = 0
            def upload(me, path, bucket, name):
                me.calls += 1
                if me.fail:
                    raise TimeoutError()
                return {'generation':'1','sha256':op.sha256(path)}
            def publish(me, config, problems):
                me.problems = problems
        cloud = FakeCloud()
        before = {p:op.sha256(p) for p in (self.root/'submissions').rglob('*') if p.is_file()}
        with patch('pmaf.scheduler.run_mock', side_effect=AssertionError('must not send')):
            self.assertIn('upload_failed',op.cycle(self.config,cloud)['issues'])
            cloud.fail = False
            op.cycle(self.config,cloud)
            op.cycle(self.config,cloud)
        self.assertEqual(cloud.calls,2)
        self.assertEqual(before,{p:op.sha256(p) for p in before})

    def test_health_detects_stale_heartbeat_without_scheduler(self):
        at=op.now()
        state=Path(self.config['state_dir'])
        for name in ('heartbeat.json','last-upload.json'):
            op.atomic_json(state/name,{'at_utc':at.isoformat(),'snapshot_at_utc':at.isoformat(),'monitor_id':'smoke','issues':{}})
        self.assertEqual(op.health(self.config,at),{})
        self.assertIn('process_stopped',op.health(self.config,at+timedelta(seconds=601)))
        self.assertIn('backup_stale',op.health(self.config,at+timedelta(seconds=7201)))

    def test_failed_processing_and_missed_presentation_are_reported(self):
        s=Scheduler(self.root)
        try:
            at=utc_time(next(iter(s.accounts.values()))['time']['submission_deadline_utc'])+timedelta(seconds=1)
            with s.db:
                s.db.execute("update schedule_jobs set state='failed' where kind='outcome'")
                s.db.execute("update schedule_jobs set state='pending' where kind='presentation'")
            result=op.issues(s,at)
            self.assertEqual(result['processing_failure'],1)
            self.assertEqual(result['missed_presentation'],12)
        finally:
            s.close()

    def test_checkpoint_creates_backup_and_writes_heartbeat(self):
        with RunnerLock(self.root):
            s=Scheduler(self.root)
            try:
                checkpoint=op.Checkpoint(self.config)
                checkpoint.update(s)
                checkpoint.update(s)
            finally:
                s.close()
        self.assertEqual(len(list((self.base/'backups').glob('*.zip'))),1)
        self.assertEqual(read_json(self.base/'state/heartbeat.json')['monitor_id'],'smoke')


class CloudBoundary(unittest.TestCase):
    def test_ambiguous_upload_success_retries_create_only_and_checks_existing_bytes(self):
        class Response:
            status_code=412
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def json(self): return {'crc32c':'AAAAAQ==','size':'7','generation':'9'}
        cloud=object.__new__(op.Cloud)
        cloud.crc=lambda data: 1
        calls=[]
        def request(method,url,**kwargs):
            calls.append((method,url,kwargs))
            if len(calls)==1:
                raise TimeoutError('accepted but reply lost')
            r=Response()
            if method=='GET': r.status_code=200
            return r
        cloud.request=request
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'backup.zip'; p.write_bytes(b'archive')
            result=cloud.upload(p,'test-bucket','backup/object.zip')
        self.assertEqual(result['generation'],'9')
        self.assertEqual([x[0] for x in calls],['POST','POST','GET'])
        self.assertEqual(calls[0][2]['params']['ifGenerationMatch'],'0')
        self.assertEqual(calls[1][2]['params']['ifGenerationMatch'],'0')

    def test_monitor_uses_global_resource_and_health_only_no_answer_content(self):
        cloud=object.__new__(op.Cloud)
        captured=[]
        class Response:
            status_code=200
            def __enter__(self): return self
            def __exit__(self,*args): pass
        def request(method,url,**kw):
            captured.append(kw['json']); return Response()
        cloud.request=request
        cloud.publish({'project':'test-project','monitor_id':'smoke'},{'process_stopped':1})
        series=captured[0]['timeSeries']
        self.assertEqual([s['resource']['type'] for s in series],['global','global'])
        self.assertEqual(series[1]['points'][0]['value'],{'int64Value':'1'})


if __name__ == '__main__':
    unittest.main()
