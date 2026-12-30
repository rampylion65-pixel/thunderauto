import unittest
from engagement import (CATEGORIES, category_url, detect_category, select_category,
                        comment_candidates, comment_key, reserve_comment, parse_video_url, eligible_job)
from smart import metadata, TitleHistory

class FakeMemory:
    def __init__(self): self.keys=set()
    def execute(self,sql,args):
        self.key=args[0];self.fresh=self.key not in self.keys; self.keys.add(self.key); return self
    def fetchone(self): return {'key':self.key} if self.fresh else None

class EngagementTests(unittest.TestCase):
    def test_real_category_slugs_and_market(self):
        for key in CATEGORIES:
            self.assertEqual(category_url(key),'https://whyfasty.com/'+key)
        self.assertEqual(category_url('gadgets','IN'),'https://whyfasty.com/gadgets?market=IN')
        with self.assertRaises(ValueError): category_url('https://other.example')
    def test_detection(self):
        for phrase,expected in [('Lord Hanuman','hanuman'),('Deep ocean rare creatures','ocean'),('History Uncovered','history'),('Luxury Unlocked','luxury'),('Amazing Smartwatch 2027','gadgets'),('New Baby Parenting Tips','baby'),('Ancient Egypt facts','history'),('Haunted Houses','horror'),('Lord Buddha','divine'),('Bird Feeder Facts','wildlife')]:
            self.assertEqual(detect_category(phrase),expected,phrase)
        self.assertEqual(detect_category('untitled 000'), '')
        self.assertEqual(detect_category('gadgets horror'),'')
        self.assertEqual(detect_category('Hanuman devotional decor'),'hanuman')
    def test_explicit_and_saved_category(self):
        self.assertEqual(select_category({'category':'ocean'}, {'comment_category':'gadgets','title':'New gadgets'},'tech'),'ocean')
        self.assertEqual(select_category({}, {'comment_category':'gadgets','title':'Unknown'},'ocean'),'gadgets')
        self.assertEqual(select_category({}, {'title':'New smartwatch'},'Ocean'),'gadgets')
        self.assertEqual(select_category({'last_category':'ocean'}, {'title':'Unknown'},'Unknown'),'ocean')
    def test_unique_comment_keys_and_disclosure(self):
        pool=list(comment_candidates('gadgets','US'))
        self.assertEqual(len(pool),len(set(map(comment_key,pool))))
        self.assertGreater(len(pool),1000)
        for t in pool:
            self.assertIn('https://whyfasty.com/gadgets?market=US',t)
            self.assertIn('may earn from qualifying purchases',t)
            self.assertLess(len(t),1000)
        mem=FakeMemory(); comments=[reserve_comment(mem,'ocean','IN') for _ in range(40)]
        self.assertEqual(len(set(map(comment_key,comments))),40)
        self.assertEqual(comment_key(comments[0]),comment_key(comments[0].replace('market=IN','market=US')))
    def test_parse_direct_urls(self):
        for url in ['https://www.youtube.com/watch?v=ABCdef12_-3','https://youtu.be/ABCdef12_-3?si=abc','https://www.youtube.com/shorts/ABCdef12_-3','https://m.youtube.com/live/ABCdef12_-3']:
            self.assertEqual(parse_video_url(url,'YouTube'),'ABCdef12_-3')
        for url in ['https://www.facebook.com/reel/123456789','https://facebook.com/watch/?v=123456789','https://facebook.com/mypage/videos/123456789/']:
            self.assertEqual(parse_video_url(url,'Facebook'),'123456789')
        for url in ['https://evil.test/youtube.com/watch?v=ABCdef12_-3','https://youtube.com.evil.test/watch?v=ABCdef12_-3','http://youtube.com/watch?v=ABCdef12_-3','https://evil@youtube.com/watch?v=ABCdef12_-3','https://youtube.com:8888/watch?v=ABCdef12_-3','https://www.youtube.com/watch?v=short','https://www.facebook.com/share/r/abcdef']:
            with self.assertRaises(ValueError,msg=url): parse_video_url(url,'Facebook' if 'facebook.com' in url else 'YouTube')
    def test_only_public_eligible(self):
        row={'platform':'YouTube','status':'Uploaded public','youtube_id':'video','kids':False}
        self.assertTrue(eligible_job(row))
        for status in ('Pending','Uploading','Uploaded private','Needs review'):
            self.assertFalse(eligible_job({**row,'status':status}))
        self.assertFalse(eligible_job({**row,'kids':True}))
        self.assertFalse(eligible_job({**row,'youtube_id':None}))
        self.assertTrue(eligible_job({'platform':'Facebook','status':'Published','facebook_id':'reel'}))
        self.assertFalse(eligible_job({'platform':'Facebook','status':'Submitted to Facebook','facebook_id':'reel'}))
    def test_title_regeneration_is_unique_and_topic_specific(self):
        first=metadata('Gadgets & technology',['x']*10)
        second=metadata('Gadgets & technology',['x']*10,used=[r['title'] for r in first])
        history=TitleHistory()
        for r in first+second:
            self.assertFalse(history.contains(r['title']),r['title'])
            history.add(r['title'])
            self.assertIn('Gadgets & technology',r['title'])
            self.assertLessEqual(len(r['title']),99)
        self.assertTrue(any(any(w in r['title'] for w in ('Tech','Accessories','Gadgets','Electronics')) for r in first))

if __name__=='__main__': unittest.main()
