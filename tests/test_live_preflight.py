import unittest
from pmaf.live_preflight import eurostat_decision


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.target=dict(calendar_record_id='1',calendar_date='2026-11-09',dataset='series',
            reference_period='2026-08',series_key={'geo':'EA21'},
            time={'release_utc':'2026-11-09T10:00:00Z'},
            planned_time_evidence={'timezone':'Europe/Luxembourg','local_time':'11:00:00'})
        self.events=[dict(recordid='1',start='2026-11-09T11:00Z',allDay=True,
            preliminary=False,datasetCodes='series',period='August 2026')]
        self.data=dict(version='2.0',**{'class':'dataset'},id=['geo','time'],size=[1,2],
            dimension={'geo':{'category':{'index':{'EA21':0}}},
                       'time':{'category':{'index':{'2026-07':0,'2026-08':1}}}},value={'0':5})
    def check(self):
        return eurostat_decision(self.target,self.events,self.data,'2026-11-02T09:57:00Z')
    def test_all_day_calendar_needs_explicit_time_policy(self):
        self.assertIsNone(self.check())
        self.target['planned_time_evidence']={}
        self.assertEqual(self.check(),'release_time_policy_missing')
    def test_early_value_and_changed_date_hold(self):
        self.data['value']['1']=0
        self.assertEqual(self.check(),'target_or_later_value_already_available')
        self.events[0]['start']='2026-11-10T11:00Z'
        self.assertEqual(self.check(),'release_date_changed')
    def test_changed_series_is_not_silently_accepted(self):
        self.data['dimension']['geo']['category']['index']={'EU27_2020':0}
        self.assertEqual(self.check(),'statistics_target_mismatch')

    def test_calendar_monthly_and_quarterly_label(self):
        self.target['reference_period']='2026-09'
        self.events[0]['period']='Sept 2026 - Q3/2026'
        self.assertIsNone(self.check())
        self.events[0]['period']='Oct 2026 - Q3/2026'
        self.assertEqual(self.check(),'calendar_period_mismatch')
    def test_flash_mapping_requires_specific_release(self):
        self.target['dataset']='prc_hicp_minr';self.target['resolution']={'kind':'hicp_flash'}
        self.events[0].update(datasetCodes='prc_hicp_fp',title='Flash estimate inflation euro area')
        self.assertIsNone(self.check())
        self.events[0]['title']='Final inflation'
        self.assertEqual(self.check(),'calendar_series_mismatch')
    def test_uk_calendar_change_holds(self):
        from pmaf.live_preflight import uk_calendar_decision
        t={'publisher':'UK DESNZ','time':{'release_utc':'2026-11-26T09:30:00Z'}}
        self.assertIsNone(uk_calendar_decision(t,b'26 November 2026 9:30am (confirmed)','2026-11-01T00:00:00Z'))
        self.assertEqual(uk_calendar_decision(t,b'27 November 2026 9:30am (confirmed)','2026-11-01T00:00:00Z'),'release_time_missing_or_changed')
