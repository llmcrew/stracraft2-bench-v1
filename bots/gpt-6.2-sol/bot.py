from collections import defaultdict
from math import hypot

BASE={18,130,132}
FLY={36,43,44,46,134}
AIR=FLY|{10,35,54,55,56,57,78,79,80,81,82,85,106,108,112,114,129,136,495,496,499,689,693,893,1911,1912}
STRUCT=set(range(18,31))|set(range(59,73))|FLY|{37,38,39,40,41,42,47,86,88,89,90,91,92,93,94,95,96,97,98,99,100,101,102,130,132,133,139,140,142,504,1910,1943,1994,1995}
PASS={8,12,13,14,15,16,17,81,82,103,106,128,129,135,151,687,801,893,1911,1912}
WORK={45,84,104}
DEF={23,24,66,98,130}
RAD={18:2.5,130:2.5,132:2.5,19:1,47:1,23:1,37:1,38:1,39:1,40:1,41:1,42:1,60:1,66:1,59:2.5,86:2.5,100:2.5,101:2.5}
BUILD={318,319,320,321,322,323,324,328,329}
MINE={0,1,295,296,3666,3667}

def p(u): return u['x'],u['y']
def d(a,b): return hypot(a[0]-b[0],a[1]-b[1])
def avg(qs): return tuple(sum(q[i] for q in qs)/len(qs) for i in (0,1))
def step(a,b,n):
    r=max(.01,d(a,b)); return a[0]+n*(b[0]-a[0])/r,a[1]+n*(b[1]-a[1])/r
def ord1(u): return (u.get('orders') or [0])[0]
def pad(q): return q[0]+2.5,q[1]-.5

class BotAI:
    def __init__(self):
        self.jobs={}; self.bad={}; self.last={}; self.gas={}; self.loads={}; self.hp={}; self.up={}
        self.fields=set(); self.vents=set(); self.sites=[]; self.site_time=-1; self.vis={}; self.mem={}; self.route=None
        self.hot=-9999; self.scan=-9999; self.push=False

    def on_step(self,o):
        t=o['game_loop']; home=tuple(o['start']); x0,y0,x1,y1=o['bounds']; a=defaultdict(list); own={}; en=[]; ore=[]; gey=[]; seen=set()
        for u in o['units']:
            z=u['tag']; seen.add(z); k=u['type']; ally=u['alliance']
            if ally=='Self': a[k].append(u); own[z]=u
            elif ally=='Enemy': en.append(u)
            elif u.get('mineral_contents',0)>0: ore.append(u); self.fields.add(p(u))
            elif u.get('vespene_contents',0)>0: gey.append(u); self.vents.add(p(u))
        def get(*ks): return [u for k in ks for u in a[k]]
        def ready(us): return [u for u in us if u['build']>=1]
        ws=a[45]; bases=get(18,130,132); rb=ready(bases); dep=get(19,47); refs=get(20,1943)
        rax=a[21]; fac=a[27]; port=a[28]; bunk=a[24]; bio=get(48,51); tanks=get(32,33); med=a[54]; vik=get(34,35)
        buildings=[e for e in en if e['type'] in STRUCT]; ground=[e for e in buildings if e['type'] not in FLY]
        def hd(q): return min((d(q,p(u)) for u in bases),default=d(q,home))
        hostile=[e for e in en if e['type'] not in PASS|WORK and (e['type'] not in STRUCT or e['type'] in DEF)]
        near=[e for e in hostile if hd(p(e))<22]; rush=[e for e in en if e['type'] in WORK and hd(p(e))<9]
        prox=[e for e in ground if hd(p(e))<24 and e['type'] not in {20,61,88,1943,1994,1995}]
        danger=bool(near or len(rush)>=4 or prox)
        if danger: self.hot=t
        far=max((tuple(q) for q in o['starts'] if d(home,q)>10),key=lambda q:d(home,q),default=(x0+x1-home[0],y0+y1-home[1]))
        patches=[p(u) for u in ore if d(home,p(u))<11]
        f=step(avg(patches),home,1) if patches else step(home,far,1)
        if patches: v=(f[0]-avg(patches)[0],f[1]-avg(patches)[1])
        else: v=(f[0]-home[0],f[1]-home[1])
        def loc(fwd,side=0): return home[0]+v[0]*fwd-v[1]*side,home[1]+v[1]*fwd+v[0]*side
        nw=d(home,(29.5,134.5))<3; se=d(home,(114.5,25.5))<2
        m=o['minerals']; g=o['vespene']; free=o['food_cap']-o['food_used']; out=[]; used=set()
        def send(ab,us,q=None,z=None,wait=0,pulse=0,queue=False):
            if len(out)>=64 or (z is not None and (z not in seen or q is not None)): return False
            if isinstance(us,dict): us=[us]
            if q is not None: q=(max(x0+.25,min(x1-.25,q[0])),max(y0+.25,min(y1-.25,q[1])))
            key=(ab,q,z); tags=[]
            for u in us:
                k=u['tag']; old=self.last.get(k, (None,-99999))
                if k not in own or k in used or t-old[1]<pulse or (key==old[0] and t-old[1]<wait): continue
                tags.append(k); used.add(k)
                if len(tags)==256: break
            if not tags: return False
            c={'ability':ab,'units':tags}
            if q is not None: c['point']=list(q)
            if z is not None: c['target']=z
            if queue: c['queue']=True
            out.append(c)
            for k in tags: self.last[k]=(key,t)
            return True
        def buy(ab,u,c,gc=0,s=0,**kw):
            nonlocal m,g,free
            if m<c or g<gc or (s and free<s) or not send(ab,u,**kw): return False
            m-=c; g-=gc; free-=s; return True
        blocks=[(p(u),RAD.get(u['type'],1.5),RAD.get(u['type'],1.5)) for u in list(own.values())+ground if u['type'] in STRUCT-FLY]
        blocks += [(p(u),1,.85) for u in ore]+[(q,1.5,1.5) for q in self.vents]
        blocks += [(pad(p(u)),1,1) for u in rax+fac+port if not u.get('addon')]
        busy=set()
        for k,(q,z,s) in list(self.jobs.items()):
            if any(d(q,p(u))<.8 for u in {18:bases,19:dep,20:refs}.get(k,a[k])): del self.jobs[k]
            elif z not in own or t-s>560 or (t-s>=48 and ord1(own[z]) not in BUILD|{16,3794}):
                self.bad[k,q]=t+3600; del self.jobs[k]
            else:
                busy.add(z); r=RAD.get(k,1.5); blocks.append((q,r,r))
                if k in {21,27,28}: blocks.append((pad(q),1,1))
        self.gas={z:r for z,r in self.gas.items() if z in own and r in own}
        def workers():
            return [w for w in ws if w['tag'] not in used and w['tag'] not in busy and w['tag'] not in self.gas and ord1(w) in MINE and not (ord1(w)==1 and self.last.get(w['tag'],(None,0))[0] is not None and self.last[w['tag']][0][0]==1)]
        def space(q,r):
            x,y=q
            return x0+r<=x<x1-r and y0+r<=y<y1-r and all(abs(x-z[0])>=r+b-.01 or abs(y-z[1])>=r+c-.01 for z,b,c in blocks)
        def build(k,ab,c,center,gc=0,rg=7,node=None):
            if k in self.jobs or m<c or g<gc: return False
            pool=workers()
            if not pool: return False
            r=RAD.get(k,1.5); addon=k in {21,27,28}
            if node is not None: q=p(node)
            else:
                h=r%1; x=round(center[0]-h)+h; y=round(center[1]-h)+h
                pts=sorted(((x+i,y+j) for i in range(-rg,rg+1) for j in range(-rg,rg+1)),key=lambda q:d(q,center)+.08*d(q,home))
                q=next((q for q in pts if self.bad.get((k,q),0)<=t and space(q,r) and (not addon or space(pad(q),1))),None)
            if q is None or self.bad.get((k,q),0)>t: return False
            w=min(pool,key=lambda w:d(p(w),q)+.10*(45-w['health']))
            if not buy(ab,w,c,gc,q=None if node else q,z=node['tag'] if node else None): return False
            self.jobs[k]=(q,w['tag'],t); blocks.append((q,r,r))
            if addon: blocks.append((pad(q),1,1))
            return True

        for z,(b,s) in list(self.loads.items()):
            if b not in own or (z in own and t-s>110) or (z not in own and t-s>400 and not bunk): del self.loads[z]
        nb=len(bio)+sum(z not in own for z in self.loads)
        strength=nb+5*len(tanks)+2*len(vik)
        guard=loc(5); ep=min(near+prox,key=lambda e:hd(p(e)),default=None)
        bp=step(home,p(ep),4.8) if ep else loc(4.8)
        if not bases: build(18,318,400,home,rg=9)
        if not dep: build(19,319,100,(33,138) if nw else (111,22) if se else loc(0,5))
        if ready(dep) and not rax: build(21,321,150,(26.5,130.5) if nw else (116.5,29.5) if se else loc(1,-5))
        pending=sum(u['build']<1 for u in dep)+int(19 in self.jobs)
        if dep and rax and o['food_cap']<200 and free+8*pending<=max(4,min(15,2*len(rax)+2*len(fac)+len(rb)+2*len(port))):
            build(19,319,100,loc(0,7),rg=13)
        for u in ready(a[19]): send(556,u,wait=110)
        if ready(rax) and not bunk and (danger or t>=1700): build(24,324,100,bp)
        if rax and (len(refs)<(1 if not fac else min(4,len(rb)*2)) and len(ws)>=(13 if not refs else 17+4*max(0,len(refs)-1))) and (not danger or nb>=3 or bunk) and g<425:
            for u in sorted(gey,key=lambda u:hd(p(u))):
                if hd(p(u))>11: break
                if all(d(p(u),p(r))>2 for r in refs) and build(20,320,75,home,node=u): break
        if len(rax)<2 and rax and (refs or danger or t>2350) and (not danger or nb>=2 or not ready(rax)):
            if g<98 or danger or fac: build(21,321,150,loc(-1,7),rg=11)
        if ready(rax) and len(fac)<(2 if len(rb)>=2 and strength>=37 else 1) and (not danger or nb>=4 or bunk):
            build(27,328,150,loc(-4,-8),100,11)
        for u in ready(fac):
            ad=own.get(u.get('addon'))
            if not ord1(u):
                if not ad: buy(454,u,50,25,wait=170)
                elif ad['build']>=1 and ad['type']==39: buy(591,u,150,125,3)
        if t%64<16:
            for u in bases+bunk+dep+rax+refs+fac+port+tanks:
                z=u['tag']; q=p(u); k=u['type']; pool=workers()
                if not pool: break
                if u['build']<1:
                    active=any(d(q,b)<1 for b,_,_ in self.jobs.values()) or any((ord1(w) in BUILD and d(q,p(w))<5) or (ord1(w)==1 and self.last.get(w['tag'],(None,0))[0]==(1,None,z)) for w in ws)
                    if not active: send(1,min(pool,key=lambda w:d(p(w),q)),z=z,wait=170)
                else:
                    hp={18:1500,132:1500,130:1500,24:400,32:175,33:175,19:400,47:400}.get(k,0)
                    if m<8 or u['health']>=hp-17: continue
                    hits=sum(d(q,p(e))<8 for e in near+rush); n=min(5,2+hits) if hits and k in BASE|{24} else 1
                    active=sum(ord1(w) in {316,3685} and self.last.get(w['tag'],(None,0))[0]==(316,None,z) for w in ws)
                    pool=sorted((w for w in pool if w['health']>22 and d(q,p(w))<11),key=lambda w:d(q,p(w)))
                    send(316,pool[:max(0,n-active)],z=z,wait=108)

        if t>=self.site_time:
            self.site_time=t+240; pts=set(self.fields); self.sites=[]
            while pts:
                todo=[min(pts)]; pts.remove(todo[0]); blob=[]
                while todo:
                    q=todo.pop(); blob.append(q); close={f for f in pts if d(q,f)<4.5}; pts-=close; todo.extend(sorted(close))
                if len(blob)>=5: self.sites.append((avg(blob),blob))
        expand=(0<len(rb)==len(bases)<3 and 18 not in self.jobs and t-self.hot>240 and len(ws)>=18*len(rb) and strength>=14*len(rb))
        sites=[(c,fs) for c,fs in self.sites if 12<hd(c)<43 and not any(d(c,p(e))<14 for e in hostile+ground)] if expand else []
        if sites and m>=400 and ws:
            opts=[]
            for c,fs in sites:
                gs=[q for q in self.vents if d(c,q)<12]
                for i in range(-8,9):
                    for j in range(-8,9):
                        q=(int(c[0])+i+.5,int(c[1])+j+.5)
                        ds=[d(q,f) for f in fs]; rs=[d(q,f) for f in gs]
                        if not (5.05<=min(ds) and max(ds)<10.5 and min(rs,default=6)>=5 and hd(q)>10.5 and space(q,2.5) and self.bad.get((18,q),0)<=t): continue
                        opts.append((.44*hd(q)+sum((h-6.8)**2 for h in ds)/len(ds)+.18*sum((h-7)**2 for h in rs),q))
            if opts: build(18,318,400,min(opts)[1],rg=0)
        for u in rb:
            if u['type']==18 and not ord1(u) and ready(rax) and (nb>=3 or not danger and len(ws)>=16) and (bunk or nb>=6):
                buy(1516,u,150,wait=156)
        air=[e for e in hostile if e['type'] in AIR and e['type']!=85]
        heavy=sum(e['type'] in {4,57,78,79,80,112,114,496} for e in hostile)
        if ready(fac) and not port and (nb>=13 or (air and nb>=7)):
            build(28,329,150,loc(-5,8),100,11)
        for u in ready(port):
            if ord1(u): continue
            if len(vik)<min(8,2*heavy+int(any(e['type'] in FLY for e in buildings))): buy(624,u,150,75,2)
            elif len(med)<min(6,max(2,nb//8)): buy(620,u,100,100,2)
        rmax=min(8,1+3*max(1,len(rb)))
        if 2<=len(rax)<rmax and nb>=5 and (m>=310 or len(rb)>1 and m>=190) and (not sites or m>=570):
            build(21,321,150,loc(1,8),rg=15)
        if nb>=12 and not a[22] and m>=220: build(22,322,125,loc(-6),rg=9)
        if ready(a[22]) and (air or any(e['type'] in {76,500,503} for e in en)):
            for b in rb:
                if any(d(p(b),p(u))<8 for u in a[23]): continue
                build(23,323,100,step(p(b),min(ore,key=lambda u:d(p(b),p(u))) and p(min(ore,key=lambda u:d(p(b),p(u)))) if ore else far,4),rg=5)
                break
        for ab,k,c in ((730,37,100),(652,22,100),(731,37,100),(656,22,100)):
            if ab in self.up or nb<10 or not tanks and g<160: continue
            u=next((u for u in ready(a[k]) if not ord1(u) and u['tag'] not in used),None)
            if u and buy(ab,u,c,c): self.up[ab]=t
        reserve=0
        if not danger:
            if not fac and 27 not in self.jobs and g>=85 and ready(rax): reserve=120
            if sites and 18 not in self.jobs and strength>=19: reserve=max(reserve,145)
            if not a[132] and len(ws)>=17 and nb>=4 and any(not ord1(b) for b in a[18]): reserve=max(reserve,100)
            if len(rax)==1 and 21 not in self.jobs and refs and nb>=4: reserve=max(reserve,95)
        if ready(a[39]) and g>=110 and not tanks and nb>=7 and not any(ord1(u)==591 for u in fac): reserve=max(100,reserve)
        n=len(ws)+sum(ord1(u)==524 for u in rb)
        for u in rb:
            if ord1(u) or n>=min(62,18*len(rb)+3*len(refs)): continue
            opening=(not dep and 19 not in self.jobs or not rax and 21 not in self.jobs) and t>0
            if not opening and (not danger or n<15 or nb>=6) and m>=50+(reserve if n>=16 else 0) and buy(524,u,50,s=1): n+=1
        for u in ready(rax):
            od=u.get('orders') or []; ad=own.get(u.get('addon'))
            if ad and ad['build']<1 or od and not (ad and ad['type']==38 and len(od)<2): continue
            if m<50+reserve and nb>=3: continue
            if not od and not ad and not danger and nb>=8:
                if not a[37] and not any(ord1(r)==421 for r in rax) and buy(421,u,50,25,wait=180): continue
                if len(a[38])<4 and (len(rb)>1 or m>=250) and g>=90 and buy(422,u,50,50,wait=180): continue
            if ad and ad['type']==37 and nb>=9 and len(a[51])*4<len(a[48]) and g>=65 and not heavy and buy(563,u,100,25,2): continue
            buy(560,u,50,s=1,queue=bool(od))

        for r in ready(refs):
            z=r['tag']; num=sum(v==z for v in self.gas.values()); want=3 if len(ws)>=15 else 2
            if g>=520: want=1
            if num>want and ore:
                for w in ws:
                    if self.gas.get(w['tag'])==z and send(295,w,z=min(ore,key=lambda f:d(p(w),p(f)))['tag']):
                        del self.gas[w['tag']]; num-=1
                        if num<=want: break
            pool=sorted(workers(),key=lambda w:d(p(w),p(r)))
            for w in pool[:max(0,want-num)]:
                if send(295,w,z=z): self.gas[w['tag']]=z
        for w in ws+a[268]:
            z=w['tag']; q=p(w); k=w['type']
            if k==45 and ore and w['health']<=25 and z not in busy and any(d(q,p(e))<3.6 for e in near+rush):
                pool=[f for f in ore if hd(p(f))<13]
                if pool:
                    f=max(pool,key=lambda f:min(9,min((d(p(f),p(e)) for e in near+rush),default=9))-.45*d(q,p(f)))
                    if send(295,w,z=f['tag'],wait=44): self.gas.pop(z,None)
            if ord1(w) or z in busy or z in used: continue
            if z in self.gas: send(295,w,z=self.gas[z],wait=80); continue
            if ore:
                b=min(rb,key=lambda b:d(q,p(b))+9*int(b.get('ideal',0)>0 and b.get('assigned',0)>=b['ideal']),default=None)
                ctr=p(b) if b else q
                ps=sorted(ore,key=lambda f:d(ctr,p(f))+.4*d(q,p(f)))[:(5 if k==45 else 1)]
                send(295 if k==45 else 166,w,z=ps[(z>>18)%len(ps)]['tag'],wait=64)
        if len(rb)>1 and t%128<16 and not danger and ore:
            full=[b for b in rb if b.get('ideal',0)>0 and b.get('assigned',0)>b['ideal']+1]
            short=[b for b in rb if b.get('assigned',0)+2<b.get('ideal',0)]
            if full and short:
                pool=[w for w in workers() if d(p(w),p(full[0]))<10 and self.last.get(w['tag'],(None,-9999))[1]<t-350]
                ps=[f for f in ore if d(p(short[0]),p(f))<10]
                if ps: send(295,pool[:2],z=min(ps,key=lambda f:d(p(short[0]),p(f)))['tag'],wait=280)
        blind=next((u for u in ws+bio+tanks if self.hp.get(u['tag'],u['health'])-u['health']>=12 and not any(d(p(u),p(e))<12 for e in hostile+rush)),None)
        cloak=next((e for e in en if e['type'] in {76,118,500,503,912} and any(d(p(e),p(u))<13 for u in ws+bio+tanks)),None)
        self.hp={u['tag']:u['health'] for u in ws+bio+tanks}
        for b in ready(a[132]):
            energy=b.get('energy',0)
            if energy>=50 and (blind or cloak) and t-self.scan>205:
                if send(399,b,q=p(cloak or blind)): self.scan=t
            elif energy>=(50 if t<5300 else 95):
                ps=[f for f in ore if d(p(b),p(f))<11]
                if ps: send(171,b,z=max(ps,key=lambda f:f['mineral_contents'])['tag'],wait=60)

        if strength>=23 or len(tanks)>=2 and strength>=19 or t>7400 and strength>=15: self.push=True
        if strength<9 and bases: self.push=False
        attack=(self.push and not any(hd(p(e))<12 for e in near+rush)) or not bases
        for b in ready(bunk):
            bz=b['tag']; loaded=[z for z,(bb,_) in self.loads.items() if bb==bz]
            if attack or b['health']<65:
                if loaded and send(408,b,wait=104):
                    for z in loaded: del self.loads[z]
            else:
                pool=sorted((u for u in a[48] if u['tag'] not in self.loads and d(p(u),p(b))<10),key=lambda u:d(p(u),p(b)))
                for u in pool[:max(0,4-len(loaded))]:
                    if send(1,u,z=bz,wait=95): self.loads[u['tag']]=(bz,t)
        if bunk: guard=step(p(bunk[0]),home,2)
        if near or len(rush)>=3:
            e=min(near+rush,key=lambda e:hd(p(e)))
            if hd(p(e))<10 or d(guard,p(e))>13: guard=p(e)
        main=bio+tanks+vik
        for e in buildings: self.mem[e['tag']]=(p(e),e['type'],t)
        for z,(q,k,s) in list(self.mem.items()):
            if z not in seen and (any(d(q,p(u))<5 for u in main+med) or k in FLY and t-s>650): del self.mem[z]
        body=bio+tanks or vik; origin=avg([p(u) for u in body]) if body else home
        focus=min(ground,key=lambda e:d(origin,p(e))+8*(e['type'] in {20,61,88,1943,1994,1995})-4*(e['type'] in BASE|{59,60,66,86,98,100,101,1910}),default=None)
        remembered=[q for q,k,_ in self.mem.values() if k not in FLY]
        goal=p(focus) if focus else min(remembered,key=lambda q:d(origin,q),default=None)
        if goal is None and attack:
            if self.route:
                q,s=self.route
                if any(d(p(u),q)<6 for u in main+med) or t-s>830: self.vis[q]=t; self.route=None
            if not self.route:
                pts=[far]+[c for c,_ in self.sites if d(c,home)>12]+[(x+.5,y+.5) for x in range(int(x0)+5,int(x1)-3,13) for y in range(int(y0)+5,int(y1)-3,13) if d(home,(x,y))>10]
                q=min(pts,key=lambda q:.65*d(origin,q)+.08*d(far,q)-85*(q==far and q not in self.vis)+.10*max(0,4900-t+self.vis.get(q,-99999)))
                self.route=(q,t)
            goal=self.route[0]
        elif not attack or goal is not None: self.route=None
        if goal is None: goal=far
        if not attack and not danger and nb>=7 and t>2600 and not any(12<hd(c)<43 for c,_ in self.sites) and a[48]:
            u=max(a[48],key=lambda u:u['tag'])
            if u['tag'] not in self.loads and t%192<16:
                for length,side in ((25,0),(24,11),(24,-11)):
                    scout=loc(length,side)
                    if t-self.vis.get(scout,-99999)>700:
                        if send(23,u,q=scout): self.vis[scout]=t; self.scout=(u['tag'],t+180)
                        break
        groups=defaultdict(list)
        for u in bio+a[34]:
            z=u['tag']; q=p(u); k=u['type']; marine=k==48
            if z in self.loads or (not danger and not attack and getattr(self,'scout',(None,0))[0]==z and t<self.scout[1]): continue
            reach=5.9 if marine else 6.8 if k==51 else 6.7
            close=[(e,d(q,p(e))) for e in hostile+rush if marine or e['type'] not in AIR]
            bane=min(((h,e) for e,h in close if e['type']==9 and h<2.7),key=lambda z:z[0],default=None)
            if marine and bane:
                if send(16,u,q=step(q,p(bane[1]),-2.7),pulse=28): continue
            close=[(e,h) for e,h in close if h<=reach]
            if close:
                e,h=min(close,key=lambda z:.53*z[1]+.025*z[0]['health']-3*(z[0]['type'] in {9,688,503}));
                if k in {48,51} and med and t-self.up.get(730,t)>2300 and len(close)>=3 and u['health']>(36 if marine else 94):
                    stamp=self.up.get(z,-9999)
                    if t-stamp>245 and send(380 if marine else 253,u): self.up[z]=t; continue
                groups[None,e['tag']].append(u)
            elif attack and focus and d(q,goal)<reach+1.1: groups[None,focus['tag']].append(u)
            else: groups[goal if attack else guard,None].append(u)
        for (q,z),us in groups.items(): send(23,us,q=q,z=z,wait=73 if z else 116,pulse=30)
        for u in tanks:
            q=p(u); dest=goal if attack else step(guard,home,2.8)
            opts=[(e,d(q,p(e))) for e in hostile+(ground if attack else []) if e['type'] not in AIR and (e['type'] not in STRUCT or e['type'] in DEF or attack)]
            targets=[(e,h) for e,h in opts if 2.15<h<13.25]
            if u['type']==33:
                if targets or not attack and d(q,dest)<3: send(388,u,wait=92,pulse=30)
                else: send(23,u,q=dest,wait=110)
            elif targets:
                e,h=min(targets,key=lambda z:.26*z[1]+.009*z[0]['health']-2.5*(z[0]['type'] in {9,688,503,66,98})); send(23,u,z=e['tag'],wait=95,pulse=43)
            elif (attack or d(q,dest)>7) and t-self.last.get(u['tag'],(None,-9999))[1]>100: send(390,u,wait=120)
        for u in med:
            if bio:
                q=p(u); nearest=min(bio,key=lambda f:d(p(f),q))
                hurt=min((f for f in bio if f['health']<(44 if f['type']==48 else 123) and d(p(f),q)<6.5),key=lambda f:f['health'],default=None)
                if hurt and u.get('energy',0)>=4: send(386,u,z=hurt['tag'],wait=86,pulse=32)
                elif d(q,p(nearest))>4: send(16,u,q=p(nearest),wait=90,pulse=42)
        for u in a[35]:
            e=min(air+[e for e in hostile if e['type']==4]+[e for e in buildings if e['type'] in FLY],key=lambda e:d(p(u),p(e)),default=None)
            if e: send(23,u,z=e['tag'],wait=100,pulse=42)
            elif attack and focus and d(p(u),goal)<8: send(403,u,wait=130)
            else: send(16,u,q=goal if attack else guard,wait=110,pulse=42)
        if air or attack and not focus: send(405,a[34],wait=130,pulse=40)
        if t%256<16:
            self.last={z:s for z,s in self.last.items() if z in own or z in self.loads}; self.bad={k:s for k,s in self.bad.items() if s>t}
        return out
