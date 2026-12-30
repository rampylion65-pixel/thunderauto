import random,re,unicodedata,itertools
from datetime import datetime,timedelta,timezone
IST=timezone(timedelta(hours=5,minutes=30))
def norm(s): return ' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',s).casefold()))
class TitleHistory:
 """Persistent exact-match keys plus conservative near-duplicate detection."""
 def __init__(self,keys=()):
  self.keys=set(); self.index={}
  for k in keys: self.add(k)
 def tokens(self,title): return frozenset(norm(title).split())
 def add(self,title):
  k=norm(title)
  if not k or k in self.keys: return
  self.keys.add(k)
  words=self.tokens(k)
  for word in words: self.index.setdefault(word,set()).add(k)
 def contains(self,title):
  k=norm(title)
  if not k or k in self.keys: return True
  words=self.tokens(k)
  # Token order-only changes and near copies with many matching words.
  if not words: return True
  matches={}
  for word in words:
   for old in self.index.get(word,()): matches[old]=matches.get(old,0)+1
  for old,n in matches.items():
   ow=self.tokens(old)
   if words==ow or (min(len(words),len(ow))>=5 and n/(len(words)+len(ow)-n)>=.82): return True
  return False

BUDDHA=['Mindfulness','Compassion','Inner Peace','Patience','Letting Go','Kindness','Meditation','Self Awareness','Wisdom','Gratitude','Acceptance','Balance','Simplicity','Generosity','Reflection','Non Attachment','Understanding','Calm','Forgiveness','Right Intention']
HANUMAN=["Devotion","Courage","Faith","Service","Strength","Humility","Loyalty","Ram Bhakti","Selfless Service","Perseverance","Discipline","Hope","Dedication","Fearlessness","Prayer","Compassion","Integrity","Patience","Inner Strength","Surrender"]
GENERAL=['New Perspectives','Key Ideas','Everyday Insights','Meaningful Details','Fresh Discoveries','Important Themes','Thoughtful Reflections','Interesting Perspectives','Essential Concepts','Practical Insights','Creative Ideas','Useful Observations','Exploring Ideas','Closer Look','Daily Inspiration']
GOALS=['Everyday Life','Greater Understanding','Personal Growth','A Fresh Perspective','Meaningful Reflection','Daily Inspiration','A Clearer Mind','New Insights','Thoughtful Living','Deeper Awareness']
OPENERS=[
 "{topic} on {angle}: What Matters Most", "When Life Tests Your {angle}, Remember {topic}",
 "What {topic} Can Teach Us About {angle}", "The Quiet Power of {angle} | {topic}",
 "{angle} Is a Practice, Not a Destination — {topic}", "Rethinking {angle} Through {topic}",
 "How {angle} Changes the Way We See Life | {topic}", "A Simple Reminder About {angle} from {topic}",
 "Finding Strength in {angle} — {topic}", "What We Overlook About {angle} | {topic}",
 "{topic} and {angle}: Start with One Small Step", "Make Room for {angle} in Your Day | {topic}",
 "From {angle} to {goal}: A Reflection on {topic}", "{topic}: When {angle} Meets {goal}",
 "Can {angle} Help Us Find {goal}? | {topic}", "Choose {angle} and Make Space for {goal} | {topic}",
 "The Link Between {angle} and {goal} — {topic}", "A Moment of {angle} for {goal} | {topic}",
 "Before You Give Up on {goal}, Reflect on {angle} | {topic}",
 "{topic}: Why {angle} Matters in the Search for {goal}",
 "Small Steps Toward {goal} Through {angle} | {topic}", "What {angle} Reveals About {goal} — {topic}",
 "Beyond the Noise: {angle} and {goal} | {topic}", "A Different Way to Think About {angle} | {topic}",
 "Living with {angle}: A Gentle Path to {goal} | {topic}", "Lessons in {angle} for a Life of {goal} | {topic}",
 "Pause and Reflect: {angle} Today | {topic}", "{goal} Begins with {angle} — {topic}",
 "A Fresh Look at {angle} When Seeking {goal} | {topic}",
 "Bring {angle} into Moments of Uncertainty | {topic}", "The Everyday Meaning of {angle} | {topic}"]
# Topic-specific English title vocabulary. Titles stay descriptive rather than inventing
# facts about a video the app has not inspected.
CATEGORY_ANGLES={
 'gadgets':['Smart Home Gear','Desk Tech','Phone Accessories','Portable Tech','Everyday Gadgets','Useful Electronics','Travel Tech','Charging Essentials','Compact Devices','Tech Upgrades','Wireless Accessories','Practical Tools'],
 'home':['Space Saving Ideas','Home Organization','Daily Essentials','Decor Finds','Cozy Spaces','Storage Solutions','Bedroom Details','Everyday Upgrades','Practical Home Goods','Simple Home Ideas','Useful Accessories'],
 'kitchen':['Kitchen Essentials','Cooking Tools','Meal Prep Gear','Storage Ideas','Useful Utensils','Countertop Finds','Practical Gadgets','Everyday Kitchen Upgrades'],
 'beauty':['Personal Care','Everyday Beauty','Beauty Essentials','Skincare Accessories','Simple Routines','Grooming Tools','Travel Finds','Hair Care Accessories'],
 'fashion':['Everyday Style','Classic Accessories','Wardrobe Essentials','Practical Bags','Smart Outfit Details','Travel Style','Versatile Finds','Timeless Pieces'],
 'fitness':['Exercise Gear','Home Workouts','Movement Essentials','Training Accessories','Recovery Tools','Fitness Finds','Workout Spaces','Practical Equipment'],
 'car':['Car Care','Vehicle Accessories','Road Trip Essentials','Practical Tools','Driving Essentials','Emergency Gear','Everyday Car Finds','Travel Accessories'],
 'pets':['Pet Care Essentials','Feeding Accessories','Comfortable Spaces','Playtime Finds','Grooming Tools','Everyday Pet Gear','Practical Pet Products','Pet Organization'],
 'travel':['Packing Essentials','Portable Accessories','Comfort Finds','Travel Organization','Road Trip Gear','Space Saving Tools','Practical Travel Finds','Weekend Essentials'],
 'trending':['Everyday Discoveries','Interesting Finds','Useful Accessories','Creative Ideas','Practical Upgrades','Curated Picks','Fresh Perspectives','Unexpected Finds'],
 'wildlife':['Birds','Wild Animals','Natural Habitats','Nature Watching','Amazing Creatures','Animal Adaptations','Wild Places','Biodiversity','Nature Discoveries','Birdwatching'],
 'baby':['Everyday Parenting','Nursery Essentials','Baby Care','Storage Finds','Bath Time','Practical Baby Gear','Family Routines','Parenting Accessories'],
 'success':['Workspace Ideas','Productivity','Personal Growth','Business Books','Focus and Habits','Planning Tools','Daily Routines','Professional Development','Time Management','Desk Essentials'],
 'history':['Ancient Worlds','Historical Objects','World History','Historic Places','Cultural Heritage','Archaeology','Remarkable Artifacts','Past Civilizations','Historical Books','Lost Stories'],
 'horror':['Haunted Stories','Spooky Atmosphere','Dark Folklore','Horror Books','Mystery','Creepy Decor','Unusual Tales','Classic Horror','Spooky Collectibles'],
 'luxury':['Elegant Details','Timeless Design','Premium Accessories','Luxury Style','Classic Decor','Refined Spaces','Quality Finds','Everyday Elegance','Collectible Pieces'],
 'discover':['Unexpected Finds','Interesting Discoveries','Curious Details','Fresh Ideas','Practical Products','Surprising Themes','Creative Finds','Everyday Curiosities'],
 'ocean':['Deep Sea Wonders','Marine Life','Sea Turtles','Ocean Mysteries','Coral Reefs','Underwater Worlds','Aquatic Creatures','Ocean Discoveries','Marine Habitats','Sea Inspired Finds'],
}
CATEGORY_PATTERNS=[
 '{angle}: A Closer Look at {topic}', 'Discover {angle} | {topic}', '{topic}: Exploring {angle}',
 'A Fresh Look at {angle} — {topic}', '{angle} Worth Exploring | {topic}', 'The Fascination of {angle} | {topic}',
 '{topic} in Focus: {angle}', 'What Makes {angle} Interesting? | {topic}', 'Exploring {angle} with {topic}',
 'A Little More About {angle} | {topic}', 'Beyond the Basics: {angle} | {topic}',
 'What to Know About {angle} | {topic}', '{topic} Discoveries: {angle}',
 'Take a Look at {angle} — {topic}', 'The World of {angle} | {topic}', '{angle} and Everyday Curiosity | {topic}',
 'Finding Inspiration in {angle} — {topic}', 'A New Perspective on {angle} | {topic}',
 '{topic}: {angle} for Curious Viewers', '{angle} to Explore Next | {topic}',
 '{topic} and the Appeal of {angle}', '{angle}: Ideas and Discoveries | {topic}',
 '{topic} Spotlight: {angle}', 'A Quick Look at {angle} | {topic}',
 'Exploring the Details of {angle} — {topic}', '{angle} Through a Fresh Lens | {topic}',
 'Discovering More About {angle} — {topic}', 'Why Explore {angle}? | {topic}',
 '{angle} and New Perspectives | {topic}', 'The Curiosity Behind {angle} — {topic}',
 'From {angle} to {goal} | {topic}', '{topic}: {angle} and {goal}', 'Explore {angle} for {goal} | {topic}',
]
HINDI_ANGLES=['करुणा','धैर्य','मन की शांति','दया','ध्यान','साहस','विश्वास','विनम्रता','क्षमा','संयम','आत्मचिंतन','सकारात्मक सोच','संतुलन','आशा','सादगी']
HINDI_GOALS=['शांत जीवन','नई शुरुआत','आत्मिक विकास','जीवन की समझ','मन की स्पष्टता','प्रेरणा','आत्मविश्वास','सच्ची खुशी']
HINDI_PATTERNS=['{topic}: {angle} का महत्व','{angle} से {goal} की ओर | {topic}','{topic} और {angle} की शक्ति','{goal} के लिए {angle} क्यों जरूरी है? | {topic}','{topic}: {angle} से जुड़ी एक सीख','{angle} को जीवन में अपनाएँ | {topic}','{topic} के साथ {goal} पर चिंतन','{angle} और {goal}: एक नया दृष्टिकोण | {topic}','जीवन के कठिन समय में {angle} | {topic}']
def metadata(topic,names,language='English',used=(),extra=()):
 if language not in ('English','Hindi'): raise ValueError('Choose English or Hindi')
 topic=' '.join(topic.split())
 if not 1<=len(topic)<=60: raise ValueError('Topic must be 1–60 characters')
 if language=='Hindi':
  angles=HINDI_ANGLES+list(extra); goals=HINDI_GOALS; patterns=HINDI_PATTERNS
  if 'buddha' in topic.casefold(): topic='भगवान बुद्ध'
  elif 'hanuman' in topic.casefold(): topic='भगवान हनुमान'
 else:
  angles=(BUDDHA if any(x in topic.lower() for x in ['buddha','buddhist','buddhism']) else HANUMAN if any(x in topic.lower() for x in ['hanuman','bajrangbali']) else GENERAL)+list(extra)
  goals=GOALS; patterns=OPENERS
  # Import lazily: engagement uses norm() from this module.
  from engagement import detect_category
  category=detect_category(topic)
  if category in CATEGORY_ANGLES:
   angles=CATEGORY_ANGLES[category]+list(extra); patterns=CATEGORY_PATTERNS
 history=TitleHistory(used); candidates={}
 for p,a,g in itertools.product(patterns,angles,goals):
  t=p.format(topic=topic,angle=a,goal=g)
  if len(t)<=99 and norm(t) not in history.keys: candidates[t]=a
 pool=list(candidates); random.shuffle(pool); out=[]
 for t in pool:
  if history.contains(t): continue
  history.add(t); a=candidates[t]
  desc=(f'{t}। {topic} के विषय पर एक चिंतन।' if language=='Hindi' else f'{t}. Explore {a.lower()} and {topic.lower()} in this video.')
  out.append({'title':t,'description':desc})
  if len(out)==len(names): return out
 raise ValueError('Unique title pool exhausted. Add new topic phrases or import more titles.')
def schedule(count,daily,start,now=None,occupied=(),mode='new'):
 if not 1<=daily<=5 or count<1: raise ValueError('Invalid count')
 now=now or datetime.now(IST); day=max(datetime.fromisoformat(start).date(),now.date()); out=[]; occupied=list(occupied); by_day={}
 for x in occupied: by_day.setdefault(x.date(),[]).append(x)
 if mode=='instant': return [now.strftime('%Y-%m-%dT%H:%M')]*count
 if mode=='continue' and occupied: day=max(day,max(occupied).date()+timedelta(days=1))
 while len(out)<count:
  existing=by_day.get(day,[]); morning=daily//2 if daily>1 else 1
  slots=[]
  for hour,n in [(6,morning),(17,daily-morning)]:
   existing_n=sum(x.hour==hour for x in existing)
   minutes=[m for m in range(60) if not any(x.hour==hour and x.minute==m for x in existing)]
   for m in sorted(random.sample(minutes,min(len(minutes),max(0,n-existing_n)))):
    x=datetime.combine(day,datetime.min.time(),IST).replace(hour=hour,minute=m)
    if x>now: slots.append(x)
  out.extend(slots[:min(count-len(out),max(0,daily-len(existing)))])
  day+=timedelta(days=1)
 return [x.strftime('%Y-%m-%dT%H:%M') for x in out]
