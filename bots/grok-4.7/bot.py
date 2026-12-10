import math

MINERALS={146,147,341,483,665,666,795,796,884,885,886,1995,1996,1997}
GEYSERS={342,343,344,608,879,880}
BASES={18,36,59,86,100,101,130,132,133}
COMBAT={4,9,32,33,48,49,51,52,53,73,74,75,76,77,78,79,80,83,105,107,109,110,111,126,141,311,495,498,500,501,502,688,691,693,733,911}
GROUND={9,32,33,48,49,51,52,53,73,74,75,83,105,107,109,110,126,141,311,498,502,688,691,911}
AIRU={34,35,54,55,78,79,80,108,111,112,114,494,495,689,733}
STRUCTS={18,19,20,21,22,23,24,27,28,29,30,36,37,38,39,40,41,42,47,59,60,61,62,63,64,65,66,67,68,69,70,71,72,86,88,89,90,91,92,93,94,95,96,97,98,99,100,101,130,132,133,142,1910,1942}
FOOT={18:5,36:5,130:5,132:5,19:2,47:2,20:3,1942:3,21:3,22:3,23:2,24:3,27:3,28:3,29:3,37:2,38:2,39:2,40:2,41:2,42:2,59:2,61:3,62:3,66:2,71:3,72:3,86:5,88:3,89:3,90:3,91:3,92:3,93:3,94:3,95:3,96:3,97:3,98:2,99:2,100:5,101:5,1910:2}
HP={24:400,21:1000,19:400,47:400,18:1500,132:1500,130:1500,20:450,1942:450,27:1250,28:1300,22:850,23:250,36:1500}
COST={'depot':(100,0,319,2),'rax':(150,0,321,3),'bunker':(100,0,324,3),'fac':(150,100,328,3),'star':(150,100,329,3),'ebay':(125,0,322,3),'turret':(100,0,323,2),'cc':(400,0,318,5)}
TYPES={'depot':(19,47),'rax':(21,),'bunker':(24,),'gas':(20,1942),'fac':(27,),'star':(28,),'ebay':(22,),'turret':(23,),'cc':(18,36,130,132)}

def dist(a,b):
    return math.hypot(a[0]-b[0],a[1]-b[1])

def grid(x,y,odd):
    if odd:
        return (math.floor(x)+0.5, math.floor(y)+0.5)
    return (math.floor(x+0.5), math.floor(y+0.5))

def ords(u):
    o=u.get('orders') or []
    if isinstance(o,int):
        return [o]
    out=[]
    for x in o:
        if isinstance(x,int):
            out.append(x)
        elif isinstance(x,dict):
            try: out.append(int(x.get('ability') or 0))
            except Exception: pass
    return out

class BotAI:
    def __init__(self):
        self.ok=False
        self.loop=0
        self.mins=0
        self.gas=0
        self.food=0
        self.cap=0
        self.bounds=(0.0,0.0,200.0,200.0)
        self.home=(0.0,0.0)
        self.front=(1.0,0.0)
        self.side=(0.0,1.0)
        self.starts=[]
        self.cmds=[]
        self.used=set()
        self.own=set()
        self.seen=set()
        self.by={}
        self.ty={}
        self.scvs=[]; self.marines=[]; self.tanks=[]; self.hells=[]
        self.viks=[]; self.meds=[]; self.ccs=[]; self.rax=[]; self.facs=[]
        self.stars=[]; self.bunks=[]; self.orbs=[]; self.ebays=[]
        self.minsu=[]; self.geys=[]; self.enemy=[]
        self.pend=[]; self.bad={}; self.badgas=set(); self.mem={}
        self.cd={}; self.scout=None; self.si=0; self.sdead=0
        self.race=''; self.roach=False; self.air=False; self.pressure_until=0
        self.ling_peak=0; self.enemy_main=None; self.empty=set(); self.push=False
        self.loaded=set(); self.guard=set()

    def on_step(self, observation):
        self.cmds=[]; self.used=set(); self.guard=set()
        try:
            self.step(observation)
        except Exception:
            pass
        return self.clean()[:48]

    def clean(self):
        out=[]
        for c in self.cmds:
            if not isinstance(c,dict):
                continue
            try: ab=int(c.get('ability'))
            except Exception: continue
            units=[]
            for t in c.get('units') or []:
                try: t=int(t)
                except Exception: continue
                if t in self.own and t not in units:
                    units.append(t)
            if not units or ('point' in c and 'target' in c):
                continue
            nc={'ability':ab,'units':units[:80],'queue':False}
            if 'point' in c:
                try: x,y=float(c['point'][0]),float(c['point'][1])
                except Exception: continue
                if not (math.isfinite(x) and math.isfinite(y)):
                    continue
                nc['point']=[round(x,2),round(y,2)]
            elif 'target' in c:
                try: tg=int(c['target'])
                except Exception: continue
                if tg not in self.seen:
                    continue
                nc['target']=tg
            out.append(nc)
        return out

    def step(self, obs):
        self.read(obs)
        if not self.ok:
            return
        self.intel()
        self.sync()
        threat=self.local(20)
        self.repair(bool(threat))
        self.bunker_ctrl(bool(threat) or self.ling_peak>=6)
        if threat:
            self.army(threat)
            self.produce()
            self.construct()
            self.workers(threat)
        else:
            self.produce()
            self.construct()
            self.army([])
            self.workers([])
        self.morphs()
        self.scout_step()
        self.mine()

    def cmd(self, ab, tags, point=None, target=None, clamp=True):
        if point is not None and target is not None:
            return False
        good=[]
        for t in tags:
            try: t=int(t)
            except Exception: continue
            if t in self.own and t not in self.used and t not in good:
                good.append(t)
        if not good or len(self.cmds)>=46:
            return False
        c={'ability':int(ab),'units':good[:60],'queue':False}
        if point is not None:
            try: x,y=float(point[0]),float(point[1])
            except Exception: return False
            if not (math.isfinite(x) and math.isfinite(y)):
                return False
            x1,y1,x2,y2=self.bounds
            if clamp:
                x=min(max(x,x1+1.0),x2-2.0)
                y=min(max(y,y1+1.0),y2-2.0)
            elif not (x1+1<x<x2-2 and y1+1<y<y2-2):
                return False
            c['point']=[round(x,2),round(y,2)]
        elif target is not None:
            try: tg=int(target)
            except Exception: return False
            if tg not in self.seen:
                return False
            c['target']=tg
        self.cmds.append(c)
        self.used.update(c['units'])
        return True

    def read(self, obs):
        self.loop=int(obs.get('game_loop') or 0)
        self.mins=int(obs.get('minerals') or 0)
        self.gas=int(obs.get('vespene') or 0)
        self.food=int(obs.get('food_used') or 0)
        self.cap=int(obs.get('food_cap') or 0)
        self.own,self.seen,self.by,self.ty=set(),set(),{},{}
        self.scvs,self.marines,self.tanks,self.hells=[],[],[],[]
        self.viks,self.meds,self.ccs,self.rax=[],[],[],[]
        self.facs,self.stars,self.bunks,self.orbs,self.ebays=[],[],[],[],[]
        self.minsu,self.geys,self.enemy=[],[],[]
        for u in obs.get('units') or []:
            if u.get('tag') is None or u.get('x') is None:
                continue
            try:
                tag=int(u['tag']); typ=int(u.get('type') or 0)
            except Exception:
                continue
            self.seen.add(tag)
            al=u.get('alliance')
            if al=='Self':
                self.own.add(tag); self.by[tag]=u; self.ty[tag]=typ
                if typ==45: self.scvs.append(u)
                elif typ==48: self.marines.append(u)
                elif typ in (32,33): self.tanks.append(u)
                elif typ==53: self.hells.append(u)
                elif typ in (34,35): self.viks.append(u)
                elif typ==54: self.meds.append(u)
                elif typ in (18,36,130,132):
                    self.ccs.append(u)
                    if typ==132: self.orbs.append(u)
                elif typ==21: self.rax.append(u)
                elif typ==27: self.facs.append(u)
                elif typ==28: self.stars.append(u)
                elif typ==24: self.bunks.append(u)
                elif typ==22: self.ebays.append(u)
            elif al=='Enemy':
                self.enemy.append(u)
            elif al=='Neutral':
                if typ in MINERALS and (u.get('mineral_contents') or 0)>0:
                    self.minsu.append(u)
                vc=u.get('vespene_contents')
                if typ in GEYSERS or (vc is not None and vc>0 and typ not in MINERALS):
                    self.geys.append(u)
        if not self.ok and self.ccs:
            self.setup(obs)

    def setup(self, obs):
        self.home=self.pos(self.ccs[0])
        b=obs.get('bounds') or [0,0,200,200]
        self.bounds=(float(b[0]),float(b[1]),float(b[2]),float(b[3]))
        ss=[]
        for s in obs.get('starts') or []:
            try: p=(float(s[0]),float(s[1]))
            except Exception: continue
            if dist(p,self.home)>20:
                ss.append(p)
        ss.sort(key=lambda p: dist(p,self.home))
        self.starts=ss
        if ss:
            dx,dy=ss[0][0]-self.home[0], ss[0][1]-self.home[1]
        else:
            dx,dy=1.0,0.0
        L=math.hypot(dx,dy) or 1.0
        self.front=(dx/L,dy/L)
        self.side=(-self.front[1], self.front[0])
        self.ok=True

    def pos(self,u):
        return (float(u['x']), float(u['y']))

    def sec(self):
        return self.loop/22.4

    def dcc(self,p):
        pts=[self.pos(c) for c in self.ccs] or [self.home]
        for q in self.pend:
            if q['k']=='cc':
                pts.append((q['x'],q['y']))
        return min(dist(p,x) for x in pts)

    def intel(self):
        self.mem={k:v for k,v in self.mem.items() if self.loop-v[3]<7000}
        lings=0
        for e in self.enemy:
            try:
                typ=int(e.get('type') or 0); p=self.pos(e); et=int(e['tag'])
            except Exception:
                continue
            if typ in (104,105,106,86,89,110,97): self.race='z'
            elif typ==84: self.race='p'
            elif typ==45 and not self.race: self.race='t'
            if typ in (110,97,688): self.roach=True
            if typ in AIRU or typ in (67,80):
                self.air=True
            if typ==105:
                lings+=1
            if typ in GROUND and self.dcc(p)<24:
                self.pressure_until=max(self.pressure_until, self.loop+700)
            if typ in STRUCTS:
                self.mem[et]=(p[0],p[1],typ,self.loop)
                if typ in BASES:
                    self.enemy_main=(p[0],p[1])
        self.ling_peak=max(self.ling_peak, lings)
        if lings>=6:
            self.pressure_until=max(self.pressure_until, self.loop+500)
        cen=self.centroid()
        if not cen:
            return
        drop=[]
        for k,v in self.mem.items():
            if dist(cen,(v[0],v[1]))<10 and not any(int(e.get('type') or 0) in STRUCTS and dist(self.pos(e),(v[0],v[1]))<6 for e in self.enemy):
                drop.append(k)
        for k in drop:
            self.mem.pop(k,None)
        if self.enemy_main and dist(cen,self.enemy_main)<10 and not any(int(e.get('type') or 0) in BASES and dist(self.pos(e),self.enemy_main)<8 for e in self.enemy):
            self.enemy_main=None

    def pressured(self):
        return self.loop<self.pressure_until or bool(self.local(22)) or bool(self.proxies())

    def ling_fear(self):
        return self.race=='z' and (self.ling_peak>=6 or self.sec()<150)

    def n(self, kind):
        return sum(1 for t in self.own if self.ty.get(t) in TYPES[kind])+sum(1 for p in self.pend if p['k']==kind)

    def ready_n(self, types):
        return sum(1 for t in self.own if self.ty.get(t) in types and (self.by[t].get('build') or 0)>=0.99)

    def supply_left(self):
        inc=sum(1 for p in self.pend if p['k']=='depot')
        inc+=sum(1 for t in self.own if self.ty.get(t) in (19,47) and (self.by[t].get('build') or 0)<0.99)
        return self.cap+inc*8-self.food

    def reserved(self):
        m=sum(p['cm'] for p in self.pend if p['st']=='walk')
        g=sum(p['cg'] for p in self.pend if p['st']=='walk')
        return m,g

    def cash(self, cm, cg):
        rm,rg=self.reserved()
        return self.mins-rm>=cm and self.gas-rg>=cg

    def sync(self):
        keep=[]
        for p in self.pend:
            hit=any(self.ty.get(t) in p['types'] and dist(self.pos(self.by[t]),(p['x'],p['y']))<2.8 for t in self.own)
            if hit:
                continue
            scv=self.by.get(p['tag'])
            if scv is None:
                if self.loop-p['t']<50:
                    keep.append(p)
                else:
                    self.bad[(round(p['x'],1),round(p['y'],1))]=self.loop
                continue
            o=ords(scv)
            sp=self.pos(scv)
            if p['st']=='walk':
                if dist(sp,(p['x'],p['y']))<=3.2 and self.mins>=p['cm'] and self.gas>=p['cg']:
                    ok=False
                    if p['k']=='gas' and p.get('g') in self.seen:
                        ok=self.cmd(320,[p['tag']], target=p['g'])
                    elif p['k']!='gas':
                        ok=self.cmd(p['ab'],[p['tag']], point=(p['x'],p['y']), clamp=False)
                    if ok:
                        p['st']='build'; p['t']=self.loop
                    else:
                        p['miss']=p.get('miss',0)+1
                        if p['miss']>=3:
                            self.bad[(round(p['x'],1),round(p['y'],1))]=self.loop
                            if p.get('g'): self.badgas.add(p['g'])
                            continue
                elif self.loop-p['t']>420:
                    self.bad[(round(p['x'],1),round(p['y'],1))]=self.loop
                    continue
                elif 16 not in o and self.loop>=self.cd.get((p['tag'],'mv'),0):
                    self.cmd(16,[p['tag']], point=(p['x'],p['y']))
                    self.cd[(p['tag'],'mv')]=self.loop+24
                self.used.add(p['tag'])
                keep.append(p)
                continue
            if any(a==p['ab'] or a in (318,319,320,321,322,323,324,328,329) for a in o) or self.loop-p['t']<28:
                self.used.add(p['tag']); keep.append(p); continue
            if dist(sp,(p['x'],p['y']))<=3.6:
                self.bad[(round(p['x'],1),round(p['y'],1))]=self.loop
                if p.get('g'): self.badgas.add(p['g'])
            elif self.loop-p['t']<90:
                p['st']='walk'; keep.append(p); self.used.add(p['tag'])
        self.pend=keep

    def bad_spot(self,x,y):
        t=self.bad.get((round(x,1),round(y,1)))
        return t is not None and self.loop-t<2500

    def place_ok(self,x,y,size,kind):
        if self.bad_spot(x,y):
            return False
        half=size/2.0
        b=self.bounds
        if not (b[0]+half+2<x<b[2]-half-2 and b[1]+half+2<y<b[3]-half-2):
            return False
        if kind=='cc':
            if self.dcc((x,y))<15:
                return False
        elif self.dcc((x,y))>18:
            return False
        for t,u in self.by.items():
            foot=FOOT.get(self.ty.get(t))
            if not foot:
                continue
            hs=foot/2.0
            pad=0.55 if kind in ('depot','bunker') else 0.35
            if abs(x-u['x'])<half+hs+pad and abs(y-u['y'])<half+hs+pad:
                return False
        for p in self.pend:
            if abs(x-p['x'])<half+p['sz']/2+0.4 and abs(y-p['y'])<half+p['sz']/2+0.4:
                return False
        gap=1.7 if kind in ('depot','turret','bunker') else 2.05
        for m in self.minsu:
            if dist((x,y),self.pos(m))<half+gap:
                return False
        for g in self.geys:
            if dist((x,y),self.pos(g))<half+2.4:
                return False
        return True

    def choose(self, kind, near=None):
        odd=COST[kind][3]%2==1
        hx,hy=(near or self.home)
        fx,fy=self.front
        sx,sy=self.side
        if kind=='bunker':
            seeds=[(5,3),(5,-3),(4,4),(4,-4),(6,2),(6,-2),(3,5),(7,1),(7,-1),(5,0),(8,3)]
        elif kind=='depot':
            seeds=[(2,6),(2,-6),(3,5),(3,-5),(1,7),(4,4),(4,-4),(0,6),(5,3),(2,8)]
        elif kind=='turret':
            seeds=[(0,4),(0,-4),(-1,3),(-1,-3),(1,2),(2,-2)]
        else:
            seeds=[(1,8),(1,-8),(0,9),(2,7),(2,-7),(-1,8),(-1,-8),(3,6),(0,-9),(4,5),(-2,7)]
        best,bs=None,1e9
        cands=list(seeds)
        for df in range(-2,12):
            for ds in range(-12,13):
                cands.append((df,ds))
        seen=set()
        for df,ds in cands:
            x,y=grid(hx+fx*df+sx*ds, hy+fy*df+sy*ds, odd)
            key=(round(x,1),round(y,1))
            if key in seen:
                continue
            seen.add(key)
            if not self.place_ok(x,y,COST[kind][3],kind):
                continue
            forward=(x-self.home[0])*fx+(y-self.home[1])*fy
            side=abs((x-self.home[0])*sx+(y-self.home[1])*sy)
            if kind=='bunker':
                sc=abs(forward-5)+side*0.25
            elif kind=='rax':
                sc=abs(side-8)+abs(forward-1)*0.4
            elif kind=='depot':
                sc=abs(side-6)+abs(forward-2)*0.25
            else:
                sc=side*0.2+abs(forward)*0.45
            if sc<bs:
                best,bs=(x,y),sc
            if best and len(seen)>70 and bs<7:
                break
        return best

    def natural(self):
        pts=[self.pos(u) for u in self.minsu]
        used=[False]*len(pts)
        best,bd=None,1e9
        for i,p in enumerate(pts):
            if used[i]:
                continue
            g=[p]; used[i]=True; ch=True
            while ch:
                ch=False
                for j,q in enumerate(pts):
                    if used[j]:
                        continue
                    if min(dist(q,x) for x in g)<8:
                        used[j]=True; g.append(q); ch=True
            if len(g)<4:
                continue
            cx=sum(x[0] for x in g)/len(g); cy=sum(x[1] for x in g)/len(g)
            if dist((cx,cy),self.home)<15:
                continue
            if any(dist((cx,cy),s)<12 for s in self.starts):
                continue
            if any(dist((cx,cy),self.pos(c))<12 for c in self.ccs):
                continue
            if any(dist((cx,cy),(v[0],v[1]))<12 for v in self.mem.values()):
                continue
            spot=None
            vx,vy=self.home[0]-cx, self.home[1]-cy
            L=math.hypot(vx,vy) or 1.0
            for rad in (5.5,4.5,6.5,3.8):
                x,y=grid(cx+vx/L*rad, cy+vy/L*rad, True)
                if self.place_ok(x,y,5,'cc'):
                    spot=(x,y); break
            if not spot:
                continue
            d=dist(spot,self.home)
            if 14<d<bd:
                best,bd=spot,d
        return best

    def pick_scv(self, spot):
        reserved={p['tag'] for p in self.pend}
        best,bd=None,1e9
        for s in self.scvs:
            t=int(s['tag'])
            if t in self.used or t in reserved or t==self.scout:
                continue
            d=dist(self.pos(s),spot)
            if d<bd:
                best,bd=s,d
        return best

    def goals(self):
        g=[]
        nd,nr,nb=self.n('depot'),self.n('rax'),self.n('bunker')
        nf,ns,ne,nt,nc,ng=self.n('fac'),self.n('star'),self.n('ebay'),self.n('turret'),self.n('cc'),self.n('gas')
        crisis=self.pressured() and self.sec()<280
        rax_goal=4 if (self.ling_fear() or self.roach) else 3
        if nd<1 or self.supply_left()<3+self.ready_n((21,)):
            g.append('depot')
        if nr<1:
            g.append('rax')
        if nb<1 and nr>=1:
            g.append('bunker')
        if self.supply_left()<8 and nd<9:
            g.append('depot')
        if nr<rax_goal and not (crisis and nr>=3 and self.mins<180 and nb>=1):
            g.append('rax')
        if (self.ling_fear() or crisis) and nb<2 and nr>=1 and len(self.marines)>=2:
            g.append('bunker')
        if nr<5 and self.sec()>170 and self.mins>280 and self.ling_peak>=8:
            g.append('rax')
        if ng<1 and nr>=2 and len(self.marines)>=5 and not (crisis and self.mins<250) and self.sec()>90:
            g.append('gas')
        if self.want_cc(nc, crisis):
            g.append('cc')
        if self.air and ne<1:
            g.append('ebay')
        if self.air and self.ready_n((22,))>=1 and nt<max(2,nc):
            g.append('turret')
        if self.roach and ng<2 and nr>=2:
            g.append('gas')
        if nf<1 and self.ready_n((20,1942))>=1 and (self.roach or (len(self.marines)>=8 and self.sec()>160)) and not (crisis and self.ling_peak>=8 and len(self.marines)<12):
            g.append('fac')
        if ns<1 and self.ready_n((27,))>=1 and self.air and self.sec()>220:
            g.append('star')
        if self.mins>550 and nr<6 and self.sec()>200:
            g.append('rax')
        if nc<3 and self.mins>650 and self.sec()>340 and len(self.marines)>=14 and not self.local(18):
            g.append('cc')
        out=[]
        for k in g:
            if k not in out:
                out.append(k)
        return out

    def want_cc(self, nc, crisis):
        if nc>=2 or crisis or self.proxies() or self.local(18):
            return False
        if self.ling_peak>=6 and len(self.marines)<12:
            return False
        if self.roach and len(self.tanks)<1 and len(self.marines)<14:
            return False
        if self.sec()<150 and self.ling_peak==0 and len(self.marines)>=4 and self.mins>=400:
            return True
        return self.sec()>190 and len(self.marines)>=10 and self.mins>=350 and self.n('bunker')>=1

    def start(self, kind, spot, geyser=None):
        cm,cg,ab,sz=COST[kind] if kind!='gas' else (75,0,320,3)
        types=TYPES['gas'] if kind=='gas' else TYPES[kind]
        if not self.cash(cm,cg) or self.mins<cm or self.gas<cg:
            return False
        scv=self.pick_scv(spot)
        if not scv:
            return False
        tag=int(scv['tag'])
        close=dist(self.pos(scv),spot)<=2.8
        if close and kind=='gas':
            if geyser not in self.seen or not self.cmd(320,[tag], target=geyser):
                return False
            st='build'
        elif close:
            if not self.cmd(ab,[tag], point=spot, clamp=False):
                self.bad[(round(spot[0],1),round(spot[1],1))]=self.loop
                return False
            st='build'
        else:
            if not self.cmd(16,[tag], point=spot):
                return False
            st='walk'
        self.pend.append({'k':kind,'ab':ab,'x':spot[0],'y':spot[1],'tag':tag,'t':self.loop,'cm':cm,'cg':cg,'sz':sz,'st':st,'g':geyser,'types':types,'miss':0})
        if st=='build':
            self.mins-=cm; self.gas-=cg
        return True

    def free_gas(self):
        taken=[self.pos(self.by[t]) for t in self.own if self.ty.get(t) in (20,1942)]
        taken+=[(p['x'],p['y']) for p in self.pend if p['k']=='gas']
        best,bd=None,1e9
        for g in self.geys:
            try: gt=int(g['tag'])
            except Exception: continue
            if gt in self.badgas or gt not in self.seen:
                continue
            p=self.pos(g)
            if self.dcc(p)>12 or any(dist(p,t)<2.5 for t in taken):
                continue
            d=self.dcc(p)
            if d<bd:
                best,bd=(p,gt),d
        return best

    def construct(self):
        started=0
        for kind in self.goals():
            if started>=1 and kind not in ('depot','bunker'):
                break
            if any(p['k']==kind for p in self.pend) and not (kind=='depot' and self.food+4>=self.cap):
                continue
            if kind=='gas':
                gg=self.free_gas()
                if gg and self.start('gas', gg[0], geyser=gg[1]):
                    started+=1
                continue
            spot=self.natural() if kind=='cc' else self.choose(kind, self.home)
            if not spot:
                continue
            cm,cg=(75,0) if kind=='gas' else (COST[kind][0],COST[kind][1])
            if not self.cash(cm,cg):
                if kind in ('depot','rax','bunker'):
                    break
                continue
            if self.start(kind, spot):
                started+=1
                if kind in ('depot','rax','bunker'):
                    break

    def worker_cap(self):
        bases=max(1,self.ready_n((18,130,132)))
        if len(self.scvs)<12:
            return 16
        if self.pressured() and self.sec()<220 and self.ling_peak>=6:
            return 16
        if self.sec()<140 and self.ling_peak==0:
            return 19
        return min(66, 18*bases+2*self.ready_n((20,1942))+2)

    def produce(self):
        save=0
        if self.n('depot')<1:
            save=100
        elif self.n('rax')<1:
            save=150
        elif self.n('bunker')<1 and self.n('rax')>=1:
            save=100
        elif self.supply_left()<=2:
            save=100
        wcap=self.worker_cap()
        need_scv=len(self.scvs)<wcap and self.food+1<=self.cap and self.cash(50,0)
        if need_scv and (len(self.scvs)<12 or self.mins-save>=50) and not (self.pressured() and len(self.scvs)>=16 and len(self.marines)<6):
            for cc in self.ccs:
                typ=int(cc.get('type') or 0)
                if typ not in (18,132,130) or (cc.get('build') or 0)<0.99:
                    continue
                if 524 in ords(cc) or 1516 in ords(cc):
                    continue
                tag=int(cc['tag'])
                if self.loop<self.cd.get((tag,524),0):
                    continue
                if self.mins>=50 and self.cmd(524,[tag]):
                    self.mins-=50; self.food+=1
                    self.cd[(tag,524)]=self.loop+14
                    break
        for r in self.rax:
            if (r.get('build') or 0)<0.99:
                continue
            tag=int(r['tag'])
            o=ords(r)
            if 560 in o or 563 in o or 421 in o:
                continue
            if self.loop<self.cd.get((tag,'tr'),0):
                continue
            if self.roach and self.gas>=25 and self.mins>=100 and self.food+2<=self.cap and r.get('addon') and self.cmd(563,[tag]):
                self.mins-=100; self.gas-=25; self.food+=2
                self.cd[(tag,'tr')]=self.loop+16
                continue
            if self.mins>=50 and self.food+1<=self.cap and self.cash(50,0) and self.cmd(560,[tag]):
                self.mins-=50; self.food+=1
                self.cd[(tag,'tr')]=self.loop+8
        if self.roach and self.ready_n((21,))>=2 and self.gas>=25 and self.loop>=self.cd.get('lab',0):
            naked=[r for r in self.rax if (r.get('build') or 0)>=0.99 and not r.get('addon') and 421 not in ords(r)]
            if naked and not any(r.get('addon') for r in self.rax):
                tag=int(naked[0]['tag'])
                if tag not in self.used and self.mins>=50 and self.cmd(421,[tag]):
                    self.mins-=50; self.gas-=25
                    self.cd['lab']=self.loop+200
        for f in self.facs:
            if (f.get('build') or 0)<0.99 or ords(f):
                continue
            tag=int(f['tag'])
            if self.loop<self.cd.get((tag,'tr'),0):
                continue
            if not self.roach and self.ling_peak>=4 and len(self.hells)<4 and self.mins>=100 and self.food+2<=self.cap and self.cmd(595,[tag]):
                self.mins-=100; self.food+=2
                self.cd[(tag,'tr')]=self.loop+18
                continue
            if self.gas>=125 and self.mins>=150 and self.food+3<=self.cap and len(self.tanks)<6 and self.cmd(591,[tag]):
                self.mins-=150; self.gas-=125; self.food+=3
                self.cd[(tag,'tr')]=self.loop+22
        for s in self.stars:
            if (s.get('build') or 0)<0.99 or ords(s):
                continue
            tag=int(s['tag'])
            if self.loop<self.cd.get((tag,'tr'),0):
                continue
            if self.air and len(self.viks)<4 and self.mins>=150 and self.gas>=75 and self.food+2<=self.cap and self.cmd(624,[tag]):
                self.mins-=150; self.gas-=75; self.food+=2
                self.cd[(tag,'tr')]=self.loop+22
        if self.loop>=self.cd.get('rally',0):
            pt=self.rally_point()
            ids=[int(r['tag']) for r in self.rax+self.facs+self.stars if (r.get('build') or 0)>=0.99 and int(r['tag']) not in self.used]
            if ids and self.cmd(195, ids, point=pt):
                self.cd['rally']=self.loop+120

    def morphs(self):
        enemies=self.local(20) or self.proxies()
        if not enemies and self.ready_n((21,))>=1 and self.sec()>170 and not (self.pressured() and len(self.marines)<10):
            for cc in self.ccs:
                if int(cc.get('type') or 0)!=18 or (cc.get('build') or 0)<0.99:
                    continue
                if 1516 in ords(cc) or 524 in ords(cc):
                    continue
                tag=int(cc['tag'])
                if self.loop<self.cd.get((tag,'orb'),0):
                    continue
                if self.mins>=150 and self.cash(150,0) and self.n('bunker')>=1 and len(self.marines)>=6 and self.cmd(1516,[tag]):
                    self.mins-=150
                    self.cd[(tag,'orb')]=self.loop+280
                    break
        home_m=[m for m in self.minsu if dist(self.pos(m),self.home)<12]
        for oc in self.orbs:
            if (oc.get('energy') or 0)<50 or ords(oc):
                continue
            tag=int(oc['tag'])
            if self.loop<self.cd.get((tag,'mule'),0):
                continue
            if self.push and self.enemy_main and (oc.get('energy') or 0)>=50 and self.loop>=self.cd.get('scan',0):
                if self.cmd(399,[tag], point=self.enemy_main):
                    self.cd['scan']=self.loop+180
                    self.cd[(tag,'mule')]=self.loop+16
                    continue
            if not self.enemy_main and not self.mem and self.starts and (oc.get('energy') or 0)>=75 and self.loop>=self.cd.get('scan',0):
                pt=self.starts[self.si%len(self.starts)]
                self.si+=1
                if self.cmd(399,[tag], point=pt):
                    self.cd['scan']=self.loop+220
                    self.cd[(tag,'mule')]=self.loop+16
                    continue
            if not home_m:
                continue
            m=max(home_m, key=lambda u: u.get('mineral_contents') or 0)
            if self.cmd(171,[tag], point=self.pos(m)):
                self.cd[(tag,'mule')]=self.loop+28

    def proxies(self):
        return [e for e in self.enemy if int(e.get('type') or 0) in STRUCTS and self.dcc(self.pos(e))<28]

    def local(self, radius):
        return [e for e in self.enemy if int(e.get('type') or 0) in COMBAT and self.dcc(self.pos(e))<radius]

    def defense_point(self):
        bs=[b for b in self.bunks if (b.get('build') or 0)>=0.99]
        if bs:
            b=min(bs, key=lambda u: dist(self.pos(u),self.home))
            return self.pos(b)
        fx,fy=self.front
        return (self.home[0]+fx*4.0, self.home[1]+fy*4.0)

    def rally_point(self):
        if self.push and self.centroid() and self.ling_peak<6:
            return self.centroid()
        return self.defense_point()

    def centroid(self):
        army=[u for u in self.marines+self.hells+[u for u in self.tanks if int(u.get('type') or 0)==32] if int(u['tag']) not in self.guard]
        if not army:
            army=self.marines
        if not army:
            return None
        return (sum(float(u['x']) for u in army)/len(army), sum(float(u['y']) for u in army)/len(army))

    def power(self, units=None):
        if units is None:
            return len(self.marines)+3*len(self.hells)+5*len(self.tanks)+2*len(self.meds)
        return len(units)+3*sum(1 for u in units if int(u.get('type') or 0)==53)+5*sum(1 for u in units if int(u.get('type') or 0) in (32,33))

    def epower(self, units):
        s=0
        for e in units:
            t=int(e.get('type') or 0)
            if t==105: s+=1.15
            elif t==9: s+=2.4
            elif t in (110,688): s+=3.2
            elif t in (107,109,126,51,83): s+=3
            elif t in COMBAT: s+=2
        return s

    def known_goal(self):
        cen=self.centroid() or self.home
        vis=[e for e in self.enemy if int(e.get('type') or 0) in STRUCTS]
        if vis:
            e=min(vis, key=lambda u: (0 if int(u.get('type') or 0) in BASES else 1, dist(self.pos(u),cen)))
            return (self.pos(e), int(e['tag']))
        if self.enemy_main:
            return (self.enemy_main, None)
        fresh=[v for v in self.mem.values() if self.loop-v[3]<5000]
        if fresh:
            fresh.sort(key=lambda v: (0 if v[2] in BASES else 1, dist((v[0],v[1]),cen)))
            return ((fresh[0][0], fresh[0][1]), None)
        unchecked=[s for i,s in enumerate(self.starts) if i not in self.empty]
        if unchecked and self.sdead>=1 and self.sec()>210:
            return (unchecked[0], None)
        return None

    def should_push(self, foes):
        if foes or self.proxies() or self.loop<self.pressure_until-200:
            return False
        if not self.known_goal():
            return False
        mar=len([m for m in self.marines if int(m['tag']) not in self.guard])
        if self.ling_peak>=8:
            return mar>=12 and self.n('bunker')>=1 and not self.local(26)
        if self.roach:
            return len(self.tanks)>=2 or mar>=18
        if mar>=10 and self.power()>=10:
            return True
        if self.sec()>300 and mar>=8:
            return True
        return False

    def army(self, foes):
        proxies=self.proxies()
        bio=[u for u in self.marines+self.hells if int(u['tag']) not in self.guard and int(u['tag']) not in self.used]
        self.push=self.should_push(foes) and not proxies
        banes=[e for e in foes if int(e.get('type') or 0)==9]
        if banes and self.centroid() and dist(self.pos(banes[0]), self.centroid())<5:
            self.kite_from(bio, banes[0])
        elif proxies:
            e=min(proxies, key=lambda u: ((u.get('build') or 1), self.dcc(self.pos(u))))
            self.attack_new(bio, int(e['tag']))
        elif foes:
            self.fight_home(foes, bio)
        elif self.push:
            self.offense(bio)
        else:
            self.gather(bio)
        self.tank_logic()
        self.air_ctrl()

    def gather(self, bio):
        pt=self.defense_point()
        self.move_new([u for u in bio if dist(self.pos(u),pt)>4.5], pt)

    def fight_home(self, foes, bio):
        pt=self.defense_point()
        near=self.centroid() or pt
        pool=[e for e in foes if dist(self.pos(e),near)<16] or foes
        e=self.pick_focus(pool, near)
        far=[u for u in bio if dist(self.pos(u),pt)>7 and dist(self.pos(u),self.pos(e))>6]
        self.move_new(far, pt)
        ready=[u for u in bio if u not in far or dist(self.pos(u),self.pos(e))<8]
        if self.epower(foes)>self.power(ready)+8 and self.dcc(self.pos(e))>8:
            self.move_new(ready, pt)
        else:
            self.attack_new(ready, int(e['tag']))

    def pick_focus(self, pool, near):
        def key(u):
            t=int(u.get('type') or 0)
            pr=3
            if t==9: pr=0
            elif t in (98,66,24,89): pr=0
            elif t in (126,110,688): pr=1
            elif t==105: pr=2
            return (pr, u.get('health') or 99, dist(self.pos(u),near))
        return min(pool, key=key)

    def offense(self, bio):
        cen=self.centroid() or self.home
        close=[e for e in self.enemy if int(e.get('type') or 0) in COMBAT and dist(self.pos(e),cen)<11]
        if close and (self.epower(close)>self.power(bio)+2 or (self.ling_peak>=8 and self.epower(close)>self.power(bio)*0.85)):
            self.push=False
            self.move_new(bio, self.defense_point())
            return
        banes=[e for e in close if int(e.get('type') or 0)==9]
        if banes and dist(cen,self.pos(banes[0]))<4.2:
            self.kite_from(bio, banes[0])
            return
        if close:
            e=self.pick_focus(close, cen)
            self.attack_new(bio, int(e['tag']))
            return
        structs=[e for e in self.enemy if int(e.get('type') or 0) in STRUCTS and dist(self.pos(e),cen)<14]
        if structs:
            e=min(structs, key=lambda u: (0 if int(u.get('type') or 0) in BASES else 1, u.get('health') or 99))
            self.attack_new(bio, int(e['tag']))
            return
        g=self.known_goal()
        if not g:
            self.gather(bio)
            return
        point,tag=g
        blob=[u for u in bio if dist(self.pos(u),cen)<10] or bio
        trail=[u for u in bio if u not in blob]
        self.move_new(trail, cen)
        if tag and tag in self.seen:
            self.attack_new(blob, tag)
        else:
            ids=[int(u['tag']) for u in blob if int(u['tag']) not in self.used]
            if ids:
                self.cmd(23, ids, point=point)

    def kite_from(self, units, enemy):
        cen=self.centroid() or self.home
        dx,dy=cen[0]-enemy['x'], cen[1]-enemy['y']
        L=math.hypot(dx,dy) or 1.0
        self.move_new(units, (cen[0]+dx/L*4.5, cen[1]+dy/L*4.5))

    def move_new(self, units, point):
        ids=[]
        for u in units:
            t=int(u['tag'])
            if t in self.used or t in self.guard:
                continue
            if dist(self.pos(u),point)<=3.6:
                continue
            if 16 in ords(u) and self.loop<self.cd.get((t,'mv'),0):
                self.used.add(t); continue
            ids.append(t)
        if ids and self.cmd(16, ids, point=point):
            for t in ids:
                self.cd[(t,'mv')]=self.loop+20

    def attack_new(self, units, tag):
        if tag not in self.seen:
            return False
        ids=[]
        for u in units:
            t=int(u['tag'])
            if t in self.used or t in self.guard:
                continue
            if 23 in ords(u) and self.loop<self.cd.get((t,'atk'),0):
                self.used.add(t); continue
            ids.append(t)
        if ids and self.cmd(23, ids, target=tag):
            for t in ids:
                self.cd[(t,'atk')]=self.loop+12
            return True
        return False

    def tank_logic(self):
        g=self.known_goal()
        pt=g[0] if self.push and g else self.defense_point()
        for u in self.tanks:
            tag=int(u['tag'])
            if tag in self.used:
                continue
            typ=int(u.get('type') or 0)
            p=self.pos(u)
            foes=[e for e in self.enemy if int(e.get('type') or 0) in COMBAT and dist(self.pos(e),p)<13]
            structs=[e for e in self.enemy if int(e.get('type') or 0) in STRUCTS and dist(self.pos(e),p)<13]
            melee=[e for e in foes if int(e.get('type') or 0) in (9,73,105,126,311) and dist(self.pos(e),p)<3.2]
            if typ==33:
                if melee or (not foes and not structs and dist(p,pt)>9):
                    if self.loop>=self.cd.get((tag,'us'),0) and self.cmd(390,[tag]):
                        self.cd[(tag,'us')]=self.loop+28
            elif (foes or structs) and not melee:
                if self.loop>=self.cd.get((tag,'sg'),0) and self.cmd(388,[tag]):
                    self.cd[(tag,'sg')]=self.loop+28
            elif dist(p,pt)>6 and self.loop>=self.cd.get((tag,'mv'),0):
                if self.cmd(16,[tag], point=pt):
                    self.cd[(tag,'mv')]=self.loop+22

    def air_ctrl(self):
        cen=self.centroid() or self.defense_point()
        air=[e for e in self.enemy if int(e.get('type') or 0) in AIRU and int(e.get('type') or 0)!=106 and (dist(self.pos(e),cen)<12 or self.dcc(self.pos(e))<18)]
        if air and self.viks:
            e=min(air, key=lambda u: u.get('health') or 99)
            self.attack_new([v for v in self.viks if int(v.get('type') or 0)==35], int(e['tag']))
        else:
            self.move_new([v for v in self.viks if dist(self.pos(v),cen)>6], cen)
        hurt=[u for u in self.marines+self.hells if (u.get('health') or 45)<30 and int(u['tag']) in self.seen]
        if hurt and self.meds:
            h=min(hurt, key=lambda u: u.get('health') or 99)
            ht=int(h['tag'])
            for med in self.meds:
                tag=int(med['tag'])
                if tag in self.used or (med.get('energy') or 0)<5:
                    continue
                if dist(self.pos(med),self.pos(h))<8 and self.cmd(386,[tag], target=ht):
                    break
        self.move_new([m for m in self.meds if dist(self.pos(m),cen)>5], cen)

    def bunker_pos_units(self):
        return [b for b in self.bunks if (b.get('build') or 0)>=0.99]

    def bunker_ctrl(self, hot):
        ready=self.bunker_pos_units()
        alive={int(b['tag']) for b in ready}
        self.loaded={t for t in self.loaded if t[0] in alive and t[1] in self.own}
        if not ready:
            return
        keep=self.ling_peak>=6 or self.roach or hot
        if self.push and not hot and not keep and self.loop>=self.cd.get('unload',0):
            ids=[int(b['tag']) for b in ready if int(b['tag']) not in self.used]
            if ids and self.cmd(408, ids):
                self.cd['unload']=self.loop+200
                self.loaded.clear()
            return
        if not hot and not keep:
            return
        b=min(ready, key=lambda u: dist(self.pos(u),self.home))
        bt=int(b['tag'])
        if bt not in self.seen:
            return
        loaded=sum(1 for btag,mt in self.loaded if btag==bt)
        want=4 if (self.ling_peak>=6 or hot) else 2
        marines=sorted([m for m in self.marines if int(m['tag']) not in self.used], key=lambda m: dist(self.pos(m),self.pos(b)))
        if loaded<want and marines and bt not in self.used:
            m=marines[0]
            mt=int(m['tag'])
            if dist(self.pos(m),self.pos(b))>2.6:
                if self.cmd(16,[mt], point=self.pos(b)):
                    self.guard.add(mt)
                return
            if self.cmd(407,[bt], target=mt):
                self.loaded.add((bt,mt))
                self.guard.add(mt)
                self.used.add(mt)
                return
        for m in marines:
            if len(self.guard)>=4:
                break
            if dist(self.pos(m),self.pos(b))<8:
                self.guard.add(int(m['tag']))

    def repair(self, hot):
        if not hot and self.ling_peak<4:
            return
        hurt=[]
        for t,u in self.by.items():
            typ=self.ty.get(t)
            mx=HP.get(typ)
            if not mx:
                continue
            if (u.get('health') or mx)<mx-15 and (u.get('build') or 0)>=0.99:
                hurt.append(u)
        if not hurt:
            return
        hurt.sort(key=lambda u: 0 if int(u.get('type') or 0)==24 else 1)
        pend={p['tag'] for p in self.pend}
        avail=[s for s in self.scvs if int(s['tag']) not in self.used and int(s['tag']) not in pend and int(s['tag'])!=self.scout and (s.get('health') or 0)>=20]
        avail.sort(key=lambda s: dist(self.pos(s),self.pos(hurt[0])))
        n=0
        for s in avail:
            if n>=4:
                break
            tgt=min(hurt, key=lambda u: dist(self.pos(u),self.pos(s)))
            tt=int(tgt['tag'])
            if tt not in self.seen:
                continue
            if self.cmd(316,[int(s['tag'])], target=tt):
                n+=1

    def free_scvs(self):
        pend={p['tag'] for p in self.pend}
        return [s for s in self.scvs if int(s['tag']) not in self.used and int(s['tag']) not in pend and int(s['tag'])!=self.scout]

    def workers(self, foes):
        proxies=self.proxies()
        banes=[e for e in foes if int(e.get('type') or 0)==9]
        if banes or self.ling_peak>=8:
            pt=self.defense_point()
            for s in self.free_scvs():
                if any(dist(self.pos(s),self.pos(e))<3.2 and int(e.get('type') or 0) in (9,105) for e in self.enemy):
                    self.cmd(16,[int(s['tag'])], point=self.home)
            if proxies and len(self.marines)<4:
                e=min(proxies, key=lambda u: (u.get('build') or 1))
                self.attack_new(self.free_scvs()[:5], int(e['tag']))
            return
        if proxies and len(self.marines)<8:
            e=min(proxies, key=lambda u: ((u.get('build') or 1), self.dcc(self.pos(u))))
            avail=sorted(self.free_scvs(), key=lambda s: dist(self.pos(s),self.pos(e)))
            self.attack_new(avail[:5], int(e['tag']))
        ground=[e for e in foes if int(e.get('type') or 0) in GROUND and int(e.get('type') or 0)!=105]
        if ground and len(ground)>=3 and len(self.marines)<3:
            e=min(ground, key=lambda u: self.dcc(self.pos(u)))
            self.attack_new(self.free_scvs()[:4], int(e['tag']))

    def scout_step(self):
        if self.scout and self.scout not in self.own:
            self.scout=None
            self.sdead+=1
            self.si+=1
        if self.enemy_main and self.scout in self.by and not self.local(12):
            self.cmd(16,[self.scout], point=self.home)
            self.used.add(self.scout)
            self.scout=None
            return
        if not self.starts or self.sdead>=2 or self.ling_peak>=8:
            if self.scout in self.by and self.ling_peak>=8:
                self.cmd(16,[self.scout], point=self.home)
                self.used.add(self.scout)
                self.scout=None
            return
        if self.enemy_main and not self.scout:
            return
        if self.scout is None:
            if self.sec()<18 or self.n('depot')<1 or len(self.scvs)<13 or self.pressured():
                return
            goal=self.starts[self.si%len(self.starts)]
            scv=self.pick_scv(goal)
            if not scv:
                return
            self.scout=int(scv['tag'])
            self.cd['ss']=self.loop
        s=self.by.get(self.scout)
        if not s:
            return
        goal=self.starts[self.si%len(self.starts)]
        sp=self.pos(s)
        if any(int(e.get('type') or 0) in GROUND and dist(self.pos(e),sp)<5 for e in self.enemy):
            self.cmd(16,[self.scout], point=self.home)
            self.used.add(self.scout)
            self.scout=None
            return
        if dist(sp,goal)<10 and self.loop-self.cd.get('ss',self.loop)>30:
            if any(int(e.get('type') or 0) in BASES and dist(self.pos(e),goal)<18 for e in self.enemy):
                self.enemy_main=goal
                self.cmd(16,[self.scout], point=self.home)
                self.used.add(self.scout)
                self.scout=None
                return
            self.empty.add(self.si%len(self.starts))
            self.si+=1
            self.cd['ss']=self.loop
            if self.si>=len(self.starts)+1:
                self.cmd(16,[self.scout], point=self.home)
                self.used.add(self.scout)
                self.scout=None
                return
            goal=self.starts[self.si%len(self.starts)]
        if self.loop>=self.cd.get((self.scout,'sc'),0) and 16 not in ords(s):
            self.cmd(16,[self.scout], point=goal)
            self.cd[(self.scout,'sc')]=self.loop+30
        self.used.add(self.scout)

    def mine(self):
        refs=[self.by[t] for t in self.own if self.ty.get(t) in (20,1942) and (self.by[t].get('build') or 0)>=0.99]
        if refs and self.loop>=self.cd.get('gas',0):
            self.cd['gas']=self.loop+28
            want=1 if len(self.facs)==0 and self.sec()<220 else 3
            for ref in refs:
                rt=int(ref['tag'])
                if rt not in self.seen:
                    continue
                assigned=ref.get('assigned')
                have=assigned if isinstance(assigned,int) and 0<=assigned<=6 else sum(1 for s in self.scvs if dist(self.pos(s),self.pos(ref))<5.5 and (295 in ords(s) or 296 in ords(s)))
                need=want-have
                if need<=0:
                    for s in self.scvs:
                        if dist(self.pos(s),self.pos(ref))<5.5 and (295 in ords(s) or 296 in ords(s)):
                            self.used.add(int(s['tag']))
                    continue
                near=sorted([s for s in self.scvs if int(s['tag']) not in self.used and int(s['tag'])!=self.scout], key=lambda s: dist(self.pos(s),self.pos(ref)))
                for s in near:
                    if need<=0:
                        break
                    if self.cmd(295,[int(s['tag'])], target=rt):
                        need-=1
        pend={p['tag'] for p in self.pend}
        idle=[]
        for s in self.scvs:
            t=int(s['tag'])
            if t in self.used or t==self.scout or t in pend:
                continue
            o=ords(s)
            if 295 in o or 296 in o or 16 in o or 316 in o:
                continue
            idle.append(s)
        near=[m for m in self.minsu if self.dcc(self.pos(m))<12 and int(m['tag']) in self.seen]
        if not idle or not near:
            return
        load={}
        for s in self.scvs:
            if 295 in ords(s) or 296 in ords(s):
                m=min(near, key=lambda m: dist(self.pos(m),self.pos(s)))
                if dist(self.pos(m),self.pos(s))<8:
                    load[int(m['tag'])]=load.get(int(m['tag']),0)+1
        buckets={}
        for s in idle:
            m=min(near, key=lambda m: (load.get(int(m['tag']),0), dist(self.pos(m),self.pos(s))))
            mt=int(m['tag'])
            buckets.setdefault(mt, []).append(int(s['tag']))
            load[mt]=load.get(mt,0)+1
        for mt,tags in buckets.items():
            self.cmd(295, tags, target=mt)
