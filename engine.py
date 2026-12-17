"""Pure helpers: safe diagnostics, status classification and title allocation."""
import re, shutil
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

class PublishError(Exception):
 def __init__(self, message, auth=False):
  super().__init__(message)
  self.auth=auth

def meta_result(response):
 """Keep numeric API codes, never log response text, URLs, or access tokens."""
 try: data=response.json()
 except (ValueError, TypeError): data={}
 if not isinstance(data,dict): data={}
 if not response.ok or data.get('error'):
  error=data.get('error')
  error=error if isinstance(error,dict) else {}
  code=error.get('code'); sub=error.get('error_subcode')
  code=code if type(code) is int else None
  sub=sub if type(sub) is int else None
  hints={190:'Page token expired or invalid; reconnect Facebook',10:'App or Page permissions insufficient',200:'Page publishing permission missing',100:'Invalid Reel parameter or unsupported video',4:'Meta rate limit',613:'Meta rate limit',368:'Meta temporarily restricted the operation'}
  raise PublishError(f"Meta HTTP {response.status_code}"+(f" / code {code}" if code is not None else '')+(f" / subcode {sub}" if sub is not None else '')+': '+hints.get(code,'Check Meta configuration and video eligibility'),auth=code==190)
 return data

def reel_status(status):
 if not isinstance(status,dict): return 'processing'
 video=str(status.get('video_status','')).lower()
 phases=[str((status.get(p) or {}).get('status','')).lower() for p in ('uploading_phase','processing_phase','publishing_phase')]
 if video=='ready' and phases[-1]=='complete': return 'published'
 if video in ('error','failed') or any(p in ('error','failed') for p in phases): return 'failed'
 return 'processing'

def validate_upload_url(url):
 p=urlparse(url)
 if p.scheme!='https' or p.hostname!='rupload.facebook.com' or p.username or p.password or p.port not in (None,443):
  raise PublishError('Meta returned an unexpected upload destination')
 return url

def disk_guard(path,size):
 if size<1: raise PublishError('Video file is empty')
 if shutil.disk_usage(path).free<size+32*1024*1024:
  raise PublishError('Temporary storage too low; try hosted Facebook transfer or free disk space')

def allocate_slots(count, start, occupied, spacing=60):
 """UTC minute strings; preserve all existing scheduled times."""
 if spacing<1: raise ValueError('Spacing must be at least one minute')
 blocked=set(occupied); out=[]
 candidate=start.replace(second=0,microsecond=0)
 for i in range(count):
  while candidate.strftime('%Y-%m-%dT%H:%M') in blocked:
   candidate+=timedelta(minutes=spacing)
  slot=candidate.strftime('%Y-%m-%dT%H:%M')
  out.append(slot); blocked.add(slot); candidate+=timedelta(minutes=spacing)
 return out
