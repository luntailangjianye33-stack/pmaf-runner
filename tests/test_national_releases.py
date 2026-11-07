from io import BytesIO
from zipfile import ZipFile
import tempfile
import unittest
from pathlib import Path

from pmaf.accounts import digest, json_bytes
from pmaf.configuration import read_json
from pmaf.live_collection import collect_target
from pmaf.live_dispatch import verify_eu_registration
from pmaf.live_outcomes import validate_outcome
from pmaf.live_preflight import check_target
from pmaf.national_releases import AGRESTE_CALENDAR, AGRESTE_LISTING, AGRESTE_SERIES, czso_release_url

STAMP = '2026-12-11T08:56:00+00:00'
MANIFEST = 'a' * 64


class NationalReleaseTests(unittest.TestCase):
    def test_agreste_early_or_unreadable_listing_holds(self):
        with tempfile.TemporaryDirectory() as temp:
            previous = 'https://www.agreste.agriculture.gouv.fr/agreste-web/disaron/IraAbo26141/detail/'
            target = {'target_id': 'fr', 'dataset': 'agreste_infos_rapides_porcins',
                      'reference_period': '2026-11', 'publisher': 'Agreste',
                      'resolution': {'kind': 'reviewed_manual_agreste_workbook',
                                     'example_release_url': previous},
                      'time': {'release_utc': '2026-12-18T09:00:00+00:00'}}
            workbook = b'<a href="/agreste-web/download/publication/publie/IraAbo26141/DonneesPorcins.xlsx">XLSX</a>'
            def archive(month):
                file = BytesIO()
                with ZipFile(file, 'w') as z:
                    z.writestr('FDS_GROSANIMAUX_2026.csv',
                        'ANNREF;GEOGRAPHIE;N027_MOD;N053_MOD;N405_MOD;VALEUR\n'
                        f'2026;FR;010.15.02;0.{month};2.11;1800000\n')
                return file.getvalue()
            responses = {
                AGRESTE_SERIES: archive(10),
                AGRESTE_CALENDAR: b'10h00 18/12/26 Animaux de boucherie &ndash; Porcins Abattages en novembre 2026',
                AGRESTE_LISTING: b'<a href="#">Porcins. En octobre 2026, hausse</a>',
                previous: workbook,
            }
            def fetch(url, **kwargs):
                return responses[url], 'text/html', [url]

            def check():
                return check_target(temp,temp,target,[{'question_id':'q'}],MANIFEST,fetch=fetch,clock=lambda:STAMP)

            self.assertIsNone(check())
            responses[AGRESTE_SERIES] = archive(11)
            self.assertEqual(check(),'target_or_later_value_already_available')
            responses[AGRESTE_SERIES] = archive(10)
            responses[AGRESTE_LISTING] = b'<a href="#">Porcins. En novembre 2026, hausse</a>'
            self.assertEqual(check(),'target_release_already_listed')
            self.assertEqual(read_json(Path(temp)/'preflight/q/decision.json')['status'],'HOLD')
            responses[AGRESTE_LISTING] = b'Error'
            self.assertEqual(check(),'agreste_listing_missing_topic')

    def test_czso_workbook_is_archived_before_manual_review(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            t = {'target_id':'cz', 'publisher':'Czech Statistical Office',
                 'dataset':'czso_011047-26_table2','reference_period':'2026-11',
                 'vintage':'first_release','unit':'index',
                 'resolution':{'kind':'reviewed_manual_czso_first_release_annex'}}
            release = czso_release_url(t['reference_period'])
            workbook = 'https://csu.gov.cz/docs/energy.xlsx'
            raw = b'workbook bytes'
            def fetch(url, **kwargs):
                if url == release:
                    return b'<a title="Table 2 Industrial Producer Price Index" href="/docs/energy.xlsx">Table 2</a>', 'text/html', [url]
                self.assertEqual(url,workbook)
                return raw, 'application/octet-stream', [url]
            self.assertEqual(collect_target(root,root,t,MANIFEST,fetch=fetch,clock=lambda:STAMP),'review_required')
            out = root/'outcomes/cz'
            self.assertFalse((out/'outcome.json').exists())
            source = read_json(out/'last-collection.json')['sources'][1]
            self.assertEqual((out/source['path']).read_bytes(),raw)
            (root/'targets.json').write_bytes(json_bytes([t]))
            outcome = {'status':'resolved','dataset_manifest_sha256':MANIFEST,'target_id':'cz',
                       'reference_period':'2026-11','unit':'index','vintage':'first_release','value':103.9,
                       'initial_publication_utc':'2026-12-11T08:55:00+00:00','resolved_at_utc':STAMP,
                       'reviewer':'reviewer','locator':'Table 2, C10','sources':[source]}
            (out/'outcome.json').write_bytes(json_bytes(outcome))
            self.assertEqual(validate_outcome(root,t,out,MANIFEST,STAMP)['value'],103.9)
            source['final_url']='https://example.com/not-official.xlsx'
            (out/'outcome.json').write_bytes(json_bytes(outcome))
            with self.assertRaisesRegex(ValueError,'approved official'):
                validate_outcome(root,t,out,MANIFEST,STAMP)

    def test_registration_must_bind_frozen_bytes_before_opening(self):
        manifest = {'content_frozen':True,'content_frozen_at_utc':'2026-11-07T00:00:00Z'}
        config = {'content_frozen':True}
        activation = {'dataset_manifest_sha256':MANIFEST,'frozen_at_utc':'2026-11-08T10:00:00Z'}
        with self.assertRaisesRegex(ValueError,'registration ID'):
            verify_eu_registration(manifest,config,activation,'2026-11-20T10:00:00Z')
        activation['osf_registration']={'id':'abcde','dataset_manifest_sha256':'b'*64,
                                        'submitted_at_utc':'2026-11-08T09:00:00Z'}
        with self.assertRaisesRegex(ValueError,'another dataset'):
            verify_eu_registration(manifest,config,activation,'2026-11-20T10:00:00Z')
        activation['osf_registration']['dataset_manifest_sha256']=MANIFEST
        verify_eu_registration(manifest,config,activation,'2026-11-20T10:00:00Z')
