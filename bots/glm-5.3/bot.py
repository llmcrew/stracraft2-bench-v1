import math

class BotAI:
    MINS=frozenset({341,483,146,147,1996,1997,665,666,884,885,886,887,796,797})
    GASS=frozenset({342,343,344,608,880,881})
    ZA=frozenset({105,9,104,126,110,107,108,109,111,114,688,113,112,151,493,489,501,503})
    ZB=frozenset({86,100,101,87,88,89,90,91,92,93,94,95,96,97,98,99,142,128,129})
    PT=frozenset({59,60,62,63,66,67,68,69,70,71,72,133,84,73,74,75,76,77,311,78,79,80,81,82,83,4,141,881,882,883,884,894})
    BLD=frozenset({18,132,19,47,21,24,20,27,28,22,29,130,23,37,38,39,40,41,42})
    COST={19:100,21:150,24:100,20:100,23:100,22:125,18:400,27:150}
    FTO={19:2200,21:2200,24:2200,20:2200,23:2200,22:2200,18:3200,27:1800}

    def __init__(self):
        self.home=None;self.bounds=None;self.other=[]
        self.enemy=None;self.confirmed=False
        self.pend={};self.busy=set();self.blocked=set();self.failed=set()
        self.trials={}
        self.gasref={};self.rallied=set();self.orbmorph=set()
        self.quiet=0;self.last_atk=0;self.attack=False
        self.peak=0;self.si=0;self.air=False
        self.res1=False;self.res2=False
        self.stim=False;self.conc=False;self.shield=False
        self.techlab=None;self.techcd=0
        self.lastload=0
        self.toss=False;self.lastscan=-99999
        self.pfa=0;self.pfl=0

    @staticmethod
    def isal(u,s):
        a=u.get('alliance')
        return a==s or a=={'Self':1,'Enemy':2,'Neutral':3}.get(s)

    @staticmethod
    def P(u): return (u['x'],u['y'])

    @staticmethod
    def d2(a,b): return (a[0]-b[0])**2+(a[1]-b[1])**2

    def pick(self,scvs,p):
        best=None;bd=10**18
        for s in scvs:
            if s['tag'] in self.busy: continue
            d=self.d2(self.P(s),p)
            if d<bd: bd=d;best=s
        return best

    def spots(self,c,mins,geys,blds,n=4,rmax=14,rmin=3):
        x1,y1,x2,y2=self.bounds
        avoid=self.blocked|self.failed
        mm=[m for m in mins if abs(m['x']-c[0])<rmax+14 and abs(m['y']-c[1])<rmax+14]
        gg=[g for g in geys if abs(g['x']-c[0])<rmax+14 and abs(g['y']-c[1])<rmax+14]
        bb=[b for b in blds if abs(b['x']-c[0])<rmax+8 and abs(b['y']-c[1])<rmax+8]
        offs=[]
        for dx in range(-rmax,rmax+1):
            for dy in range(-rmax,rmax+1):
                r=dx*dx+dy*dy
                if rmin*rmin<=r<=rmax*rmax: offs.append((r,dx,dy))
        offs.sort()
        res=[]
        for _,dx,dy in offs:
            p=(c[0]+dx,c[1]+dy)
            if not (x1+2<p[0]<x2-2 and y1+2<p[1]<y2-2): continue
            ok=True
            for m in mm:
                if self.d2(p,(m['x'],m['y']))<25: ok=False;break
            if ok:
                for g in gg:
                    if self.d2(p,(g['x'],g['y']))<20: ok=False;break
            if ok:
                for b in bb:
                    if self.d2(p,(b['x'],b['y']))<13: ok=False;break
            if ok:
                for b in avoid:
                    if self.d2(p,b)<9: ok=False;break
            if ok:
                res.append(p)
                if len(res)>=n: break
        return res

    def pre(self,name): return name.rstrip('0123456789')

    def busyname(self,name):
        p=self.pre(name)
        return any(self.pre(k)==p for k in list(self.trials)+list(self.pend))

    def start(self,cmds,name,typ,abil,cands,gl,scvs,target=None):
        if self.busyname(name): return
        b=self.pick(scvs,cands[0])
        if b is None: return
        for p in cands: self.blocked.add(p)
        self.busy.add(b['tag'])
        self.trials[name]=[typ,abil,cands,0,b['tag'],gl,target]
        c={'ability':abil,'units':[b['tag']]}
        if target is not None: c['target']=target
        else: c['point']=[cands[0][0],cands[0][1]]
        cmds.append(c)

    def proc_trials(self,gl,o,scvs,cmds):
        for name in list(self.trials):
            typ,abil,cands,idx,sv,l0,tgt=self.trials[name]
            s=None
            for x in scvs:
                if x['tag']==sv: s=x;break
            if s is not None and any(a==abil for a in (s.get('orders') or [])):
                self.pend[name]=(cands[idx],typ,gl,sv)
                del self.trials[name];continue
            cost=self.COST.get(typ,150)
            if s is None or gl-l0>500:
                for p in cands[:idx+1]: self.failed.add(p);self.blocked.discard(p)
                self.busy.discard(sv);del self.trials[name];continue
            if o['minerals']<cost: continue
            if idx+1<len(cands):
                ni=idx+1;self.trials[name][3]=ni
                c={'ability':abil,'units':[sv]}
                if tgt is not None: c['target']=tgt
                else: c['point']=[cands[ni][0],cands[ni][1]]
                cmds.append(c)
            else:
                for p in cands: self.failed.add(p);self.blocked.discard(p)
                self.busy.discard(sv);del self.trials[name]

    def on_step(self,o):
        cmds=[]
        try: self.run(o,cmds)
        except Exception: pass
        return cmds[:60]

    def run(self,o,cmds):
        gl=o['game_loop']
        if self.home is None:
            self.home=(o['start'][0],o['start'][1])
            self.other=sorted([(s[0],s[1]) for s in o['starts'] if (s[0],s[1])!=self.home],key=lambda s:self.d2(s,self.home))
            self.bounds=o['bounds']
            self.enemy=self.other[0] if self.other else self.home
        units=o['units']
        mine=[u for u in units if self.isal(u,'Self')]
        en=[u for u in units if self.isal(u,'Enemy')]
        neu=[u for u in units if self.isal(u,'Neutral')]
        mins=[u for u in neu if u['type'] in self.MINS and (u.get('mineral_contents') or 0)>0]
        geys=[u for u in neu if u['type'] in self.GASS]
        blds=[u for u in mine if u['type'] in self.BLD]
        ccs=[u for u in mine if u['type'] in (18,132)]
        scvs=[u for u in mine if u['type']==45]
        rax=[u for u in mine if u['type']==21]
        bunks=[u for u in mine if u['type']==24]
        refs=[u for u in mine if u['type']==20]
        ebs=[u for u in mine if u['type']==22]
        facs=[u for u in mine if u['type']==27]
        marines=[u for u in mine if u['type']==48]
        maraud=[u for u in mine if u['type']==51]
        army=marines+maraud
        orbitals=[c for c in ccs if c['type']==132]
        nrax=len(rax)

        for u in en:
            if u['type'] in self.PT: self.toss=True
            if u['type'] in (108,112,114,129,499,209,80,79,78,495,496): self.air=True
            p=self.P(u)
            for s in self.other:
                if self.d2(p,s)<2500:
                    self.enemy=s
                    if u['type'] in self.ZB or u['type'] in (104,106,126,151) or u['type'] in self.PT: self.confirmed=True
                    break
        for u in mine:
            if u['type']==37:
                self.techlab=u['tag'];break

        self.proc_trials(gl,o,scvs,cmds)

        done=[];fail=[]
        for k,v in self.pend.items():
            pt,typ,loop,bt=v
            near=[u for u in mine if u['type']==typ and self.d2(self.P(u),pt)<10]
            if any(u.get('build',1)>=1 for u in near): done.append(k)
            elif not near and gl-loop>self.FTO.get(typ,2500): fail.append(k)
        for k in done:
            pt,typ,loop,bt=self.pend.pop(k);self.busy.discard(bt)
        for k in fail:
            pt,typ,loop,bt=self.pend.pop(k);self.failed.add(pt);self.blocked.discard(pt);self.busy.discard(bt)

        anchors=[self.P(b) for b in blds]+[self.home]
        threats=[u for u in en if u['type'] in self.ZA and min(self.d2(self.P(u),a) for a in anchors)<3600]
        if threats:
            self.quiet=0;self.peak=max(self.peak,len(threats))
        else:
            self.quiet+=1

        d=self.enemy
        vx,vy=d[0]-self.home[0],d[1]-self.home[1]
        n=math.hypot(vx,vy) or 1.0
        guard=(self.home[0]+vx/n*9,self.home[1]+vy/n*9)
        fl=o['food_cap']-o['food_used']
        depdone=any(u['type'] in (19,47) and u.get('build',1)>=1 for u in mine)
        raxdone=any(u['type']==21 and u.get('build',1)>=1 for u in mine)
        anchor=self.P(ccs[0]) if ccs else self.home

        if o['food_cap']<200 and fl<=13 and o['minerals']>=100 and not self.busyname('dep0'):
            cands=self.spots(anchor,mins,geys,blds,n=4)
            if cands: self.start(cmds,'dep%d'%len([u for u in mine if u['type'] in (19,47)]),19,319,cands,gl,scvs)

        rt=1+(1 if gl>800 else 0)+(1 if gl>1800 else 0)+(1 if gl>3200 else 0)+(1 if gl>5000 else 0)
        if nrax<rt and depdone and o['minerals']>=(150 if nrax==0 else 180) and not self.busyname('rax0'):
            cands=self.spots(anchor,mins,geys,blds,n=4)
            if cands: self.start(cmds,'rax%d'%nrax,21,321,cands,gl,scvs)

        nref=len(refs)+sum(1 for k in self.pend if k.startswith('ref'))
        rtre=1+(1 if gl>2400 else 0)
        if nref<rtre and len(scvs)>=13 and gl>1000 and o['minerals']>=100 and geys and not self.busyname('ref0'):
            occ=[self.P(r) for r in refs]+[self.pend[k][0] for k in self.pend if k.startswith('ref')]
            cand=[g for g in geys if all(self.d2(self.P(g),p2)>60 for p2 in occ)]
            if cand:
                g=min(cand,key=lambda x:min(self.d2(self.P(x),self.P(c)) for c in ccs) if ccs else self.d2(self.P(x),self.home))
                self.start(cmds,'ref%d'%nref,20,320,[(g['x'],g['y'])],gl,scvs,target=g['tag'])

        # factory + widow mines: cheap gas dump, shreds roach/ling swarms at the ramp
        facpen=sum(1 for k in self.pend if self.pre(k)=='fac')+sum(1 for k in self.trials if self.pre(k)=='fac')
        if facpen+len(facs)<1 and raxdone and len(refs)>=1 and gl>2300 and o['minerals']>=150 and o['vespene']>=100 and not self.busyname('fac'):
            cands=self.spots(anchor,mins,geys,blds,n=4)
            if cands: self.start(cmds,'fac',27,328,cands,gl,scvs)

        btgt=(1 if raxdone and gl>1000 else 0)+(1 if gl>2800 else 0)
        if raxdone and len(bunks)<btgt and o['minerals']>=100 and not self.busyname('bunk0'):
            cands=self.spots(guard,mins,geys,blds,n=3,rmax=9,rmin=0)
            if cands: self.start(cmds,'bunk%d'%len(bunks),24,324,cands,gl,scvs)

        for c in ccs:
            if c['type']==18 and c.get('build',1)>=1 and raxdone and gl>2200 and o['minerals']>=150 and not (c.get('orders') or []) and c['tag'] not in self.orbmorph:
                self.orbmorph.add(c['tag'])
                cmds.append({'ability':1516,'units':[c['tag']]})

        if not ebs and gl>5000 and self.quiet>200 and len(refs)>=1 and len(scvs)>=15 and o['minerals']>=200 and not self.busyname('ebay'):
            cands=self.spots(anchor,mins,geys,blds,n=3)
            if cands: self.start(cmds,'ebay',22,322,cands,gl,scvs)

        if ebs and ebs[0].get('build',1)>=1 and self.quiet>100:
            turs=[u for u in mine if u['type']==23]
            if self.air and len(turs)<2*len(ccs) and o['minerals']>=125 and not self.busyname('tur0'):
                for c in ccs:
                    cp=self.P(c)
                    n2=len([t for t in turs if self.d2(self.P(t),cp)<144])
                    if n2<2:
                        cands=self.spots(cp,mins,geys,blds,n=2,rmax=9,rmin=2)
                        if cands: self.start(cmds,'tur%d'%len(turs),23,323,cands,gl,scvs)
                        break
        gastags=set(t for l in self.gasref.values() for t in l)

        # widow mine production + burrow at guard point
        wm_all=[u for u in mine if u['type'] in (498,500)]
        for f in facs:
            if f.get('build',1)>=1 and fl>0 and not (f.get('orders') or []) and len(wm_all)<6 and o['minerals']>=75 and o['vespene']>=25:
                cmds.append({'ability':614,'units':[f['tag']]});fl-=1
        for w in mine:
            if w['type']!=498 or (w.get('orders') or []): continue
            if self.d2(self.P(w),guard)<49:
                cmds.append({'ability':2095,'units':[w['tag']]})
            else:
                cmds.append({'ability':16,'units':[w['tag']],'point':[guard[0],guard[1]]})

        want_tl=self.techlab is None and nrax>=2 and gl>2400
        if want_tl and gl-self.techcd>200:
            for r in rax:
                if r.get('build',1)>=1 and not r.get('addon') and not (r.get('orders') or []):
                    self.techcd=gl
                    cmds.append({'ability':421,'units':[r['tag']]})
                    break

        if self.techlab:
            if not self.stim and self.min_ok(o,150,150):
                self.stim=True;cmds.append({'ability':730,'units':[self.techlab]})
            elif not self.conc and self.min_ok(o,150,150):
                self.conc=True;cmds.append({'ability':732,'units':[self.techlab]})
            elif not self.shield and self.min_ok(o,150,150):
                self.shield=True;cmds.append({'ability':731,'units':[self.techlab]})

        if ebs and ebs[0].get('build',1)>=1 and self.quiet>100 and not (ebs[0].get('orders') or []) and len(scvs)>=14:
            if not self.res1 and self.min_ok(o,150,150):
                self.res1=True;cmds.append({'ability':652,'units':[ebs[0]['tag']]})
            elif not self.res2 and self.min_ok(o,150,150):
                self.res2=True;cmds.append({'ability':656,'units':[ebs[0]['tag']]})

        for r in rax:
            if r['tag'] not in self.rallied and r.get('build',1)>=1:
                self.rallied.add(r['tag'])
                cmds.append({'ability':195,'units':[r['tag']],'point':[guard[0],guard[1]]})

        wcap=22+12*(len(ccs)-1)
        for c in ccs:
            if o['minerals']>=50 and len(scvs)<wcap and fl>0 and not (c.get('orders') or []):
                cmds.append({'ability':524,'units':[c['tag']]});fl-=1

        for r in rax:
            if r.get('build',1)>=1 and fl>0 and not (r.get('orders') or []):
                if r.get('addon') and o['minerals']>=100 and o['vespene']>=25 and len(maraud)<14:
                    cmds.append({'ability':563,'units':[r['tag']]});fl-=1
                elif o['minerals']>=50:
                    cmds.append({'ability':560,'units':[r['tag']]});fl-=1

        ethr=100 if self.toss else 50
        for c in orbitals:
            if (c.get('energy') or 0)>=ethr and mins:
                m=min(mins,key=lambda x:self.d2(self.P(x),self.P(c)))
                cmds.append({'ability':171,'units':[c['tag']],'target':m['tag']})

        scanable=[c for c in orbitals if (c.get('energy') or 0)>=50 and gl-self.lastscan>240]
        if scanable:
            sp=None
            if not threats and self.pfa-o['food_army']>=4 and gl-self.pfl<600:
                sp=guard if not army else (sum(u['x'] for u in army)/len(army),sum(u['y'] for u in army)/len(army))
            elif self.attack and self.toss and gl-self.lastscan>1500 and not threats:
                sp=self.enemy
            if sp is not None:
                oc=max(scanable,key=lambda c:(c.get('energy') or 0))
                cmds.append({'ability':399,'units':[oc['tag']],'point':[sp[0],sp[1]]})
                self.lastscan=gl;self.pfa=o['food_army'];self.pfl=gl
        if o['food_army']>=self.pfa:
            self.pfa=o['food_army'];self.pfl=gl

        for r in refs:
            if r.get('build',1)<1: continue
            lst=[t for t in self.gasref.get(r['tag'],[]) if any(s['tag']==t for s in scvs)]
            while len(lst)<3:
                c2=self.pick(scvs,self.P(r))
                if c2 is None or c2['tag'] in lst: break
                lst.append(c2['tag'])
                cmds.append({'ability':295,'units':[c2['tag']],'target':r['tag']})
            self.gasref[r['tag']]=lst

        if threats:
            t=min(threats,key=lambda u:self.d2(self.P(u),self.home))
            tt=t['tag'];tp=self.P(t)
            crew=set()
            if gl-self.lastload>12:
                self.lastload=gl
                for b in bunks:
                    if b.get('build',1)>=1 and (b.get('assigned') or 0)<4:
                        free=4-(b.get('assigned') or 0)
                        cand=sorted(marines,key=lambda m:self.d2(self.P(m),self.P(b)))[:free]
                        if cand:
                            cmds.append({'ability':1,'units':[m['tag'] for m in cand],'target':b['tag']})
                            crew.update(m['tag'] for m in cand)
                for b in bunks:
                    if b.get('build',1)>=1 and b['health']<390:
                        reps=[s for s in scvs if s['tag'] not in self.busy and s['tag'] not in gastags and s['tag'] not in crew]
                        reps=sorted(reps,key=lambda s:self.d2(self.P(s),self.P(b)))[:4]
                        if reps:
                            cmds.append({'ability':3685,'units':[s['tag'] for s in reps],'target':b['tag']})
                            crew.update(s['tag'] for s in reps)
            if mins:
                far=max(mins,key=lambda m:self.d2(self.P(m),tp))
                cnt=0
                for s in scvs:
                    if s['tag'] in self.busy or s['tag'] in crew: continue
                    ords=s.get('orders') or []
                    near=self.d2(self.P(s),tp)<500
                    if (not ords) or (near and 295 not in ords and 296 not in ords):
                        cmds.append({'ability':295,'units':[s['tag']],'target':far['tag']})
                        cnt+=1
                        if cnt>=8: break
            fm=[u for u in army if u['tag'] not in crew]
            if fm:
                cmds.append({'ability':23,'units':[u['tag'] for u in fm],'target':tt})
            cbunk=[b for b in bunks if b.get('build',1)>=1 and (b.get('assigned') or 0)>0]
            force=len(army)+4*len(cbunk)
            if force<3*len(threats):
                pull=[s for s in scvs if s['tag'] not in self.busy and s['tag'] not in gastags and s['tag'] not in crew]
                pull=sorted(pull,key=lambda s:self.d2(self.P(s),tp))[:12]
                if pull:
                    cmds.append({'ability':23,'units':[s['tag'] for s in pull],'target':tt})
        else:
            if self.quiet>500:
                for b in bunks:
                    if (b.get('assigned') or 0)>0:
                        cmds.append({'ability':408,'units':[b['tag']]})
            if mins:
                cnt=0
                for s in scvs:
                    if cnt>=10: break
                    if not (s.get('orders') or []) and s['tag'] not in self.busy and s['tag'] not in gastags:
                        m=min(mins,key=lambda x:self.d2(self.P(x),self.P(s)))
                        cmds.append({'ability':295,'units':[s['tag']],'target':m['tag']});cnt+=1
            if self.attack and o['food_army']<10: self.attack=False
            if not self.attack and self.quiet>300 and (o['food_army']>=20 or (o['food_army']>=16 and len(maraud)>=6) or (o['food_army']>=18 and gl>10000)):
                self.attack=True
            if self.attack and army and gl-self.last_atk>40:
                self.last_atk=gl
                if self.stim:
                    st=[m['tag'] for m in marines if m['health']>=20]
                    if st: cmds.append({'ability':380,'units':st})
                if en:
                    cen=(sum(u['x'] for u in army)/len(army),sum(u['y'] for u in army)/len(army))
                    t=min(en,key=lambda u:self.d2(self.P(u),cen))
                    cmds.append({'ability':23,'units':[u['tag'] for u in army],'target':t['tag']})
                else:
                    cmds.append({'ability':23,'units':[u['tag'] for u in army],'point':[self.enemy[0],self.enemy[1]]})
                    cen=(sum(u['x'] for u in army)/len(army),sum(u['y'] for u in army)/len(army))
                    if self.d2(cen,self.enemy)<400 and not self.confirmed and self.other:
                        self.si=(self.si+1)%len(self.other)
                        self.enemy=self.other[self.si]
            elif not self.attack:
                for u in army:
                    if not (u.get('orders') or []) and self.d2(self.P(u),guard)>36:
                        cmds.append({'ability':16,'units':[u['tag']],'point':[guard[0],guard[1]]})

    @staticmethod
    def min_ok(o,m,v): return o['minerals']>=m and o['vespene']>=v
