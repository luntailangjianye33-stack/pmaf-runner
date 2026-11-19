import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from pmaf.live_collection import collect_target
from pmaf.configuration import read_json


class Collection(unittest.TestCase):
    def test_reviewed_table_never_uses_automatic_parser(self):
        with tempfile.TemporaryDirectory() as temp:
            target=dict(target_id='t',publisher='Eurostat',
                time={'release_utc':'2026-11-09T10:00:00Z'},
                resolution={'entrypoint':'https://ec.europa.eu/eurostat/news/euro-indicators',
                            'kind':'reviewed_official_release_table'})
            body=b'<a href="/eurostat/web/products-euro-indicators/w/4-09112026-ap">release</a>'
            def fetch(url,**kw): return body,'text/html',[url]
            with patch('pmaf.live_collection.inspect_release') as parser:
                self.assertEqual(collect_target(temp,temp,target,'a'*64,fetch=fetch,
                    clock=lambda:'2026-11-09T10:01:00Z'),'review_required')
                parser.assert_not_called()
            self.assertFalse((Path(temp)/'outcomes/t/outcome.json').exists())

    def test_only_validated_exact_release_becomes_outcome_and_restart_does_not_fetch(self):
        with tempfile.TemporaryDirectory() as temp:
            t=dict(target_id='t',publisher='Eurostat',dataset='sts_sepr_m',series_key={'geo':'EA21'},
                reference_period='2026-08',unit='percent',vintage='first_release',
                time={'release_utc':'2026-11-09T10:00:00Z'},
                resolution={'entrypoint':'https://ec.europa.eu/eurostat/news/euro-indicators','kind':'sts_monthly'})
            index=b'<a href="/eurostat/en/web/products-euro-indicators/w/4-09112026-ap">release</a>'
            def fetch(url,**kw): return (index if url.endswith('euro-indicators') else b'fixture'),'text/html',[url]
            result=dict(value=1.2,publisher_declared_publication_utc='2026-11-09T10:00:00Z',table_index=1)
            with patch('pmaf.live_collection.inspect_release',return_value=result):
                self.assertEqual(collect_target(temp,temp,t,'a'*64,fetch=fetch,
                    clock=lambda:'2026-11-09T10:01:00Z'),'resolved')
            record=read_json(Path(temp)/'outcomes/t/outcome.json')
            self.assertEqual(record['value'],1.2)
            self.assertTrue((Path(temp)/'outcomes/t'/record['sources'][0]['path']).exists())
            self.assertEqual(collect_target(temp,temp,t,'a'*64,fetch=lambda *a,**k:self.fail('duplicate fetch')),'resolved')

    def test_download_failure_is_recorded_without_outcome(self):
        with tempfile.TemporaryDirectory() as temp:
            t=dict(target_id='t',resolution={'entrypoint':'https://example.org'})
            def failed(*a,**k): raise TimeoutError()
            self.assertEqual(collect_target(temp,temp,t,'a'*64,fetch=failed),'acquisition_failed')
            self.assertFalse((Path(temp)/'outcomes/t/outcome.json').exists())
