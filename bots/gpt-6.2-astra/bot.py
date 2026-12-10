import math

def pos(u):return (u['x'],u['y'])
def d(a,b):return (a[0]-b[0])**2+(a[1]-b[1])**2

class BotAI:
 def __init__(self):
  self.bad={};self.mem={};self.sites={};self.push=False;self.mil=set();self.dest=None;self.until=0;self.air=False;self.last={}
 def on_step(self,o):
  t=o['game_loop'];h=o['start'];x,y=h;l,b,r,top=o['bounds'];us=o['units'];own=[u for u in us if u['alliance']=='Self'];en=[u for u in us if u['alliance']=='Enemy'];neu=[u for u in us if u['alliance']=='Neutral'];patches=[u for u in neu if u.get('mineral_contents',0)>0];local=sorted(patches,key=lambda u:d(h,pos(u)))[:8];mines=[u for u in local if d(h,pos(u))<180] or local
  def get(*ids):return [u for u in own if u['type'] in ids]
  w=get(45);army=get(48);dep=get(19,47);racks=get(21);bun=get(24);cc=get(18,132);bay=get(22);tur=get(23);ready=lambda u:u['build']>=.999;m=o['minerals'];free=o['food_cap']-o['food_used'];cmds=[];busy=set()
  def cmd(a,group,p=None,target=None):
   tags=[u['tag'] for u in group][:256]
   if not tags or len(cmds)>=64:return
   c={'ability':a,'units':tags};busy.update(tags)
   if p is not None:c['point']=[max(l,min(r-.1,p[0])),max(b,min(top-.1,p[1]))]
   if target is not None:c['target']=target['tag']
   cmds.append(c)
  goal=tuple(max(o['starts'] or [(l+r-x,b+top-y)],key=lambda p:d(p,h)));dx,dy=goal[0]-x,goal[1]-y;z=max(1,math.hypot(dx,dy));dx/=z;dy/=z
  buildings=cc+dep+racks+bun+bay+tur;blocks=[pos(v) for v in neu if d(h,pos(v))<1156];reserved=[]
  def avail():return [v for v in w if v['tag'] not in busy and not any(318<=a<=333 or a==1 for a in v['orders'])]
  def build(a,cost,ax,ay):
   nonlocal m
   pool=avail()
   if m<cost or not pool:return
   if any(a in v['orders'] for v in w) and t-self.bad.get(a,-9999)<176:return
   off=0 if a in (319,323) else .5;opts=[]
   for i in range(-18,19,2):
    for j in range(-18,19,2):
     p=(round(ax-off)+i+off,round(ay-off)+j+off)
     if not(l+2<p[0]<r-2 and b+2<p[1]<top-2) or self.bad.get((a,p),-9999)>t-2000:continue
     if any(max(abs(p[0]-v['x']),abs(p[1]-v['y']))<(4 if v in cc else 3.5) for v in buildings):continue
     if any(d(p,q)<(4 if a==323 else 15) for q in blocks) or any(d(p,q)<20 for q in reserved):continue
     opts.append(p)
   if opts:
    p=min(opts,key=lambda q:d(q,(ax,ay)));cmd(a,[min(pool,key=lambda v:d(p,pos(v)))],p);self.bad[a,p]=self.bad[a]=t;reserved.append(p);m-=cost
  def place(a,c,f,s):build(a,c,x+dx*f-dy*s,y+dy*f+dx*s)
  if not dep or (free+8*sum(not ready(v) for v in dep)<=max(3,len(racks)*1.5) and o['food_cap']<200):place(319,100,5,3)
  if any(map(ready,dep)) and not racks:place(321,150,6,-2)
  for v in racks:
   if ready(v) and not v['orders'] and m>=50 and free>0:cmd(560,[v]);m-=50;free-=1
  if any(map(ready,racks)) and not bun:place(324,100,4,0)
  if any(v['type'] in (108,92,112,55) for v in en):self.air=True
  if not bay and (self.air or (len(racks)>=3 and t>3100)):place(322,125,1,-7)
  if any(map(ready,bay)) and len(tur)<(4 if self.air else 2):
   q=pos(mines[(len(tur)*4)%len(mines)]) if mines else h
   if len(tur)<2:build(323,100,(x+q[0])*.5+dy*(3 if tur else -3),(y+q[1])*.5-dx*(3 if tur else -3))
   else:place(323,100,6,6 if len(tur)==2 else -6)
  if racks and len(racks)<(7 if bun else 3) and (len(racks)<3 or m>=205):place(321,150,8,-5)
  for v in cc:
   if v['energy']>=50 and mines:cmd(171,[v],target=max(mines,key=lambda n:n['mineral_contents']))
   if not v['orders'] and ready(v):
    if v['type']==18 and any(map(ready,racks)) and m>=150:cmd(1516,[v]);m-=150
    elif m>=50 and free>0 and len(w)<21 and (len(w)<13 or dep) and (racks or not any(map(ready,dep))):cmd(524,[v]);m-=50
  threat=[v for v in en if v['type'] not in (106,129,151) and d(h,pos(v))<480];near=min(threat,key=lambda v:d(h,pos(v))) if threat else None;bunk=next((v for v in bun if ready(v)),None)
  for v in tur+bun:
   if ready(v) and v['health']<(245 if v in tur else 390) and t%64<16:cmd(316,sorted(avail(),key=lambda u:d(pos(v),pos(u)))[:4],target=v)
  defenders=set();ground=[v for v in threat if v['type'] not in (108,112,55,54,35) and d(h,pos(v))<220]
  if ground and len(army)<12:
   n=min(len(w),max(3,2*len(ground)+2-len(army)));p=pos(min(ground,key=lambda u:d(h,pos(u))));pool=sorted(avail(),key=lambda u:d(pos(u),p)+(80 if u['health']<16 else 0))[:n];defenders={u['tag'] for u in pool};cmd(23,[u for u in pool if u['tag'] not in self.mil or not u['orders'] or t%96<16],p)
  for u in w:
   if mines and u['tag'] not in defenders|busy and (not u['orders'] or u['tag'] in self.mil):cmd(295,[u],target=mines[u['tag']%len(mines)])
  self.mil=defenders
  for v in buildings:
   if not ready(v) and t%112<16 and not any(d(pos(v),pos(u))<12 for u in w) and avail():cmd(1,[min(avail(),key=lambda u:d(pos(u),pos(v)))],target=v)
  known=set(range(18,32))|set(range(59,73))|set(range(86,103))|{36,43,44,46,130,132,133,134,142,1910};visible={v['tag'] for v in en}
  for v in en:
   if v['type'] in known:self.mem[v['tag']]=pos(v)
  for tag,p in list(self.mem.items()):
   if tag not in visible and any(d(pos(u),p)<60 for u in army+w):del self.mem[tag]
  self.sites.setdefault(goal,-10000)
  for u in patches:
   q=pos(u)
   if all(d(q,s)>150 for s in self.sites):self.sites[q]=-5000
  if len(army)>=22 or (not cc and army):self.push=True
  if cc and len(army)<5:self.push=False
  if not self.push and bunk and 0<len(army)<5:cmd(1,army[:4],target=bunk)
  troops=[v for v in army if v['tag'] not in busy];guard=[]
  if self.push and cc and troops:
   n=min(len(troops)//3,12 if self.air else 6);guard=sorted(troops,key=lambda u:d(h,pos(u)))[:n];ids={u['tag'] for u in guard};troops=[u for u in troops if u['tag'] not in ids]
  def march(group,p):
   moving=[]
   for u in group:
    old,at=self.last.get(u['tag'],(None,-999))
    if old is None or d(old,p)>4 or t-at>224 or (not u['orders'] and d(pos(u),p)>12):moving.append(u);self.last[u['tag']]=(p,t)
   cmd(23,moving,p)
  home=pos(near) if near else (x+2*dx,y+2*dy);march(guard,home)
  if not self.push:march(troops,home)
  elif troops:
   center=(sum(u['x'] for u in troops)/len(troops),sum(u['y'] for u in troops)/len(troops));targets=[q for q in self.mem.values() if not cc or d(h,q)>420] or list(self.mem.values())
   if targets:p=min(targets,key=lambda q:d(q,center));self.dest=None
   else:
    for q in self.sites:
     if any(d(q,pos(u))<75 for u in army+w):self.sites[q]=t
    if self.dest is None or self.sites.get(self.dest)==t or t>=self.until:
     if self.dest is not None:self.sites[self.dest]=t
     if min(self.sites.values())>=0:
      for i in range(int(l+9),int(r),16):
       for j in range(int(b+9),int(top),16):self.sites.setdefault((i,j),0)
     self.dest=min(self.sites,key=lambda q:(self.sites[q],d(q,center)));self.until=t+int(400+9*math.sqrt(d(self.dest,center)))
    p=self.dest
   march(troops,p)
  return cmds
