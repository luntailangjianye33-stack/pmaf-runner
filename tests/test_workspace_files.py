import base64
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from pmaf.workspace_files import restore_workspace, snapshot_workspace, validated_files


class WorkspaceFilesTests(unittest.TestCase):
    def test_restored_program_runs_in_an_independent_directory(self):
        code = b"from pathlib import Path\nprint(Path('notes/calculation.md').read_text())"
        files = {name:base64.b64encode(data).decode() for name,data in
                 [('forecast.py',code),('notes/calculation.md',b'Estimate 3.5')]}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            restore_workspace(root, files)
            result = subprocess.run([sys.executable,'-I','forecast.py'],cwd=root,
                                    capture_output=True,text=True,check=True)
            self.assertEqual(result.stdout.strip(),'Estimate 3.5')
            self.assertEqual((root/'forecast.py').read_bytes(),code)

    @unittest.skipUnless(hasattr(os,'fwalk'), 'Linux worker filesystem interface required')
    def test_snapshot_ignores_links_to_files_and_directories_outside_workspace(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)/'work'
            root.mkdir()
            (root/'sample').write_bytes(b'bytes')
            (root/'file-link').symlink_to(Path(temporary)/'outside')
            (Path(temporary)/'outside').write_text('private')
            (root/'dir-link').symlink_to(Path(temporary),target_is_directory=True)
            self.assertEqual(validated_files(snapshot_workspace(root)),{'sample':b'bytes'})

    def test_collection_failure_keeps_checkpoint_and_reports_reason(self):
        from pmaf.session_workspace import SessionWorkspace
        from pmaf.configuration import read_json
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            space=SessionWorkspace(root)
            space.commit('step',{'notes/estimate.md':'YQ=='})
            (root/'notes').write_text('obstructed')
            self.assertFalse(space.collect())
            self.assertEqual(read_json(root/'notes-status.json')['status'],'failed')
            (root/'notes').unlink()
            self.assertTrue(space.collect())
            self.assertEqual((root/'notes/estimate.md').read_bytes(),b'a')

