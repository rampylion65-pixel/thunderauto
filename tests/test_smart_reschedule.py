import unittest
from datetime import datetime, timezone, timedelta
from smart import IST
from smart_reschedule import plan_overdue, fingerprint, stamp

def job(id, platform='YouTube', scheduled='2026-12-15T00:00', **extra):
    row = dict(id=id, title=id, platform=platform, scheduled=scheduled, file=f'videos/{id}.mp4',
               status='Pending', file_cleaned=False, auto_enabled=True, kids=False,
               youtube_id=None, facebook_id=None, publish_stage=None, started_at=None, attempts=0)
    row.update(extra)
    return row

def utc(local):
    return stamp(datetime.fromisoformat(local).replace(tzinfo=IST))

class SmartRescheduleTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,17,16,0,tzinfo=IST)

    def test_from_today_and_two_per_platform(self):
        jobs=[job(f'{p}-{i}',p) for p in ('YouTube','Facebook') for i in range(5)]
        result=plan_overdue(jobs,self.now)
        for platform in ('YouTube','Facebook'):
            when=[m['new'] for m in result['moves'] if m['platform']==platform]
            self.assertEqual(when,['2026-12-17 17:30','2026-12-18 06:30','2026-12-18 17:30','2026-12-19 06:30','2026-12-19 17:30'])
        self.assertEqual(result['holds'],[])

    def test_existing_future_preserved(self):
        jobs=[job('future-1',scheduled=utc('2026-12-17T17:45')),
              job('future-2',scheduled=utc('2026-12-18T06:35')),
              job('future-3',scheduled=utc('2026-12-19T08:00')),
              job('future-4',scheduled=utc('2026-12-19T12:00')),
              job('late-1'),job('late-2')]
        result=plan_overdue(jobs,self.now)
        self.assertEqual(result['future_preserved'],4)
        self.assertEqual([(m['id'],m['new']) for m in result['moves']],
                         [('late-1','2026-12-18 17:30'),('late-2','2026-12-20 06:30')])
        self.assertEqual(jobs[0]['scheduled'],utc('2026-12-17T17:45'))

    def test_after_evening_starts_tomorrow(self):
        result=plan_overdue([job('a')],datetime(2026,12,17,18,0,tzinfo=IST))
        self.assertEqual(result['moves'][0]['new'],'2026-12-18 06:30')

    def test_actual_started_today_counts(self):
        jobs=[job('published-1',status='Uploaded public',youtube_id='remote',started_at=self.now-timedelta(hours=2)),
              job('published-2',status='Published',youtube_id='remote2',started_at=self.now-timedelta(hours=6)),
              job('a')]
        self.assertEqual(plan_overdue(jobs,self.now)['moves'][0]['new'],'2026-12-18 06:30')

    def test_duplicate_same_platform_but_cross_platform_allowed(self):
        jobs=[job('a',file='videos/same.mp4'),job('b',file='videos/same.mp4'),
              job('c','Facebook',file='videos/same.mp4')]
        result=plan_overdue(jobs,self.now)
        self.assertEqual({x['id'] for x in result['moves']},{'a','c'})
        self.assertEqual([x['id'] for x in result['holds']],['b'])
        jobs.append(job('published',file='videos/same.mp4',status='Uploaded public',youtube_id='abc'))
        result=plan_overdue(jobs,self.now)
        self.assertEqual([x['id'] for x in result['moves']],['c'])
        self.assertEqual({x['id'] for x in result['holds']},{'a','b'})

    def test_failures_and_safety(self):
        jobs=[job('safe',status='Needs review',publish_stage='preflight'),
              job('verified','Facebook',status='Needs review',facebook_id='fb-1',publish_stage='verified_failed'),
              job('legacy',status='Needs review'),
              job('ambiguous',status='Needs review',publish_stage='submitting'),
              job('known',status='Needs review',youtube_id='ytid'),
              job('missing',file_cleaned=True),
              job('audience',kids=None),
              job('manual',auto_enabled=False),
              job('uploaded',status='Uploaded private',youtube_id='video'),
              job('submitted','Facebook',status='Submitted to Facebook',facebook_id='video'),
              job('uploading',status='Uploading'),
              job('future-failed',scheduled=utc('2026-12-20T06:30'),status='Failed',publish_stage='preflight')]
        result=plan_overdue(jobs,self.now)
        self.assertEqual({x['id'] for x in result['moves']},{'safe','verified'})
        self.assertEqual({x['id'] for x in result['holds']},{'missing','audience'})
        self.assertEqual({x['id'] for x in result['skipped']},{'legacy','ambiguous','known','manual'})
        checked=plan_overdue(jobs,self.now,True)
        self.assertEqual({x['id'] for x in checked['moves']},{'safe','verified','legacy'})
        self.assertNotEqual(fingerprint(result),fingerprint(checked))

    def test_repeat_preview_deterministic_and_changes_detected(self):
        jobs=[job('a'),job('b')]
        a=plan_overdue(jobs,self.now)
        self.assertEqual(fingerprint(a),fingerprint(plan_overdue(jobs,self.now+timedelta(minutes=1))))
        jobs[0]['status']='Uploading'
        self.assertNotEqual(fingerprint(a),fingerprint(plan_overdue(jobs,self.now)))

if __name__=='__main__':
    unittest.main()
