class BotAI:
    def __init__(self):
        self.rally=set();self.off=[]
        for r in range(2,14):
            for dx in range(-r,r+1):self.off+=[(dx,-r),(dx,r)]
            for dy in range(-r+1,r):self.off+=[(-r,dy),(r,dy)]
    def on_step(self,o):
        try:return self._s(o)
        except Exception:return []
    def _s(self,o):
        g=lambda u,k,d=None:u.get(k,d) if isinstance(u,dict) else getattr(u,k,d)
        U=o.get('units',[]);t=o.get('game_loop',0)
        M=o.get('minerals',0);F=o.get('food_used',0);C=o.get('food_cap',1) or 1
        S=list(o.get('start',[0,0]));B=list(o.get('bounds',[0,0,168,168]))
        if B[2]-B[0]<20 or B[3]-B[1]<20:B=[0,0,168,168]
        clamp=lambda p:[max(B[0]+1,min(B[2]-1,int(p[0]))),max(B[1]+1,min(B[3]-1,int(p[1])))]
        dist=lambda a,b:abs(a[0]-b[0])+abs(a[1]-b[1])
        selfs=[u for u in U if g(u,'alliance')=='Self']
        tags=set(int(g(u,'tag')) for u in U)
        G=lambda u:[int(g(u,'x',0)),int(g(u,'y',0))]
        idle=lambda u:not g(u,'orders',[])
        cmds=[];cd=self.__dict__.setdefault('cd',{})
        for k in list(cd):
            if cd[k]<=t:del cd[k]
        mfs=[u for u in U if g(u,'alliance')=='Neutral' and g(u,'mineral_contents',0)>0]
        scvs=[u for u in selfs if g(u,'type')==45]
        cc=[u for u in selfs if g(u,'type') in (18,36,132,134)]
        raxs=[u for u in selfs if g(u,'type') in (21,46) and g(u,'build',0)>=1]
        est=None
        for s in o.get('starts',[]) or []:
            if list(s)!=S:est=list(s);break
        if not est:est=[S[0]+24,S[1]+8]
        est=clamp(est)
        def place(i,lo=3,hi=12,avoid=()):
            L=len(self.off)
            for k in range(L):
                dx,dy=self.off[(i+k)%L];p=clamp([S[0]+dx,S[1]+dy])
                if dist(p,S)<lo or dist(p,S)>hi:continue
                if any(dist(p,q)<3 for q in avoid):continue
                if any(dist(p,G(m))<4 for m in mfs):continue
                return p
            return clamp([S[0]+6,S[1]+6])
        def cnt(T):return sum(1 for u in selfs if g(u,'type') in T)
        busy=set()
        def build(ab,pr,i,lim,T,lo=3,hi=12):
            if cnt(T)>=lim or M<pr or t<cd.get(ab,0) or not scvs:return False
            avoid=[G(u) for u in selfs if g(u,'type') in (18,21,24,22,27,28,132,23,19,47)]
            p=place(i,lo,hi,avoid)
            sv=min(scvs,key=lambda s:dist(G(s),p));tg=int(g(sv,'tag'))
            if tg not in tags:return False
            busy.add(tg);cd[ab]=t+64
            cmds.append({'ability':ab,'units':[tg],'point':[int(p[0]),int(p[1])]})
            return True
        for sv in scvs:
            if idle(sv) and mfs and int(g(sv,'tag')) not in busy:
                mf=min(mfs,key=lambda m:dist(G(sv),G(m)));mt=int(g(mf,'tag'))
                if mt in tags:cmds.append({'ability':295,'units':[int(g(sv,'tag'))],'target':mt})
        if M>=50 and F<C and len(scvs)<26:
            for c in cc:
                if idle(c):
                    tg=int(g(c,'tag'))
                    if tg in tags:cmds.append({'ability':524,'units':[tg]})
        dep=cnt((19,47));rax=cnt((21,46))
        if M>=100 and (F>=C-2 or M>250) and dep<8:build(319,100,0,8,(19,47),3,12)
        if dep>=1 and M>=150 and rax<4:build(321,150,9,4,(21,46),4,14)
        if rax>=1 and M>=100 and cnt((24,))<2:build(324,100,3,2,(24,),3,10)
        if M>=50 and F<C:
            for r in raxs:
                if idle(r):
                    tg=int(g(r,'tag'))
                    if tg in tags:cmds.append({'ability':560,'units':[tg]})
        for r in raxs:
            tg=int(g(r,'tag'))
            if tg not in self.rally:
                self.rally.add(tg)
                if tg in tags:cmds.append({'ability':195,'units':[tg],'point':[int(est[0]),int(est[1])]})
        mar=[u for u in selfs if g(u,'type')==48]
        enemies=[u for u in U if g(u,'alliance')=='Enemy']
        mine=[G(u) for u in selfs if g(u,'type') in (18,21,24,22,27,28,132,23,19,47)]
        thr=[e for e in enemies if any(dist(G(e),q)<=30 for q in mine+[S])]
        if thr:
            tg=int(g(min(thr,key=lambda e:min(dist(G(e),q) for q in mine+[S])),'tag'))
            if tg in tags:
                for m in mar[:40]:cmds.append({'ability':23,'units':[int(g(m,'tag'))],'target':tg})
                for sv in scvs[:4]:
                    cmds.append({'ability':16,'units':[int(g(sv,'tag'))],'point':[int(S[0]),int(S[1])]})
        else:
            structs=[e for e in enemies if g(e,'type') not in (48,49,50,51,52,53,54,55,56,57,73,74,75,76,77,78,79,80,81,82,83,84,85,105,106,107,108,109,110,111,112,114,311,495,496,497,498,499,688,689,692,694,838,840,855,856,857,858)]
            if structs:
                tg=int(g(structs[0],'tag'))
                if tg in tags:
                    for m in mar[:40]:cmds.append({'ability':23,'units':[int(g(m,'tag'))],'target':tg})
            elif len(mar)>=6:
                for m in mar[:40]:cmds.append({'ability':24,'units':[int(g(m,'tag'))],'point':[int(est[0]),int(est[1])]})
            elif mar:
                for m in mar[:4]:cmds.append({'ability':17,'units':[int(g(m,'tag'))],'point':[int(est[0]),int(est[1])]})
        out=[]
        for c in cmds[:64]:
            ok=isinstance(c,dict) and isinstance(c.get('ability'),int) and isinstance(c.get('units'),list) and 0<len(c['units'])<=256
            if ok:
                for tg in c['units']:
                    if int(tg) not in tags:ok=False;break
            if ok and 'point' in c:
                p=c['point'];ok=B[0]<=p[0]<B[2] and B[1]<=p[1]<B[3]
            if ok:out.append(c)
        return out[:64]