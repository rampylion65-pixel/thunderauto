import unittest
from datetime import datetime, timezone
from engine import meta_result, reel_status, allocate_slots, validate_upload_url, PublishError
from smart import metadata, TitleHistory, norm
class Resp:
 def __init__(self,data,ok=True,status=200): self.data=data; self.ok=ok; self.status_code=status
 def json(self): return self.data
class EngineTests(unittest.TestCase):
 def test_meta_redaction(self):
  with self.assertRaises(PublishError) as cm:
   meta_result(Resp({'error':{'code':190,'error_subcode':463,'message':'SECRET_ACCESS_TOKEN'}},False,400))
  self.assertTrue(cm.exception.auth); self.assertNotIn('SECRET',str(cm.exception)); self.assertIn('190',str(cm.exception))
 def test_status(self):
  self.assertEqual(reel_status({'video_status':'ready','publishing_phase':{'status':'complete'}}),'published')
  self.assertEqual(reel_status({'video_status':'processing'}),'processing')
  self.assertEqual(reel_status({'processing_phase':{'status':'error'}}),'failed')
 def test_upload_url(self):
  self.assertEqual(validate_upload_url('https://rupload.facebook.com/video-upload/v24.0/1'),'https://rupload.facebook.com/video-upload/v24.0/1')
  for url in ['http://rupload.facebook.com/a','https://evil.example/a','https://rupload.facebook.com@evil.example/a']:
   with self.assertRaises(PublishError): validate_upload_url(url)
 def test_slots(self):
  start=datetime(2030,1,1,6,0,tzinfo=timezone.utc)
  self.assertEqual(allocate_slots(2,start,['2030-01-01T06:00'],60),['2030-01-01T07:00','2030-01-01T08:00'])
 def test_title_history(self):
  h=TitleHistory(['The quiet power of patience Lord Buddha'])
  self.assertTrue(h.contains('Lord Buddha: the Quiet Power of Patience!'))
  items=metadata('Lord Buddha',['x']*100,used=h.keys)
  for item in items:
   self.assertFalse(h.contains(item['title'])); h.add(item['title'])
  items2=metadata('Lord Buddha',['x']*100,used=h.keys)
  self.assertEqual(len({norm(x['title']) for x in items+items2}),200)
  self.assertEqual(len(metadata('Lord Hanuman',['x']*20,'Hindi')),20)
if __name__=='__main__': unittest.main()
