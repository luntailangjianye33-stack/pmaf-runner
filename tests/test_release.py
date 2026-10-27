import tempfile
from pathlib import Path
import unittest

from pmaf.release import prepare, freeze, verify


class Release(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        self.repo=Path(__file__).resolve().parents[1]
        self.source=self.base/'source'
        import shutil
        shutil.copytree(self.repo/'tests/fixtures/reader_qb',self.source/'qb')
        shutil.copytree(self.repo/'tests/fixtures/reader_protocol',self.source/'protocol')
        (self.source/'submissions').mkdir()
        (self.source/'submissions/test-answer').write_text('must not migrate')
        self.target=self.base/'pmaf_autumn_2026'

    def test_clean_candidate_and_tamper_detection(self):
        prepare(self.source,self.target,self.repo/'config/models.template.json')
        self.assertFalse((self.target/'submissions').exists())
        record=freeze(self.repo,self.target)
        self.assertFalse(record['formal_freeze'])
        self.assertTrue(verify(self.repo,self.target)['content_matches'])
        (self.target/'protocol/extra.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'changed'):
            verify(self.repo,self.target)

    def test_cannot_overwrite_or_label_unverified_release_production(self):
        prepare(self.source,self.target,self.repo/'config/models.template.json')
        with self.assertRaises(ValueError):
            prepare(self.source,self.target,self.repo/'config/models.template.json')
        with self.assertRaisesRegex(ValueError,'Production freeze'):
            freeze(self.repo,self.target,production=True)
        self.assertFalse((self.target/'release_manifest.json').exists())
        freeze(self.repo,self.target)
        with self.assertRaises(ValueError): freeze(self.repo,self.target)
