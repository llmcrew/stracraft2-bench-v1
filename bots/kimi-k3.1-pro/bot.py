import math

def D(a,b):
    return math.hypot(a[0]-b[0],a[1]-b[1])

def P(u):
    return (u['x'],u['y'])

class BotAI:
    def __init__(self):
        self.last=-1
        self.home=None
        self.enemy=None
        self.pending=[]
        self.bad=[]
        self.known={}
        self.search=[]
        self.si=0
        self.rallied=set()
        self.gas={}
        self.loads={}
        self.attack=False
        self.air=False
        self.roach=False
        self.stim_start=0
        self.stim_seen=False
        self.stim_done=False
        self.up=False
        self.last_fight=0
        self.last_regroup=0
        self.last_stim=0
        self.last_advance=0
        self.last_medivac=0
        self.last_gather={}
        self.last_scv=0
        self.defenders=set()

    def on_step(self,o):
        try:
            return self.step(o)
        except Exception:
            return []

    def site(self,typ):
        if typ==20:
            gs=[u for u in self.nodes if u['type'] in (342,343) and u.get('vespene_contents',1)>0 and D(P(u),self.home)<22]
            gs=[u for u in gs if not any(s['type']==20 and D(P(s),P(u))<3 for s in self.own)]
            return P(min(gs,key=lambda u:D(P(u),self.home))) if gs else None
        if typ==18:
            return self.home
        x1,y1,x2,y2=self.bounds
        near=[P(u) for u in self.nodes if u['type'] in self.mins and D(P(u),self.home)<20]
        if typ in (23,24) or not near:
            vx=self.enemy[0]-self.home[0]
            vy=self.enemy[1]-self.home[1]
        else:
            mx=sum(q[0] for q in near)/len(near)
            my=sum(q[1] for q in near)/len(near)
            vx=self.home[0]-mx
            vy=self.home[1]-my
        ln=math.hypot(vx,vy) or 1
        base=math.atan2(vy/ln,vx/ln)
        radii=(7,9,11,13,15) if typ in (23,24) else (6.5,8,9.5,11,13,15,17)
        offs=(0,.2,-.2,.4,-.4,.6,-.6,.8,-.8,1,-1,1.2,-1.2,1.4,-1.4,1.6,-1.6,1.8,-1.8,2,-2,2.3,-2.3,2.6,-2.6,2.9,-2.9,3.14)
        for r in radii:
            for off in offs:
                a=base+off
                q=(self.home[0]+math.cos(a)*r,self.home[1]+math.sin(a)*r)
                if not (x1+4<q[0]<x2-4 and y1+4<q[1]<y2-4):
                    continue
                if any(D(q,z)<2.5 for z in self.bad):
                    continue
                if any(D(q,P(u))<5 for u in self.nodes if u['type'] in self.mins or u['type'] in (342,343)):
                    continue
                collision=False
                for s in self.own:
                    if s['type'] not in self.structs:
                        continue
                    lim=6.6 if s['type'] in (18,130,132) else (5.7 if typ==21 or s['type']==21 else (4 if typ in (23,24) or s['type'] in (23,24) else 3.5))
                    if D(q,P(s))<lim:
                        collision=True
                        break
                if collision:
                    continue
                if any(D(q,z['point'])<(5.7 if typ==21 or z['type']==21 else 3.7) for z in self.pending):
                    continue
                if typ==21:
                    aq=(q[0]+3,q[1])
                    if any(D(aq,P(s))<2.8 for s in self.own if s['type'] in self.structs):
                        continue
                    if any(D(aq,P(u))<3.5 for u in self.nodes if u['type'] in self.mins or u['type'] in (342,343)):
                        continue
                    if any(D(aq,z['point'])<3.5 for z in self.pending):
                        continue
                return q
        return None

    def step(self,o):
        g=o.get('game_loop',0)
        if g<self.last:
            self.__init__()
        self.last=g
        units=o.get('units',[])
        self.own=[u for u in units if u.get('alliance')=='Self']
        enemies=[u for u in units if u.get('alliance')=='Enemy']
        self.nodes=[u for u in units if u.get('alliance')=='Neutral']
        bytag={u['tag']:u for u in self.own}
        visible={u['tag']:u for u in enemies}
        self.bounds=o.get('bounds',[0,0,200,200])
        self.mins={146,147,341,483,1995}
        self.structs={5,6,18,19,20,21,22,23,24,25,26,27,28,29,30,36,37,38,39,40,41,42,43,44,46,47,130,132}
        enemy_struct={18,19,20,21,22,23,24,25,26,27,28,29,30,36,43,44,46,47,59,60,61,62,63,64,65,66,67,68,69,70,71,72,86,88,89,90,91,92,93,94,95,96,97,98,99,100,101,102,130,132,133,900,901,1910}
        air_types={4,10,35,54,55,56,57,78,79,80,81,82,108,112,114,487,494,688,692,733}
        start=tuple(o.get('start',[20,20]))
        ccs=[u for u in self.own if u['type'] in (18,130,132)]
        if self.home is None:
            self.home=P(ccs[0]) if ccs else start
        if ccs:
            self.home=P(min(ccs,key=lambda u:D(P(u),start)))
        others=[tuple(q) for q in o.get('starts',[]) if D(tuple(q),self.home)>8]
        if self.enemy is None:
            self.enemy=others[0] if others else (self.home[0]+15,self.home[1])
        for u in enemies:
            if u['type'] in enemy_struct:
                self.known[u['tag']]=[u['x'],u['y'],u['type'],g]
                near=[q for q in others if D(q,P(u))<15]
                if near:
                    self.enemy=near[0]
            if u['type'] in air_types:
                self.air=True
            if u['type'] in (110,117,118):
                self.roach=True
        if not self.search:
            raw=[self.enemy]+others
            for s in others:
                raw.extend([(s[0]+14,s[1]),(s[0]-14,s[1]),(s[0],s[1]+14),(s[0],s[1]-14)])
            x1,y1,x2,y2=self.bounds
            grid=[]
            x=x1+12
            while x<x2-8:
                y=y1+12
                while y<y2-8:
                    grid.append((x,y))
                    y+=20
                x+=20
            raw+=sorted(grid,key=lambda q:D(q,self.enemy))
            for q in raw:
                if x1+5<q[0]<x2-5 and y1+5<q[1]<y2-5 and not any(D(q,s)<10 for s in self.search):
                    self.search.append(q)
        minerals=[u for u in self.nodes if u['type'] in self.mins and u.get('mineral_contents',1)>0]
        scvs=[u for u in self.own if u['type']==45]
        scv_tags={u['tag'] for u in scvs}
        rax=sorted([u for u in self.own if u['type']==21],key=lambda u:u['tag'])
        rax_done=[u for u in rax if u.get('build',0)>=1]
        refs=[u for u in self.own if u['type']==20 and u.get('build',0)>=1]
        bunkers=[u for u in self.own if u['type']==24 and u.get('build',0)>=1]
        bio=[u for u in self.own if u['type'] in (48,51)]
        bio_tags={u['tag'] for u in bio}
        marines=[u for u in bio if u['type']==48]
        marauders=[u for u in bio if u['type']==51]
        medivacs=[u for u in self.own if u['type']==54]
        bio_supply=len(marines)+2*len(marauders)
        btags={b['tag'] for b in bunkers}
        for t in list(self.loads):
            if t not in btags:
                del self.loads[t]
            else:
                self.loads[t]={x for x in self.loads[t] if x in bio_tags}
        loaded={x for ws in self.loads.values() for x in ws}
        army=[u for u in bio if u['tag'] not in loaded]
        m=o.get('minerals',0)
        v=o.get('vespene',0)
        used_food=o.get('food_used',0)
        cap=o.get('food_cap',0)
        f=max(0,cap-used_food)
        cmds=[]
        used=set()
        build_ab={318,319,320,321,322,323,324,326,327,328,329,331,333}
        for z in list(self.pending):
            aliases=(18,130,132) if z['type']==18 else ((19,47) if z['type']==19 else (z['type'],))
            match=any(u['type'] in aliases and D(P(u),z['point'])<4.2 for u in self.own)
            b=bytag.get(z['builder'])
            age=g-z['started']
            busy=b is not None and any(a in build_ab for a in b.get('orders',[]))
            if match or b is None:
                self.pending.remove(z)
            elif age>600 or (age>110 and not busy):
                self.bad.append(z['point'])
                self.bad=self.bad[-120:]
                self.pending.remove(z)
        builders={z['builder'] for z in self.pending}
        builders.update(u['tag'] for u in scvs if any(a in build_ab for a in u.get('orders',[])))
        def count(t):
            aliases=(18,130,132) if t==18 else ((19,47) if t==19 else (t,))
            return sum(1 for u in self.own if u['type'] in aliases)+sum(1 for z in self.pending if z['type']==t)
        supply_progress=sum(1 for u in self.own if u['type']==19 and u.get('build',0)<1)+sum(1 for z in self.pending if z['type']==19)
        margin=3 if cap<=23 else (6 if cap<60 else 10)
        supply_due=cap<200 and used_food>=cap-margin and supply_progress<(1 if cap<80 else 2)
        rax_n=count(21)
        eb_done=any(u['type']==22 and u.get('build',0)>=1 for u in self.own)
        jobs=[]
        if not ccs and count(18)==0 and scvs:
            jobs.append((18,318,400,0))
        if supply_due:
            jobs.append((19,319,100,0))
        if rax_n<1:
            jobs.append((21,321,150,0))
        if rax_n<2:
            jobs.append((21,321,150,0))
        if rax_n>=2 and count(20)<1:
            jobs.append((20,320,75,0))
        if rax_done and rax_n>=2 and count(24)<1:
            jobs.append((24,324,100,0))
        if rax_done and rax_n<3:
            jobs.append((21,321,150,0))
        if bio_supply>=12 and count(28)<1:
            jobs.append((28,329,150,100))
        if bio_supply>=16 and count(20)<2:
            jobs.append((20,320,75,0))
        if count(28)>=1 and count(22)<1:
            jobs.append((22,322,125,0))
        if eb_done and self.air and count(23)<2:
            jobs.append((23,323,100,0))
        if rax_n<5 and m>400:
            jobs.append((21,321,150,0))
        gas_workers={t for ws in self.gas.values() for t in ws}
        if len(self.pending)<2:
            for typ,ab,cost,gcost in jobs:
                if m<cost or v<gcost:
                    if typ in (18,19,21):
                        break
                    continue
                q=self.site(typ)
                cand=[u for u in scvs if u['tag'] not in builders and u['tag'] not in gas_workers and u['tag'] not in self.defenders]
                if q is None or not cand:
                    continue
                b=min(cand,key=lambda u:D(P(u),q))
                cmd={'ability':ab,'units':[b['tag']]}
                if typ==20:
                    gs=[u for u in self.nodes if u['type'] in (342,343) and D(P(u),q)<2]
                    if not gs:
                        continue
                    cmd['target']=gs[0]['tag']
                else:
                    cmd['point']=[q[0],q[1]]
                cmds.append(cmd)
                used.add(b['tag'])
                builders.add(b['tag'])
                self.pending.append({'type':typ,'builder':b['tag'],'point':q,'started':g})
                m-=cost
                v-=gcost
                break
        reserve=supply_due and not supply_progress and m<100
        used_cc=set()
        for cc in ccs:
            if cc.get('build',0)<1:
                continue
            near=[u for u in minerals if D(P(u),P(cc))<18]
            if near and cc['tag'] not in self.rallied:
                mineral=min(near,key=lambda u:D(P(u),P(cc)))
                cmds.append({'ability':203,'units':[cc['tag']],'target':mineral['tag']})
                self.rallied.add(cc['tag'])
            if cc['type']==18 and len(rax_done)>=2 and bio_supply>=4 and any(u['type']==38 for u in self.own) and m>=150 and not supply_due and not cc.get('orders'):
                cmds.append({'ability':1516,'units':[cc['tag']]})
                used_cc.add(cc['tag'])
                m-=150
            if cc['type']==132 and cc.get('energy',0)>=50 and near:
                mineral=min(near,key=lambda u:D(P(u),P(cc)))
                cmds.append({'ability':171,'units':[cc['tag']],'target':mineral['tag']})
                used_cc.add(cc['tag'])
            max_workers=18 if g<4000 else 20
            if cc['tag'] not in used_cc and not cc.get('orders') and len(scvs)<max_workers and m>=50 and not reserve and (f>0 or supply_progress):
                cmds.append({'ability':524,'units':[cc['tag']]})
                m-=50
                f=max(0,f-1)
        ref_tags={u['tag'] for u in refs}
        for t in list(self.gas):
            if t not in ref_tags:
                del self.gas[t]
        for ref in refs:
            ws=[t for t in self.gas.get(ref['tag'],[]) if t in scv_tags]
            self.gas[ref['tag']]=ws
            if len(ws)<3:
                assigned={t for w in self.gas.values() for t in w}
                pool=[u for u in scvs if u['tag'] not in used and u['tag'] not in builders and u['tag'] not in assigned and u['tag'] not in self.defenders]
                pool.sort(key=lambda u:D(P(u),P(ref)))
                for u in pool[:3-len(ws)]:
                    cmds.append({'ability':295,'units':[u['tag']],'target':ref['tag']})
                    used.add(u['tag'])
                    ws.append(u['tag'])
                self.gas[ref['tag']]=ws
        labs=[u for u in self.own if u['type']==37]
        reactors=[u for u in self.own if u['type']==38]
        for b in rax_done:
            if b.get('orders') or b.get('addon',0) or b['tag'] in used:
                continue
            want_lab=len(reactors)>=2 and not labs and refs and bio_supply>=6
            if want_lab and m>=50 and v>=25:
                cmds.append({'ability':421,'units':[b['tag']]})
                used.add(b['tag'])
                m-=50
                v-=25
            elif len(reactors)<min(2,len(rax_done)) and (bio_supply>=2 or len(rax_done)>=2) and m>=50:
                cmds.append({'ability':422,'units':[b['tag']]})
                used.add(b['tag'])
                m-=50
        if self.stim_start:
            researching=any(730 in u.get('orders',[]) for u in labs)
            if researching:
                self.stim_seen=True
            elif self.stim_seen or g-self.stim_start>2300:
                self.stim_done=True
        for lab in labs:
            if lab.get('build',0)>=1 and not lab.get('orders') and not self.stim_start and not self.stim_done and m>=100 and v>=100:
                cmds.append({'ability':730,'units':[lab['tag']]})
                self.stim_start=g
                m-=100
                v-=100
        if self.stim_done and not self.up and medivacs:
            for eb in [u for u in self.own if u['type']==22 and u.get('build',0)>=1 and not u.get('orders')]:
                if m>=100 and v>=100:
                    cmds.append({'ability':652,'units':[eb['tag']]})
                    self.up=True
                    m-=100
                    v-=100
                    break
        lab_tags={u['tag'] for u in labs if u.get('build',0)>=1}
        reactor_tags={u['tag'] for u in reactors if u.get('build',0)>=1}
        for b in rax_done:
            if b['tag'] in used or f<=0 or reserve:
                continue
            orders=b.get('orders',[])
            aid=b.get('addon',0)
            if aid and aid not in lab_tags and aid not in reactor_tags:
                continue
            if aid in reactor_tags:
                if len(orders)>=2:
                    continue
            elif orders:
                continue
            want_marauder=aid in lab_tags and (self.roach or len(marines)>24) and len(marauders)*3<len(marines)+2
            if want_marauder and f>=2 and m>=100 and v>=25:
                cmd={'ability':563,'units':[b['tag']]}
                if orders:
                    cmd['queue']=True
                cmds.append(cmd)
                m-=100
                v-=25
                f-=2
            elif m>=50:
                cmd={'ability':560,'units':[b['tag']]}
                if orders:
                    cmd['queue']=True
                cmds.append(cmd)
                m-=50
                f-=1
        desired_med=max(1,min(4,bio_supply//10+1))
        for sp in [u for u in self.own if u['type']==28 and u.get('build',0)>=1 and not u.get('orders')]:
            if bio_supply>=12 and len(medivacs)<desired_med and f>=2 and m>=100 and v>=100 and not reserve:
                cmds.append({'ability':620,'units':[sp['tag']]})
                m-=100
                v-=100
                f-=2
        bases=ccs or [u for u in self.own if u['type'] in self.structs]
        ignored={12,13,14,15,16,17,85,87,103,106,128,129,136,138,151,377}
        enemy_units=[u for u in enemies if u['type'] not in enemy_struct and u['type'] not in ignored]
        fighters=[u for u in enemy_units if u['type'] not in (84,104)]
        close=[u for u in fighters if any(D(P(u),P(c))<28 for c in bases)]
        close+=[u for u in enemy_units if u['type'] in (84,104) and any(D(P(u),P(c))<13 for c in bases)]
        close+=[u for u in enemies if u['type'] in (65,66,98,99,139,140) and any(D(P(u),P(c))<22 for c in bases)]
        anchor=self.home
        if close and bases:
            e=min(close,key=lambda u:min(D(P(u),P(c)) for c in bases))
            anchor=P(min(bases,key=lambda c:D(P(e),P(c))))
        front=anchor
        if bunkers:
            front=P(min(bunkers,key=lambda b:D(P(b),anchor)))
        else:
            vx=self.enemy[0]-anchor[0]
            vy=self.enemy[1]-anchor[1]
            ln=math.hypot(vx,vy) or 1
            front=(anchor[0]+vx/ln*8,anchor[1]+vy/ln*8)
        launch=(bio_supply>=18 and self.stim_done) or bio_supply>=26 or (g>4300 and bio_supply>=18)
        if not self.attack and launch and not close:
            self.attack=True
        if self.attack and bio_supply<5 and not close:
            self.attack=False
        if bunkers and not self.attack:
            for b in bunkers:
                ws=self.loads.setdefault(b['tag'],set())
                cand=[u for u in bio if u['tag'] not in loaded and D(P(u),P(b))<12]
                cand.sort(key=lambda u:(u['type']!=48,D(P(u),P(b))))
                take=cand[:max(0,4-len(ws))]
                if take:
                    cmds.append({'ability':1,'units':[u['tag'] for u in take],'target':b['tag']})
                    used.update(u['tag'] for u in take)
                    ws.update(u['tag'] for u in take)
                    loaded.update(u['tag'] for u in take)
        elif self.attack and not close:
            for b in bunkers:
                if self.loads.get(b['tag']):
                    cmds.append({'ability':408,'units':[b['tag']]})
            self.loads.clear()
            loaded.clear()
            army=list(bio)
        center=front
        if army:
            center=(sum(u['x'] for u in army)/len(army),sum(u['y'] for u in army)/len(army))
        for tag,data in list(self.known.items()):
            q=(data[0],data[1])
            if tag not in visible and g-data[3]>64 and any(D(P(u),q)<11 for u in army):
                if not any(e['type'] in enemy_struct and D(P(e),q)<6 for e in enemies):
                    del self.known[tag]
        target_point=self.enemy
        target_tag=None
        if self.known:
            t=min(self.known,key=lambda k:D((self.known[k][0],self.known[k][1]),center))
            z=self.known[t]
            target_point=(z[0],z[1])
            if t in visible:
                target_tag=t
        elif self.search:
            target_point=self.search[self.si%len(self.search)]
        if self.attack and not self.known and self.search and D(center,target_point)<9 and g-self.last_advance>64:
            self.si+=1
            self.last_advance=g
            target_point=self.search[self.si%len(self.search)]
        tags=[u['tag'] for u in army if u['tag'] not in used]
        target=None
        if close:
            priority={9:0,108:0,105:1,126:1,110:2,107:2,98:0,99:0}
            target=min(close,key=lambda u:(priority.get(u['type'],2),D(P(u),anchor),u.get('health',9999)))
            if tags and g-self.last_fight>18:
                cmds.append({'ability':23,'units':tags,'target':target['tag']})
                self.last_fight=g
        elif self.attack and army:
            local=[u for u in fighters if D(P(u),center)<16 or D(P(u),target_point)<8]
            structs=[u for u in enemies if u['type'] in enemy_struct and D(P(u),center)<36]
            if tags and local and g-self.last_fight>20:
                priority={9:0,108:0,126:1,110:1,107:1,105:2,98:0,99:0}
                target=min(local,key=lambda u:(priority.get(u['type'],1),D(P(u),center),u.get('health',9999)))
                cmds.append({'ability':23,'units':tags,'target':target['tag']})
                self.last_fight=g
            elif tags and structs and g-self.last_fight>24:
                target=min(structs,key=lambda u:(0 if u['type'] in (65,66,98,99) and D(P(u),center)<13 else (1 if u['type'] in (59,86,100,101,18,130,132) else 2),D(P(u),center)))
                cmds.append({'ability':23,'units':tags,'target':target['tag']})
                self.last_fight=g
            elif tags and g-self.last_fight>36:
                cmd={'ability':23,'units':tags}
                if target_tag in visible:
                    cmd['target']=target_tag
                else:
                    cmd['point']=[target_point[0],target_point[1]]
                cmds.append(cmd)
                self.last_fight=g
        elif army and g-self.last_regroup>56:
            tags=[u['tag'] for u in army if u['tag'] not in used and D(P(u),front)>3.5]
            if tags:
                cmds.append({'ability':23,'units':tags,'point':[front[0],front[1]]})
                self.last_regroup=g
        if close:
            if target is None:
                target=min(close,key=lambda u:D(P(u),anchor))
            repair_pool=[u for u in scvs if u['tag'] not in used and u['tag'] not in builders and u['tag'] not in gas_workers]
            repair_pool.sort(key=lambda u:D(P(u),anchor))
            hurt=[b for b in bunkers if b.get('health',400)<385]
            if hurt:
                b=min(hurt,key=lambda b:D(P(b),anchor))
                for u in repair_pool[:2]:
                    cmds.append({'ability':316,'units':[u['tag']],'target':b['tag']})
                    used.add(u['tag'])
                    self.defenders.add(u['tag'])
            take=[]
            if bio_supply<16:
                need=max(6,14-bio_supply//2)
                pool=[u for u in scvs if u['tag'] not in used and u['tag'] not in builders and u['tag'] not in gas_workers and u['tag'] not in self.defenders]
                pool.sort(key=lambda u:D(P(u),anchor))
                take=pool[:need]
                self.defenders.update(u['tag'] for u in take)
            fight=[u for u in scvs if u['tag'] in self.defenders and u['tag'] not in used and u['tag'] not in builders]
            if fight and (take or g-self.last_scv>24):
                cmds.append({'ability':23,'units':[u['tag'] for u in fight],'target':target['tag']})
                used.update(u['tag'] for u in fight)
                self.last_scv=g
        elif self.defenders:
            back=[u for u in scvs if u['tag'] in self.defenders and u['tag'] not in builders]
            if back and minerals:
                for u in back:
                    mineral=min(minerals,key=lambda n:D(P(n),P(u)))
                    cmds.append({'ability':295,'units':[u['tag']],'target':mineral['tag']})
                    self.last_gather[u['tag']]=g
            self.defenders.clear()
        hostile=bool(close) or any(D(P(e),center)<12 for e in fighters)
        if self.stim_done and hostile and g-self.last_stim>190:
            mt=[u['tag'] for u in army if u['type']==48 and u['tag'] not in used]
            rt=[u['tag'] for u in army if u['type']==51 and u['tag'] not in used]
            if mt:
                cmds.append({'ability':380,'units':mt})
            if rt:
                cmds.append({'ability':253,'units':rt})
            if mt or rt:
                self.last_stim=g
        if medivacs and g-self.last_medivac>44:
            dx=self.home[0]-center[0]
            dy=self.home[1]-center[1]
            ln=math.hypot(dx,dy) or 1
            q=(center[0]+dx/ln*2.5,center[1]+dy/ln*2.5)
            cmds.append({'ability':16,'units':[u['tag'] for u in medivacs],'point':[q[0],q[1]]})
            self.last_medivac=g
        gas_workers={t for ws in self.gas.values() for t in ws}
        for u in scvs:
            t=u['tag']
            if t in used or t in builders or t in gas_workers or t in self.defenders:
                continue
            if not u.get('orders') and minerals and g-self.last_gather.get(t,-1000)>64:
                mineral=min(minerals,key=lambda n:D(P(n),P(u)))
                cmds.append({'ability':295,'units':[t],'target':mineral['tag']})
                self.last_gather[t]=g
        self_tags={u['tag'] for u in self.own}
        all_tags={u['tag'] for u in units}
        out=[]
        for c in cmds:
            us=list(dict.fromkeys(c.get('units',[])))
            if not us or len(us)>256 or any(t not in self_tags for t in us):
                continue
            c['units']=us
            if 'target' in c and c['target'] not in all_tags:
                continue
            out.append(c)
            if len(out)>=64:
                break
        return out
