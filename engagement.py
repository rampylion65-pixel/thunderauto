"""WhyFasty category classification, persistent unique comments, and safe URL parsing.

This module has no external dependencies and does not send requests.
"""
import itertools
import random
import re
from urllib.parse import urlparse, parse_qs
from smart import norm

CATEGORIES = {
    'gadgets': ('Gadgets & technology', 'useful tech and everyday gadgets', ('gadgets','gadget','technology','tech','electronics','smartwatch','smart phone','smartphone','headphones','earbuds','phone stand','laptop','charging','charger','power bank','usb','microscope','camera')),
    'home': ('Home', 'practical home essentials', ('home decor','home finds','home essentials','bedsheet','bedding','laundry','wall clock','storage box','home organization','home')),
    'kitchen': ('Kitchen', 'kitchen tools and cooking essentials', ('kitchen','cooking','cookware','air fryer','blender','utensils','food prep')),
    'beauty': ('Beauty', 'beauty and personal-care finds', ('beauty','makeup','skincare','haircare','personal care','cosmetics')),
    'fashion': ('Fashion', 'style and wardrobe essentials', ('fashion','handbag','sunglasses','sandals','sandal','backpack','wardrobe','clothing','fashion accessories')),
    'fitness': ('Fitness', 'fitness and movement essentials', ('fitness','gym','workout','exercise','yoga','dumbbell','dumbbells','skipping rope','training gear')),
    'car': ('Car', 'useful car accessories', ('car accessories','automotive','car','tyre inflator','tire inflator','vehicle','car care')),
    'pets': ('Pets', 'practical pet-care essentials', ('pets','pet care','pet','dog','cat','pet feeder','pet diner','cat toy')),
    'travel': ('Travel', 'travel-friendly everyday essentials', ('travel','vacation','trip','luggage','neck pillow','travel accessories')),
    'trending': ('Trending', 'interesting trending finds', ('trending products','trending','viral finds','viral products')),
    'divine': ('Divine & spiritual', 'spiritual decor and devotional finds', ('divine truth','divine','spiritual','buddha','buddhist','buddhism','ganesha','ganesh','krishna','shiva','meditation','incense','singing bowl','devotional')),
    'hanuman': ('Hanuman', 'Hanuman devotional books and decor', ('hanuman','hanuman ji','bajrangbali','bajrang bali','hanuman chalisa','panchmukhi')),
    'wildlife': ('Wildlife', 'nature and wildlife-inspired finds', ('wildlife','wild life','birds of india','bird feeder','bird feeders','bird watching','birdwatching','wild animals','nature facts','animal kingdom')),
    'baby': ('Baby & parenting', 'baby and parenting essentials', ('baby','babies','parenting','nursery','toddler','newborn','baby care')),
    'success': ('Success & business', 'workspace and personal-growth essentials', ('success','business','entrepreneur','productivity','personal growth','self development','motivation','desk organizer','daily planner','office','ceo')),
    'history': ('History', 'history-inspired books and collectibles', ('history uncovered','history','historical','ancient egypt','obelisk','ashok stambh','ashoka','michelangelo','ancient civilizations','archaeology')),
    'horror': ('Horror', 'spooky decor and horror-inspired finds', ('horror','haunted','ghost','ghosts','skull','halloween','scary','creepy','spooky','paranormal')),
    'luxury': ('Luxury', 'elegant accessories and decor', ('luxury unlocked','luxury','premium lifestyle','watch box','leather wallet','luxury goods','luxury finds')),
    'discover': ('Discover', 'interesting everyday discoveries', ('discover','mind blowing facts','amazing facts','interesting facts','discovery','curiosity')),
    'ocean': ('Ocean', 'ocean-inspired decor and marine finds', ('deep ocean','oceanerteam','ocean','marine','sea turtle','sea creatures','sea life','underwater','aquatic','ocean wave','deep sea')),
}
MARKETS = {'': 'Automatic (visitor location)', 'US': 'USA', 'IN': 'India'}
PLATFORMS = ('YouTube', 'Facebook')
# Explicit topic/profile aliases: exact normalization prevents accidental matches.
ALIASES = {norm(k): k for k in CATEGORIES}
ALIASES.update({norm(v[0]): k for k,v in CATEGORIES.items()})
ALIASES.update({'lord buddha':'divine','lord hanuman':'hanuman','tech and electronics':'gadgets',
                'tech electronics':'gadgets','ocean facts':'ocean','deep ocean facts':'ocean',
                'history uncovered':'history','divine truth':'divine','luxury unlocked':'luxury',
                'success business':'success','baby parenting':'baby','divine spiritual':'divine'})

def detect_category(*texts):
    """Return a category only for a clear match; ties go to owner review."""
    for value in texts:
        value = norm(str(value or ''))
        if not value:
            continue
        if value in ALIASES: return ALIASES[value]
        padded = ' '+value+' '
        scores = {}
        for key, (_, _, keywords) in CATEGORIES.items():
            hits = {norm(word) for word in keywords if ' '+norm(word)+' ' in padded}
            if hits:
                scores[key] = sum(2+len(word.split()) for word in hits)
        if not scores: continue
        # Specific subjects should beat broad generic associations.
        if 'hanuman' in scores and 'divine' in scores: scores.pop('divine')
        if 'ocean' in scores and 'wildlife' in scores and any(x in padded for x in (' deep sea ', ' deep ocean ', ' sea turtle ', ' ocean ', ' marine ')): scores.pop('wildlife')
        top = max(scores.values())
        winners = [k for k,score in scores.items() if score == top]
        return winners[0] if len(winners)==1 else ''
    return ''

def category_url(category, market=''):
    if category not in CATEGORIES or market not in MARKETS:
        raise ValueError('Choose a valid WhyFasty category and marketplace.')
    return 'https://whyfasty.com/'+category+('?market='+market if market else '')

def select_category(settings, job, profile_name=''):
    explicit = settings.get('category') or ''
    if explicit in CATEGORIES: return explicit
    saved = job.get('comment_category') or ''
    if saved in CATEGORIES: return saved
    return (detect_category(job.get('title'), job.get('description')) or
            detect_category(profile_name) or
            (settings.get('last_category') if settings.get('last_category') in CATEGORIES else ''))

# The wording varies without false discounts, false claims, fabricated product details
# or urgency. This is one relevant first-party comment on a video, not repeated replies.
OPENERS = (
    'Enjoyed this topic?', 'If this caught your interest,', 'Looking for related finds?',
    'Curious to explore more?', 'For anyone interested in this theme,',
    'Want to discover something related?', 'Here is a place to explore more.',
    'If you are exploring this topic,', 'Looking for fresh ideas?',
    'For more discoveries inspired by this video,', 'Love exploring new ideas?',
    'Want a little more inspiration?', 'Keep exploring this theme.',
    'Inspired by this topic?', 'For viewers who want to explore further,',
    'If this is your kind of content,', 'Interested in practical finds?',
    'Take a closer look at this theme.',
)
CALLS = (
    'Browse {subject} at WhyFasty:', 'Explore our collection of {subject}:',
    'Find more ideas in our {subject} collection:', 'See our curated {subject}:',
    'We have a dedicated collection of {subject}:', 'Discover {subject} on WhyFasty:',
    'Have a look at these {subject}:', 'Browse our picks for {subject}:',
    'Check the category for {subject}:', 'Explore related {subject} here:',
    'Our WhyFasty collection of {subject} is here:', 'You can browse {subject} here:',
    'Take a look at our {subject} collection:', 'Visit our selection of {subject}:',
)
ENDINGS = (
    'Browse at your own pace.', 'Compare what fits your needs.',
    'See what catches your eye.', 'Explore the collection when you have time.',
    'Find something that suits you.', 'Check current availability before buying.',
    'Save the collection for later.', 'See the latest available picks.',
)
DISCLOSURE = 'Affiliate disclosure: I may earn from qualifying purchases.'

def comment_candidates(category, market=''):
    url=category_url(category,market)
    subject=CATEGORIES[category][1]
    pool=list(itertools.product(OPENERS,CALLS,ENDINGS))
    random.shuffle(pool)
    for opener,call,ending in pool:
        yield f'{opener} {call.format(subject=subject)} {url}\n{ending}\n{DISCLOSURE}'

def comment_key(text):
    # Link and standard disclosure do not make otherwise identical text unique.
    return norm(re.sub(r'https?://\S+','',text.replace(DISCLOSURE,'')))

def reserve_comment(c, category, market=''):
    """Reserve exactly once globally using the database uniqueness constraint."""
    for text in comment_candidates(category,market):
        if c.execute('INSERT INTO thunder_comment_memory(key) VALUES(%s) ON CONFLICT DO NOTHING RETURNING key',(comment_key(text),)).fetchone():
            return text
    raise ValueError('Unique comment pool exhausted for this category. Review manually.')

def parse_video_url(value, platform):
    """Extract video ID without fetching or following untrusted links."""
    p=urlparse(str(value or '').strip())
    if p.scheme!='https' or p.username or p.password or p.port not in (None,443):
        raise ValueError('Enter a direct HTTPS video link.')
    host=(p.hostname or '').lower()
    parts=[x for x in p.path.split('/') if x]
    query=parse_qs(p.query)
    candidate=''
    if platform=='YouTube':
        if host=='youtu.be' and len(parts)==1: candidate=parts[0]
        elif host in ('youtube.com','www.youtube.com','m.youtube.com','music.youtube.com'):
            if parts==['watch']: candidate=(query.get('v') or [''])[0]
            elif len(parts)==2 and parts[0] in ('shorts','live','embed'): candidate=parts[1]
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}',candidate): raise ValueError('Use a direct YouTube watch, Shorts, live or youtu.be video URL.')
    elif platform=='Facebook':
        if host in ('facebook.com','www.facebook.com','m.facebook.com','web.facebook.com'):
            if parts and parts[0]=='watch': candidate=(query.get('v') or [''])[0]
            elif len(parts)>=2 and parts[-2] in ('videos','reel','reels'): candidate=parts[-1]
        if not re.fullmatch(r'[0-9]{5,30}',candidate): raise ValueError('Use a direct Facebook video or Reel link with a numeric video ID, not a share-shortened link.')
    else: raise ValueError('Choose YouTube or Facebook.')
    return candidate

def eligible_job(row):
    return ((row['platform']=='YouTube' and row['status']=='Uploaded public' and bool(row.get('youtube_id')) and row.get('kids') is not True)
            or (row['platform']=='Facebook' and row['status']=='Published' and bool(row.get('facebook_id'))))
