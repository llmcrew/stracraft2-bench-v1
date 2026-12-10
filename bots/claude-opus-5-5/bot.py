import math
SCV=45;MAR=48;CCT={18,132,130};DEP={19,47};RAXT={21,46}
GEY={342,343,344,608,880,881}
BLD={86,100,101,89,88,90,91,92,93,94,95,96,97,98,99,102,142,504,901,139,140,18,19,20,21,22,23,24,25,26,27,28,29,30,36,37,38,39,40,41,42,43,44,46,47,130,132,134,5,6,59,60,61,62,63,64,65,66,67,68,69,70,71,72,133,1910,1943,1994,1995}
AIR={106,128,129,893,1912};FLY={108,112,114,54,55,56,57,35,689,734,78,79,80,81,82,495,496,10,36,43,44,46,134}
WK={45,84,104}
OKAB={23,16,295,318,319,321,524,560}
def D(a,b):return math.hypot(a[0]-b[0],a[1]-b[1])
def P(u):return(u['x'],u['y'])
def OR(u):
 r=[]
 for x in u.get('orders')or[]:
  if isinstance(x,dict):x=x.get('ability',0)
  try:r.append(int(x))
  except Exception:pass
 return r
def UV(a,b):
 l=D(a,b) or 1.0
 return((b[0]-a[0])/l,(b[1]-a[1])/l)
class BotAI:
 def __init__(s):
  s.ini=0;s.known={};s.bad=set();s.pend={};s.pulled=set();s.atk=0;s.vis=set();s.la=-999;s.mi=0
  s.ccp=None;s.ccbi={};s.tst={};s.lt=-999;s.hold=0;s.en=[];s.bk0=0
 def on_step(s,o):
  try:return s.step(o)[:64]
  except Exception:return []
 def setup(s,o,U):
  st=tuple(o['start']);s.base=st;b=o['bounds']
  mins=[u for u in U if u['alliance']=='Neutral' and u.get('mineral_contents',0)>0]
  gs=[P(u) for u in U if u['type'] in GEY]
  cl=[]
  for m in mins:
   p=P(m)
   for c in cl:
    if D(c[0],p)<9:c.append(p);break
   else:cl.append([p])
  s.exps=[]
  for c in cl:
   if len(c)<4:continue
   cx=sum(x for x,_ in c)/len(c);cy=sum(y for _,y in c)/len(c)
   g=[q for q in gs if D(q,(cx,cy))<11];res=c+g;sp=[]
   for dx in range(-11,12):
    for dy in range(-11,12):
     p=(math.floor(cx)+dx+.5,math.floor(cy)+dy+.5)
     if not(b[0]+4<p[0]<b[2]-4 and b[1]+4<p[1]<b[3]-4):continue
     if any(D(p,q)<6 for q in c) or any(D(p,q)<7 for q in g):continue
     sp.append((sum(D(p,q) for q in res),p))
   sp.sort()
   if sp:s.exps.append(((cx,cy),[q for _,q in sp[:6]]))
  s.exp=[e[1][0] for e in s.exps]
  ss=[tuple(p) for p in o.get('starts',[]) if D(p,st)>10]
  s.es=max(ss,key=lambda p:D(p,st)) if ss else (max(s.exp,key=lambda p:D(p,st)) if s.exp else None)
  pts=([s.es] if s.es else [])+s.exp
  for gx in range(int(b[0])+12,int(b[2])-8,22):
   for gy in range(int(b[1])+12,int(b[3])-8,22):pts.append((float(gx),float(gy)))
  s.pts=pts
  bm=[P(m) for m in mins if D(P(m),st)<14]
  if bm:d=UV((sum(x for x,_ in bm)/len(bm),sum(y for _,y in bm)/len(bm)),st)
  elif s.es:d=UV(st,s.es)
  else:d=(1.0,0.0)
  e=UV(st,s.es) if s.es else d
  s.rally=(st[0]+e[0]*8,st[1]+e[1]*8)
  p=(-d[1],d[0]);c=[]
  for a in range(7):
   for k in range(-3,4):
    x=st[0]+d[0]*(6+4*a)+p[0]*4*k;y=st[1]+d[1]*(6+4*a)+p[1]*4*k
    if not(b[0]+3<x<b[2]-3 and b[1]+3<y<b[3]-3):continue
    if any(D(q,(x,y))<6 for q in bm+gs):continue
    c.append((x,y))
  c.sort(key=lambda q:D(q,st));s.bk0=len(c)
  s.cand=c
 def spot(s,k,ab):
  x,y=s.cand[k]
  return (float(round(x)),float(round(y))) if ab==319 else (math.floor(x)+.5,math.floor(y)+.5)
 def army(s,mar,gl,cmd):
  cx=sum(u['x'] for u in mar)/len(mar);cy=sum(u['y'] for u in mar)/len(mar)
  ea=[e for e in s.en if e['type'] not in BLD and e['type'] not in WK and e['type'] not in AIR and D(P(e),(cx,cy))<16]
  if len(ea)>1.2*len(mar)+2:
   s.atk=0;s.hold=gl+1200;cmd(16,[u['tag'] for u in mar],pt=s.rally);return
  if s.known:
   q=min(s.known.values(),key=lambda q:D(q,(cx,cy)));cmd(23,[u['tag'] for u in mar],pt=q);return
  for i,q in enumerate(s.pts):
   if i in s.vis:continue
   if any(D(P(u),q)<7 for u in mar) or (i in s.tst and gl-s.tst[i]>1300):s.vis.add(i)
  left=[i for i in range(len(s.pts)) if i not in s.vis]
  if not left:s.vis=set();s.tst={};left=list(range(len(s.pts)))
  if s.es and 0 in left:left=[0]
  i=min(left,key=lambda i:D(s.pts[i],(cx,cy)))
  s.tst.setdefault(i,gl)
  cmd(23,[u['tag'] for u in mar],pt=s.pts[i])
 def step(s,o):
  U=o.get('units')or[];gl=o.get('game_loop',0)
  if not s.ini:s.setup(o,U);s.ini=1
  me=[u for u in U if u['alliance']=='Self'];en=[u for u in U if u['alliance']=='Enemy'];s.en=en
  s.mine={int(u['tag']) for u in me};alltags={int(u['tag']) for u in U};C=[]
  def cmd(ab,tags,pt=None,tg=None):
   if ab not in OKAB:return
   if tg is not None and int(tg) not in alltags:return
   t=[int(x) for x in tags if int(x) in s.mine]
   for i in range(0,len(t),256):
    c={'ability':ab,'units':t[i:i+256]}
    if pt is not None:c['point']=[float(pt[0]),float(pt[1])]
    elif tg is not None:c['target']=int(tg)
    C.append(c)
  ccs=[u for u in me if u['type'] in CCT];dcc=[u for u in ccs if u['build']>=1]
  mc=[u for u in ccs if D(P(u),s.base)<6]
  base=P(mc[0]) if mc else (P(ccs[0]) if ccs else s.base)
  scv=[u for u in me if u['type']==SCV];mar=[u for u in me if u['type']==MAR]
  rax=[u for u in me if u['type'] in RAXT];dep=[u for u in me if u['type'] in DEP]
  structs=[u for u in me if u['type'] in CCT or u['type'] in DEP or u['type'] in RAXT or u['type'] in (20,22,24)]
  m=o.get('minerals',0);fu=o.get('food_used',0);fc=o.get('food_cap',0)
  et=set()
  for e in en:
   et.add(e['tag'])
   if e['type'] in BLD:s.known[e['tag']]=P(e)
  for t,q in list(s.known.items()):
   if t not in et and any(D(P(u),q)<6 for u in me):del s.known[t]
  allm=[u for u in U if u['alliance']=='Neutral' and u.get('mineral_contents',0)>0]
  mbc={c['tag']:[u for u in allm if D(P(u),P(c))<11] for c in dcc}
  mins=mbc.get(mc[0]['tag'],[]) if mc and mc[0] in dcc else []
  builders={u['tag'] for u in scv if set(OR(u))&{318,319,320,321,324}}
  def nearcc(p):return min([D(p,P(c)) for c in ccs] or [D(p,base)])
  thr=[e for e in en if e['type'] not in AIR and e['type'] not in BLD and nearcc(P(e))<16]
  if sum(1 for e in thr if e['type'] in WK)<3:thr=[e for e in thr if e['type'] not in WK]
  sthr=[e for e in en if e['type'] in BLD and nearcc(P(e))<14]
  fig=[e for e in thr if e['type'] not in FLY and D(P(e),base)<18]
  homem=[u for u in mar if D(P(u),base)<30]
  mt=min(mins,key=lambda u:D(P(u),base))['tag'] if mins else None
  if fig and len(fig)<=10 and len(homem)<1.5*len(fig)+1:
   tp=P(min(fig,key=lambda e:D(P(e),base)))
   cs=sorted([u for u in scv if u['tag'] not in builders and u['health']>12 and D(P(u),base)<20],key=lambda u:(u['tag'] not in s.pulled,D(P(u),tp)))
   new={u['tag'] for u in cs[:min(len(fig)*2+1,14)]}
   drop=[t for t in s.pulled if t not in new]
   if drop and mt is not None:cmd(295,drop,tg=mt)
   s.pulled=new
   if new:cmd(23,list(new),pt=tp)
  elif s.pulled:
   if mt is not None:cmd(295,list(s.pulled),tg=mt)
   s.pulled=set()
  good=[c for c in dcc if mbc.get(c['tag'])]
  if good:
   for u in scv:
    if not OR(u) and u['tag'] not in s.pulled:
     c=max(good,key=lambda c:c.get('ideal',16)-c.get('assigned',0));ml=mbc[c['tag']]
     s.mi+=1;cmd(295,[u['tag']],tg=ml[s.mi%len(ml)]['tag']);c['assigned']=c.get('assigned',0)+1
   if gl-s.lt>=64 and len(good)>1:
    hi=max(good,key=lambda c:c.get('assigned',0)-c.get('ideal',16));lo=min(good,key=lambda c:c.get('assigned',0)-c.get('ideal',16))
    if hi.get('assigned',0)-hi.get('ideal',16)>2 and lo.get('ideal',16)-lo.get('assigned',0)>2:
     mv=[u['tag'] for u in scv if D(P(u),P(hi))<10 and u['tag'] not in builders and u['tag'] not in s.pulled][:3]
     if mv:cmd(295,mv,tg=mbc[lo['tag']][0]['tag']);s.lt=gl
  cap=min(66,16*len(good)+6) if good else 22
  for cc in dcc:
   if not OR(cc) and len(scv)<cap and m>=50 and fu<fc:
    cmd(524,[cc['tag']]);m-=50;fu+=1;scv.append(cc)
  scv=[u for u in scv if u['type']==SCV]
  if s.ccp:
   t0,bt,ei,sp=s.ccp;b=next((u for u in scv if u['tag']==bt),None)
   if any(D(P(u),sp)<3 for u in ccs):s.ccp=None
   elif b is None:s.ccp=None
   elif (gl-t0>40 and 318 not in OR(b)) or gl-t0>1500:s.ccbi[ei]=s.ccbi.get(ei,0)+1;s.ccp=None
  want=1+(gl>5000 and len(mar)>=10)+(gl>12000)+(gl>20000)
  save=0
  if not s.ccp and len(ccs)<want:
   opts=[]
   for i,(cen,sps) in enumerate(s.exps):
    if D(cen,s.base)<14 or (s.es and D(cen,s.es)<14):continue
    if s.ccbi.get(i,0)>=len(sps):continue
    if any(D(P(c),sps[0])<9 for c in ccs):continue
    if any(D(q,cen)<14 for q in s.known.values()):continue
    opts.append((D(cen,s.base),i))
   fr=[u for u in scv if u['tag'] not in builders and u['tag'] not in s.pulled]
   if opts and fr:
    if m>=400:
     i=min(opts)[1];sp=s.exps[i][1][s.ccbi.get(i,0)]
     b=min(fr,key=lambda u:D(P(u),sp));cmd(318,[b['tag']],pt=sp);builders.add(b['tag']);s.ccp=(gl,b['tag'],i,sp)
    elif len(mar)>=12 and not fig:save=1
  if s.ccp:m-=400
  for k,(t0,bt,ab) in list(s.pend.items()):
   sp=s.spot(k,ab)
   if any(D(P(u),sp)<1.5 for u in structs):del s.pend[k];continue
   b=next((u for u in scv if u['tag']==bt),None)
   if b is None:del s.pend[k];continue
   if (gl-t0>40 and ab not in OR(b)) or gl-t0>600:s.bad.add(k);del s.pend[k]
  def place(ab):
   used=[P(u) for u in structs]+[s.spot(k,s.pend[k][2]) for k in s.pend]
   fr=[u for u in scv if u['tag'] not in builders and u['tag'] not in s.pulled and D(P(u),base)<25]
   if not fr:return 0
   for k in range(s.bk0):
    if k in s.bad or k in s.pend:continue
    sp=s.spot(k,ab)
    if any(D(sp,q)<3.2 for q in used):continue
    b=min(fr,key=lambda u:D(P(u),sp))
    cmd(ab,[b['tag']],pt=sp);s.pend[k]=(gl,b['tag'],ab);builders.add(b['tag']);return 1
   return 0
  dprog=sum(1 for u in dep if u['build']<1)+sum(1 for v in s.pend.values() if v[2]==319)
  if fc<200 and fc-fu<2+2*len(rax)+len(dcc) and dprog<(1 if len(rax)<3 else (2 if len(rax)<6 else 3)) and m>=100:
   if place(319):m-=100
  ddone=any(u['build']>=1 for u in dep)
  nr=len(rax)+sum(1 for v in s.pend.values() if v[2]==321)
  tg=1 if gl<1300 else (3 if gl<2600 else (4 if gl<5400 else 5+2*max(0,len(dcc)-1)))
  if gl>=2000 and m>=400:tg=max(tg,min(10,len(rax)+1))
  if ddone and nr<tg and m>=150 and not save:
   if place(321):m-=150
  for r in rax:
   if r['type']==21 and r['build']>=1 and not OR(r) and m>=(450 if save else 50) and fu<fc:
    cmd(560,[r['tag']]);m-=50;fu+=1
  if len(mar)>=28 and gl>=s.hold:s.atk=1
  elif len(mar)<10:s.atk=0
  df=set()
  tgt=thr or (sthr if len(mar)>=4 else [])
  if tgt:
   tp=P(min(tgt,key=lambda e:nearcc(P(e))))
   big=sum(1 for e in thr if e['type'] not in WK and e['type'] not in FLY)>=3
   dm=[u['tag'] for u in mar if (not s.atk) or big or nearcc(P(u))<35];df=set(dm);cmd(23,dm,pt=tp)
  if s.atk:
   if mar and gl-s.la>=32:
    s.la=gl;rest=[u for u in mar if u['tag'] not in df]
    if rest:s.army(rest,gl,cmd)
  elif not tgt:
   cmd(23,[u['tag'] for u in mar if not OR(u) and D(P(u),s.rally)>4],pt=s.rally)
  return C
