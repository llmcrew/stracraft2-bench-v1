import math

ZB={86,100,101,88,89,90,91,92,93,94,95,96,97,98,99}
TB={18,19,20,21,22,23,24,25,26,27,28,29,30,36,37,38,39,41,42,43,44,46,47,130,132,134}
STR=ZB|TB
MIN={341,483,146,147,884,885,796,797,1996,1997,1998}
GEY={342,343,344,608,880,881}
IGN={106,151,103,129,893,12}

class BotAI:
    def __init__(s):
        s.ci=0
        s.bi=0
        s.go=False
        s.cands=None
        s.exp=None
        s.mem={}
        s.vis=set()
        s.muta=False
        s.lt=-999
        s.ld=-999
        s.lb=-999
        s.ll=-999
        s.lr=-999
        s.tlt=-999
        s.stim=0
        s.shd=False
        s.ls=-999
        s.lg=-999
        s.lrs=-999
        s.wp=False
        s.ar=False
        s.lx=-999

    def calc_exp(s,U,sx,sy,starts):
        H=math.hypot
        res=[u for u in U if u['alliance']=='Neutral' and (u['type'] in MIN or u['type'] in GEY)]
        cl=[]
        for u in res:
            for c in cl:
                if any(H(u['x']-v['x'],u['y']-v['y'])<9 for v in c):
                    c.append(u)
                    break
            else:
                cl.append([u])
        out=[]
        for c in cl:
            if len(c)<5:
                continue
            mx=sum(v['x'] for v in c)/len(c)
            my=sum(v['y'] for v in c)/len(c)
            best=None
            for i in range(-14,15):
                for j in range(-14,15):
                    px=int(mx)+i+0.5
                    py=int(my)+j+0.5
                    ds=[H(px-v['x'],py-v['y']) for v in c]
                    if min(ds)<6:
                        continue
                    sc=sum(ds)
                    if best is None or sc<best[0]:
                        best=(sc,px,py)
            if best:
                out.append((best[1],best[2]))
        return out

    def bunker_pos(s,sx,sy,ux,uy,me,mins):
        H=math.hypot
        sts=[u for u in me if u['type'] in TB]
        offs=[0,0.5,-0.5,1.0,-1.0,0.25,-0.25,0.75,-0.75,1.4,-1.4]
        fb=None
        for n in range(60):
            k=s.bi
            s.bi+=1
            a=offs[k%len(offs)]
            d=(9,11,7,13)[(k//len(offs))%4]
            ca,sa=math.cos(a),math.sin(a)
            dx=(ux*ca-uy*sa)*d
            dy=(ux*sa+uy*ca)*d
            px=int(sx+dx)+0.5
            py=int(sy+dy)+0.5
            if fb is None:
                fb=(px,py)
            if any(H(px-u['x'],py-u['y'])<5.0 for u in sts):
                continue
            if any(H(px-u['x'],py-u['y'])<6.0 for u in mins):
                continue
            return px,py
        return fb

    def on_step(s,o):
        U=o['units']
        me=[u for u in U if u['alliance']=='Self']
        en=[u for u in U if u['alliance']=='Enemy']
        mins=[u for u in U if u['alliance']=='Neutral' and u['type'] in MIN]
        sx,sy=o['start']
        H=math.hypot
        cmds=[]
        m=o['minerals']
        vg=o['vespene']
        f=o['food_cap']-o['food_used']
        gl=o['game_loop']
        cc=[u for u in me if u['type'] in (18,132,130)]
        scv=[u for u in me if u['type']==45]
        rax=[u for u in me if u['type']==21]
        dep=[u for u in me if u['type'] in (19,47)]
        mar=[u for u in me if u['type']==48]
        eb=[u for u in me if u['type']==22]
        tur=[u for u in me if u['type']==23]
        bk=[u for u in me if u['type']==24]
        ref=[u for u in me if u['type']==20]
        tl=[u for u in me if u['type']==37]
        if any(e['type']==108 for e in en):
            s.muta=True
        if s.exp is None:
            s.exp=s.calc_exp(U,sx,sy,o['starts'])
        enst=[p for p in o['starts'] if H(p[0]-sx,p[1]-sy)>10]
        mine_ex=[p for p in s.exp if H(p[0]-sx,p[1]-sy)>8 and all(H(p[0]-q[0],p[1]-q[1])>8 for q in enst)]
        mine_ex.sort(key=lambda p:H(p[0]-sx,p[1]-sy))
        base_m=[u for u in mins if H(u['x']-sx,u['y']-sy)<16]
        if s.cands is None:
            c=[]
            for dx in range(-21,22,3):
                for dy in range(-21,22,3):
                    r=H(dx,dy)
                    if r<7 or r>21:
                        continue
                    if any(H(sx+dx-u['x'],sy+dy-u['y'])<7 for u in base_m):
                        continue
                    c.append((r+((dx*7+dy*3)%5)*0.3,dx,dy))
            c.sort()
            s.cands=[(a,b) for _,a,b in c] or [(8,8),(-8,8),(8,-8),(-8,-8)]
        bx0,by0,bx1,by1=o['bounds']
        cx,cy=(bx0+bx1)/2,(by0+by1)/2
        dd=H(cx-sx,cy-sy) or 1
        ux,uy=(cx-sx)/dd,(cy-sy)/dd
        rally=[sx+ux*8,sy+uy*8]
        thr=[e for e in en if e['type'] not in ZB and e['type'] not in IGN and H(e['x']-sx,e['y']-sy)<32]
        pull=len(thr)>=8 and len(mar)+4*len(bk)<len(thr)*0.5 and gl<9000
        stim_ok=s.stim and gl>s.stim+2300 and gl-s.ls>250
        if thr:
            t=min(thr,key=lambda e:H(e['x']-sx,e['y']-sy))
            who=[u['tag'] for u in mar]
            if pull:
                who+=[u['tag'] for u in scv]
            if who:
                cmds.append({'ability':23,'units':who[:256],'point':[t['x'],t['y']]})
            if stim_ok:
                g=[u['tag'] for u in mar if u['health']>40 and H(u['x']-t['x'],u['y']-t['y'])<14]
                if len(g)>=6:
                    cmds.append({'ability':380,'units':g[:256]})
                    s.ls=gl
            for b in bk:
                if b['build']>=1 and b['health']<380 and not pull:
                    rp=[u for u in scv if not any(a in (319,321,322,323,324,318,320) for a in u['orders'])]
                    rp.sort(key=lambda u:H(u['x']-b['x'],u['y']-b['y']))
                    if rp:
                        cmds.append({'ability':316,'units':[u['tag'] for u in rp[:3]],'target':b['tag']})
        if bk and gl-s.ll>=64:
            s.ll=gl
            free_m=list(mar)
            for b in bk:
                if b['build']<1 or not free_m:
                    continue
                free_m.sort(key=lambda u:H(u['x']-b['x'],u['y']-b['y']))
                g=[u['tag'] for u in free_m[:4] if H(u['x']-b['x'],u['y']-b['y'])<14]
                if g:
                    cmds.append({'ability':1,'units':g,'target':b['tag']})
                    free_m=free_m[4:]
        if not pull:
            hubs=[c for c in cc if c['build']>=1]
            near=[u for u in mins if any(H(u['x']-c['x'],u['y']-c['y'])<12 for c in hubs)]
            idle=[u for u in scv if not u['orders']]
            if near:
                for u in idle[:30]:
                    mt=min(near,key=lambda v:H(v['x']-u['x'],v['y']-u['y']))
                    cmds.append({'ability':295,'units':[u['tag']],'target':mt['tag']})
        tlr=None
        if not tl and gl>3000 and gl-s.tlt>400 and len(rax)>=3 and m>=50 and vg>=25:
            for r in rax:
                if r['build']>=1 and not r['orders'] and not r['addon']:
                    tlr=r
                    break
            if tlr:
                cmds.append({'ability':421,'units':[tlr['tag']]})
                s.tlt=gl
                m-=50
        for t in tl:
            if t['build']>=1 and not t['orders'] and gl-s.lrs>40:
                if not s.stim and vg>=100 and m>=100:
                    cmds.append({'ability':730,'units':[t['tag']]})
                    s.stim=gl
                    s.lrs=gl
                    vg-=100
                    m-=100
                elif s.stim and not s.shd and vg>=100 and m>=100:
                    cmds.append({'ability':731,'units':[t['tag']]})
                    s.shd=True
                    s.lrs=gl
                    vg-=100
                    m-=100
        for e in eb:
            if e['build']>=1 and not e['orders'] and s.stim and vg>=100 and m>=100 and gl-s.lrs>40:
                if not s.wp:
                    cmds.append({'ability':652,'units':[e['tag']]})
                    s.wp=True
                    s.lrs=gl
                    vg-=100
                    m-=100
                elif not s.ar:
                    cmds.append({'ability':656,'units':[e['tag']]})
                    s.ar=True
                    s.lrs=gl
                    vg-=100
                    m-=100
        for r in rax:
            if r is tlr:
                continue
            if r['build']>=1 and len(r['orders'])<2 and m>=50 and f>=1:
                cmds.append({'ability':560,'units':[r['tag']]})
                m-=50
                f-=1
        cap=16 if (len(rax)<2 and gl<4000) else 22
        for c in cc:
            if c['build']>=1 and len(c['orders'])<2 and m>=50 and f>=1 and len(scv)<cap*len(cc):
                cmds.append({'ability':524,'units':[c['tag']]})
                m-=50
                f-=1
        builders=[u for u in scv if any(a in (319,321,318,322,323,324,320) for a in u['orders'])]
        pdep=sum(1 for u in builders if 319 in u['orders'])+sum(1 for d in dep if d['build']<1)
        prax=sum(1 for u in builders if 321 in u['orders'])+sum(1 for r in rax if r['build']<1)
        pcc=sum(1 for u in builders if 318 in u['orders'])+sum(1 for c in cc if c['build']<1)
        peb=sum(1 for u in builders if 322 in u['orders'])+sum(1 for e in eb if e['build']<1)
        ptu=sum(1 for u in builders if 323 in u['orders'])+sum(1 for e in tur if e['build']<1)
        pbk=sum(1 for u in builders if 324 in u['orders'])+sum(1 for e in bk if e['build']<1)
        free=[u for u in scv if u not in builders]
        if free and not pull and gl-s.lg>100:
            for r in ref:
                if r['build']>=1 and r['assigned']<3:
                    fs=sorted(free,key=lambda u:H(u['x']-r['x'],u['y']-r['y']))
                    g=[u['tag'] for u in fs[:3-r['assigned']]]
                    if g:
                        cmds.append({'ability':295,'units':g,'target':r['tag']})
                        s.lg=gl
                    break
        if free and not pull:
            target=5 if gl>3000 else 3
            ab=None
            need=2+2*len(rax)+4*len(cc)
            want=1 if gl<4500 else 2
            if o['food_cap']<200 and ((pdep==0 and m>=100 and f<=need+2) or (pdep<2 and m>=250 and f<=need) or (pdep<3 and m>=600)):
                ab=319
            elif len(rax)<target and prax<(3 if m>=400 else 2 if m>=250 else 1) and m>=150 and any(d['build']>=1 for d in dep) and gl-s.lx>60:
                ab=321
                s.lx=gl
            elif len(bk)<3 and pbk==0 and m>=100 and any(r['build']>=1 for r in rax) and len(rax)>=2 and gl-s.lb>120:
                ab=324
                s.lb=gl
            elif len(ref)<want and m>=75 and len(rax)>=2 and gl-s.lr>300:
                ab=320
                s.lr=gl
            elif s.muta and eb and eb[0]['build']>=1 and len(tur)<5 and ptu==0 and m>=100 and gl-s.lt>300:
                ab=323
                s.lt=gl
            elif not eb and peb==0 and m>=125 and len(rax)>=4 and gl>3500 and gl-s.ld>400:
                ab=322
                s.ld=gl
            elif len(cc)<3 and pcc==0 and m>=400 and mine_ex and len(rax)>=5 and len(mar)>=20:
                ab=318
            if ab==318:
                ex=mine_ex[min(len(cc)-1,len(mine_ex)-1)] if len(cc)>0 else mine_ex[0]
                px,py=ex
                b=min(free,key=lambda u:H(u['x']-px,u['y']-py))
                cmds.append({'ability':318,'units':[b['tag']],'point':[px,py]})
            elif ab==320:
                gs=[u for u in U if u['alliance']=='Neutral' and u['type'] in GEY and H(u['x']-sx,u['y']-sy)<14 and not any(H(u['x']-r['x'],u['y']-r['y'])<2 for r in ref)]
                if gs:
                    g=min(gs,key=lambda u:H(u['x']-sx,u['y']-sy))
                    b=min(free,key=lambda u:H(u['x']-g['x'],u['y']-g['y']))
                    cmds.append({'ability':320,'units':[b['tag']],'target':g['tag']})
            elif ab==324:
                px,py=s.bunker_pos(sx,sy,ux,uy,me,mins)
                b=min(free,key=lambda u:H(u['x']-px,u['y']-py))
                cmds.append({'ability':324,'units':[b['tag']],'point':[px,py]})
            elif ab==323 and base_m:
                mx=sum(u['x'] for u in base_m)/len(base_m)
                my=sum(u['y'] for u in base_m)/len(base_m)
                k=s.ci%5-2
                s.ci+=1
                px=round(sx+(mx-sx)*0.7)+k*2
                py=round(sy+(my-sy)*0.7)+(k%2)*2
                b=min(free,key=lambda u:H(u['x']-px,u['y']-py))
                cmds.append({'ability':323,'units':[b['tag']],'point':[px,py]})
            elif ab and ab!=323:
                dx,dy=s.cands[s.ci%len(s.cands)]
                s.ci+=1
                if ab==319:
                    px,py=round(sx+dx),round(sy+dy)
                else:
                    px,py=int(sx+dx)+0.5,int(sy+dy)+0.5
                b=min(free,key=lambda u:H(u['x']-px,u['y']-py))
                cmds.append({'ability':ab,'units':[b['tag']],'point':[px,py]})
        vis={u['tag'] for u in U}
        for e in en:
            if e['type'] in STR:
                s.mem[e['tag']]=(e['x'],e['y'])
        cxm=cym=0
        if mar:
            cxm=sum(u['x'] for u in mar)/len(mar)
            cym=sum(u['y'] for u in mar)/len(mar)
            for t in list(s.mem):
                if t not in vis:
                    x,y=s.mem[t]
                    if any(H(u['x']-x,u['y']-y)<7 for u in mar):
                        del s.mem[t]
        if not thr:
            if len(mar)>=36:
                s.go=True
            elif len(mar)<12:
                s.go=False
            if mar:
                if s.go:
                    if stim_ok and len(mar)>=10 and any(e['type'] not in IGN and H(e['x']-cxm,e['y']-cym)<12 for e in en):
                        cmds.append({'ability':380,'units':[u['tag'] for u in mar if u['health']>40][:256]})
                        s.ls=gl
                    st=[e for e in en if e['type'] in STR]
                    pt=None
                    if st:
                        t=min(st,key=lambda e:H(e['x']-cxm,e['y']-cym))
                        pt=[t['x'],t['y']]
                    elif s.mem:
                        pt=list(min(s.mem.values(),key=lambda p:H(p[0]-cxm,p[1]-cym)))
                    elif en:
                        t=min(en,key=lambda e:H(e['x']-cxm,e['y']-cym))
                        pt=[t['x'],t['y']]
                    if pt:
                        cmds.append({'ability':23,'units':[u['tag'] for u in mar][:256],'point':[pt[0],pt[1]]})
                    else:
                        pts=[tuple(p) for p in enst]+[tuple(p) for p in s.exp if H(p[0]-sx,p[1]-sy)>20]
                        pts=list(dict.fromkeys(pts)) or [(cx,cy)]
                        for p in pts:
                            if any(H(u['x']-p[0],u['y']-p[1])<9 for u in mar):
                                s.vis.add(p)
                        un=[p for p in pts if p not in s.vis]
                        if not un:
                            s.vis.clear()
                            un=pts
                        un.sort(key=lambda p:H(p[0]-cxm,p[1]-cym))
                        k=max(1,min(len(un),len(mar)//6,8))
                        ms=sorted(u['tag'] for u in mar)
                        for j in range(k):
                            g=ms[j::k]
                            if g:
                                cmds.append({'ability':23,'units':g[:256],'point':[un[j][0],un[j][1]]})
                else:
                    fr=[u['tag'] for u in mar if H(u['x']-rally[0],u['y']-rally[1])>7 and not u['orders']]
                    if fr:
                        cmds.append({'ability':23,'units':fr[:256],'point':rally})
        out=[]
        for c in cmds:
            if not c.get('units'):
                continue
            if 'point' in c:
                try:
                    px=float(c['point'][0]); py=float(c['point'][1])
                except Exception:
                    continue
                if px!=px or py!=py:
                    continue
                px=min(max(px,bx0+2.0),bx1-3.0)
                py=min(max(py,by0+2.0),by1-3.0)
                c['point']=[px,py]
            out.append(c)
        return out[:64]
