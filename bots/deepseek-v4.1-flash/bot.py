import math

CCS = (18, 132, 134)
DEPTS = (19, 47)
RAXES = (21, 46)
STRUCT = frozenset([18, 132, 134, 19, 47, 20, 21, 46, 22, 23, 24, 25, 26,
                    27, 28, 29, 30, 31, 5, 6, 37, 38, 39, 40, 41, 42, 59,
                    60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72,
                    86, 100, 101, 89, 90, 91, 92, 93, 94, 95, 96, 97, 98,
                    99, 102, 88, 1910])
RADS = {18: 2.6, 132: 2.6, 134: 2.6, 19: 1.6, 47: 1.6, 20: 1.7, 21: 2.2,
        46: 2.2, 22: 1.9, 23: 1.6, 24: 1.9, 27: 2.2, 28: 2.2, 29: 1.9,
        30: 1.9, 31: 1.7, 5: 1.4, 6: 1.4, 37: 1.4, 38: 1.4, 39: 1.4,
        40: 1.4, 41: 1.4, 42: 1.4}
BABS = (319, 320, 321, 322, 323, 324)


class BotAI:
    def __init__(self):
        self.pend = {}
        self.constr = {}
        self.busy = set()
        self.cd = {}
        self.slot = {}
        self.known = {}
        self.eb = None
        self.lasta = {}
        self.gas = set()
        self.t = {}
        self.push = False

    def on_step(self, obs):
        out = []
        try:
            self.run(obs, out)
        except Exception:
            pass
        return out[:64]

    def run(self, obs, out):
        loop = int(obs.get('game_loop') or 0)
        units = obs.get('units') or []
        own = [u for u in units if u.get('alliance') == 'Self']
        if not own:
            return
        foes = [u for u in units if u.get('alliance') == 'Enemy']
        neus = [u for u in units if u.get('alliance') == 'Neutral']
        mins = int(obs.get('minerals') or 0)
        gas = int(obs.get('vespene') or 0)
        fu = int(obs.get('food_used') or 0)
        fc = int(obs.get('food_cap') or 0)
        bb = obs.get('bounds') or [0.0, 0.0, 200.0, 200.0]
        X1 = float(bb[0]); Y1 = float(bb[1])
        X2 = float(bb[2]); Y2 = float(bb[3])
        st = obs.get('start') or [X1 + 20.0, Y1 + 20.0]
        SX = float(st[0]); SY = float(st[1])
        ccs = [u for u in own if u['type'] in CCS]
        HX = SX; HY = SY
        if ccs:
            mc = min(ccs, key=lambda u: (float(u['x']) - SX) ** 2 +
                     (float(u['y']) - SY) ** 2)
            HX = float(mc['x']); HY = float(mc['y'])
        if self.eb is None:
            bd = -1.0; bst = None
            for q in (obs.get('starts') or []):
                d = (float(q[0]) - HX) ** 2 + (float(q[1]) - HY) ** 2
                if d > bd:
                    bd = d; bst = [float(q[0]), float(q[1])]
            self.eb = bst if bst else [HX, HY]
        EX = self.eb[0]; EY = self.eb[1]
        fang = math.atan2(EY - HY, EX - HX)
        bang = fang + math.pi

        byt = {}
        for u in own:
            byt[u['tag']] = u
        alive = set(byt.keys())
        self.busy &= alive
        self.gas &= alive
        for s in list(self.constr):
            t = self.constr[s]
            u = byt.get(t)
            if u is None or u.get('build', 1.0) >= 0.999 or s not in alive:
                del self.constr[s]
                self.busy.discard(s)
        claimed = set(self.constr.values())
        for k in list(self.pend):
            px, py, t0, rad, stag, tys = self.pend[k]
            if stag not in alive:
                del self.pend[k]; self.busy.discard(stag)
                continue
            if k.startswith('ad'):
                u = byt.get(stag)
                if u is not None and (u.get('addon') or 0):
                    del self.pend[k]
                elif loop - t0 > 400:
                    del self.pend[k]
                continue
            hit = None
            for u in own:
                if u['type'] in tys and u['tag'] not in claimed and \
                        (float(u['x']) - px) ** 2 + \
                        (float(u['y']) - py) ** 2 < (rad + 2.5) ** 2:
                    hit = u
                    break
            if hit is not None:
                del self.pend[k]
                self.constr[stag] = hit['tag']
                claimed.add(hit['tag'])
                continue
            u = byt.get(stag)
            oo = (u.get('orders') or []) if u is not None else []
            if loop - t0 > 30 and not any(x in BABS for x in oo):
                del self.pend[k]; self.busy.discard(stag)
                self.cd[k] = loop
                continue
            if loop - t0 > 1200:
                del self.pend[k]; self.busy.discard(stag)

        scvs = [u for u in own if u['type'] == 45]
        used = set()
        obst = []
        for u in own:
            r = RADS.get(u['type'])
            if r:
                obst.append((float(u['x']), float(u['y']), r))
        for p in self.pend.values():
            if p[0] < 9000.0:
                obst.append((p[0], p[1], p[3]))
        for u in neus:
            obst.append((float(u['x']), float(u['y']), 1.8))

        def free(px, py, rad):
            if px < X1 + rad + 0.8 or px > X2 - rad - 0.8:
                return False
            if py < Y1 + rad + 0.8 or py > Y2 - rad - 0.8:
                return False
            for qx, qy, qr in obst:
                if (px - qx) ** 2 + (py - qy) ** 2 < (rad + qr + 0.8) ** 2:
                    return False
            return True

        def spot(rad, key):
            s = self.slot.get(key, 0)
            d = 3.0
            while d <= 16.0:
                k = 0
                while k <= 24:
                    if k == 0:
                        angs = (bang + s * 0.13,)
                    else:
                        angs = (bang + s * 0.13 + k * 0.25,
                                bang + s * 0.13 - k * 0.25)
                    for a in angs:
                        px = HX + d * math.cos(a)
                        py = HY + d * math.sin(a)
                        if free(px, py, rad):
                            return (px, py)
                    k += 1
                d += 1.0
            self.slot[key] = s + 1
            return None

        def pick(px, py):
            best = None; bd = 1e18
            for w in scvs:
                if w['tag'] in used or w['tag'] in self.busy:
                    continue
                oo = w.get('orders') or []
                if any(x in BABS for x in oo):
                    continue
                dd = (float(w['x']) - px) ** 2 + (float(w['y']) - py) ** 2
                if dd < bd:
                    bd = dd; best = w
            return best

        def bld(key, ab, tys, rad, cost, cd=8, target=None, gc=0):
            nonlocal mins, gas
            if key in self.pend:
                return False
            if loop - self.cd.get(key, -99999) < cd:
                return False
            if mins < cost or gas < gc:
                return False
            if target is not None:
                px = float(target['x']); py = float(target['y'])
                tg = target['tag']
            else:
                p = spot(rad, key)
                if p is None:
                    return False
                px = p[0]; py = p[1]; tg = None
            w = pick(px, py)
            if w is None:
                return False
            d = {'ability': ab, 'units': [w['tag']]}
            if tg is not None:
                d['target'] = tg
            else:
                d['point'] = [px, py]
            out.append(d)
            used.add(w['tag'])
            self.busy.add(w['tag'])
            self.cd[key] = loop
            self.pend[key] = (px, py, loop, rad, w['tag'], tys)
            obst.append((px, py, rad))
            mins -= cost
            gas -= gc
            return True

        # ---- supply depots ----
        pd = sum(1 for k in self.pend if k.startswith('dep'))
        if pd < 3 and (fc - fu) <= 6 + 8 * pd:
            bld('dep%d' % pd, 319, DEPTS, 1.6, 100, cd=3)

        # ---- barracks ----
        rax = [u for u in own if u['type'] in RAXES]
        nrax = len(rax) + sum(1 for k in self.pend if k.startswith('rax'))
        want = 0
        if loop > 350:
            want = 1
        if loop > 1900:
            want = 2
        if loop > 3600:
            want = 3
        if loop > 5600:
            want = 4
        if loop > 7600:
            want = 5
        if nrax < want and mins >= 150:
            bld('rax%d' % nrax, 321, RAXES, 2.2, 150, cd=6)

        # ---- refineries ----
        refs = [u for u in own if u['type'] == 20]
        nref = len(refs) + sum(1 for k in self.pend if k.startswith('ref'))
        wref = 0
        if loop > 700:
            wref = 1
        if loop > 2600:
            wref = 2
        if nref < wref and mins >= 75:
            cand = []
            for g in neus:
                if (g.get('vespene_contents') or 0) <= 0:
                    continue
                gx = float(g['x']); gy = float(g['y'])
                if (gx - HX) ** 2 + (gy - HY) ** 2 > 400.0:
                    continue
                taken = False
                for r in refs:
                    if (float(r['x']) - gx) ** 2 + \
                            (float(r['y']) - gy) ** 2 < 36.0:
                        taken = True
                        break
                if not taken:
                    for p in self.pend.values():
                        if (p[0] - gx) ** 2 + (p[1] - gy) ** 2 < 36.0:
                            taken = True
                            break
                if taken:
                    continue
                cand.append(g)
            if cand:
                g = min(cand, key=lambda q: (float(q['x']) - HX) ** 2 +
                        (float(q['y']) - HY) ** 2)
                bld('ref%d' % nref, 320, (20,), 1.7, 75, cd=10, target=g)

        # ---- addons ----
        raxok = [u for u in rax if u.get('build', 1.0) >= 0.999]
        tlset = set(u['tag'] for u in own if u['type'] in (37, 39, 41))
        have_tl = bool(tlset) or any(u['type'] == 5 for u in own)
        if raxok and not any(k.startswith('ad') for k in self.pend):
            for r in sorted(raxok, key=lambda u: u['tag']):
                if r['tag'] in used or (r.get('addon') or 0) or \
                        (r.get('orders') or []):
                    continue
                key = 'ad%d' % r['tag']
                if loop - self.cd.get(key, -99999) < 40:
                    continue
                if have_tl:
                    if gas < 50 or mins < 50:
                        continue
                    ab = 422; gc = 50
                else:
                    if gas < 25 or mins < 50:
                        continue
                    ab = 421; gc = 25
                out.append({'ability': ab, 'units': [r['tag']]})
                used.add(r['tag'])
                self.cd[key] = loop
                self.pend[key] = (9999.0, 9999.0, loop, 0.0, r['tag'], (0,))
                mins -= 50
                gas -= gc
                break

        army = [u for u in own if u['type'] in (48, 51)]
        nm = sum(1 for u in army if u['type'] == 51)

        # ---- SCVs ----
        qs = 0
        for c in ccs:
            for o in (c.get('orders') or []):
                if o == 524:
                    qs += 1
        wcap = 22 if len(ccs) < 2 else 32
        if mins >= 50 and fu < fc and len(scvs) + qs < wcap and \
                loop - self.t.get('scv', -99) >= 4:
            for c in ccs:
                if c['tag'] in used:
                    continue
                oo = c.get('orders') or []
                nq = sum(1 for o in oo if o == 524)
                if nq >= 2:
                    continue
                d = {'ability': 524, 'units': [c['tag']]}
                if oo:
                    d['queue'] = True
                out.append(d)
                used.add(c['tag'])
                self.t['scv'] = loop
                mins -= 50
                fu += 1
                break

        # ---- army production ----
        for r in raxok:
            if len(out) >= 58:
                break
            if r['tag'] in used:
                continue
            o = r.get('orders') or []
            if any(x in (421, 422) for x in o):
                continue
            if len(o) >= 2:
                continue
            if loop - self.t.get('r%d' % r['tag'], -9999) < 6:
                continue
            if fu >= fc:
                continue
            ad = r.get('addon') or 0
            if ad and ad in tlset and mins >= 100 and gas >= 25 and \
                    fu + 2 <= fc and nm * 2 <= len(army) + 2:
                ab = 563; cm = 100; cg = 25; fs = 2
            elif mins >= 50 and fu + 1 <= fc:
                ab = 560; cm = 50; cg = 0; fs = 1
            else:
                continue
            d = {'ability': ab, 'units': [r['tag']]}
            if o:
                d['queue'] = True
            out.append(d)
            used.add(r['tag'])
            self.t['r%d' % r['tag']] = loop
            mins -= cm
            gas -= cg
            fu += fs

        # ---- gas workers ----
        for t in list(self.gas):
            u = byt.get(t)
            if u is None:
                self.gas.discard(t)
                continue
            oo = u.get('orders') or []
            if not oo or (295 not in oo and 296 not in oo):
                self.gas.discard(t)
        refok = [u for u in refs if u.get('build', 1.0) >= 0.999]
        need = 3 * len(refok)
        if refok and len(self.gas) < need:
            for w in scvs:
                if len(self.gas) >= need or len(out) >= 62:
                    break
                if w['tag'] in used or w['tag'] in self.gas:
                    continue
                wx = float(w['x']); wy = float(w['y'])
                g = min(refok, key=lambda q: (float(q['x']) - wx) ** 2 +
                        (float(q['y']) - wy) ** 2)
                out.append({'ability': 295, 'units': [w['tag']],
                            'target': g['tag']})
                self.gas.add(w['tag'])
                used.add(w['tag'])

        # ---- army control ----
        if army:
            ax = sum(float(u['x']) for u in army) / len(army)
            ay = sum(float(u['y']) for u in army) / len(army)
        else:
            ax = HX; ay = HY
        n_ar = len(army)
        if not self.push and (n_ar >= 14 or (loop > 12000 and n_ar >= 9)):
            self.push = True
        if self.push and n_ar < 4:
            self.push = False
        home_e = [e for e in foes if (float(e['x']) - HX) ** 2 +
                  (float(e['y']) - HY) ** 2 < 625.0]
        RX0 = HX + 8.0 * math.cos(fang)
        RY0 = HY + 8.0 * math.sin(fang)
        tgt = None
        if army:
            near = [e for e in foes if (float(e['x']) - ax) ** 2 +
                    (float(e['y']) - ay) ** 2 < 144.0]
            if home_e:
                e = min(home_e, key=lambda q: (float(q['x']) - HX) ** 2 +
                        (float(q['y']) - HY) ** 2)
                tgt = ('t', e['tag'])
            elif self.push:
                if near:
                    e = min(near, key=lambda q: (float(q['x']) - ax) ** 2 +
                            (float(q['y']) - ay) ** 2)
                    tgt = ('t', e['tag'])
                elif self.known:
                    k = min(self.known, key=lambda kk:
                            (self.known[kk][0] - ax) ** 2 +
                            (self.known[kk][1] - ay) ** 2)
                    tgt = ('p', self.known[k][0], self.known[k][1])
                else:
                    tgt = ('p', EX, EY)
            else:
                re = [e for e in near if (float(e['x']) - RX0) ** 2 +
                      (float(e['y']) - RY0) ** 2 < 225.0]
                if re:
                    e = min(re, key=lambda q: (float(q['x']) - ax) ** 2 +
                            (float(q['y']) - ay) ** 2)
                    tgt = ('t', e['tag'])
                elif (ax - RX0) ** 2 + (ay - RY0) ** 2 > 49.0:
                    tgt = ('p', RX0, RY0)
        if tgt is not None:
            if tgt[0] == 't':
                sig = ('t', tgt[1])
            else:
                sig = ('p', int(tgt[1] / 3.0), int(tgt[2] / 3.0))
            grp = []
            for u in army:
                if u['tag'] in used:
                    continue
                pv = self.lasta.get(u['tag'])
                if pv is not None and pv[0] == sig and loop - pv[1] < 30:
                    continue
                grp.append(u)
            for i in range(0, len(grp), 100):
                part = grp[i:i + 100]
                d = {'ability': 23, 'units': [u['tag'] for u in part]}
                if tgt[0] == 't':
                    d['target'] = tgt[1]
                else:
                    d['point'] = [tgt[1], tgt[2]]
                out.append(d)
                for u in part:
                    self.lasta[u['tag']] = (sig, loop)
            if loop % 64 == 0:
                keep = set(u['tag'] for u in army)
                for k in list(self.lasta):
                    if k not in keep:
                        del self.lasta[k]

        # ---- enemy structure memory ----
        vis = set()
        for e in foes:
            if e['type'] in STRUCT:
                self.known[e['tag']] = (float(e['x']), float(e['y']), loop)
                vis.add(e['tag'])
        for k in list(self.known):
            kx, ky, t0 = self.known[k]
            if k in vis:
                continue
            if loop - t0 > 5000:
                del self.known[k]
                continue
            for u in army:
                if (float(u['x']) - kx) ** 2 + \
                        (float(u['y']) - ky) ** 2 < 121.0:
                    del self.known[k]
                    break

        # ---- mining ----
        minr = [u for u in neus if (u.get('mineral_contents') or 0) > 0]
        if minr and len(out) < 62:
            grp = {}
            for w in scvs:
                if w['tag'] in used or w['tag'] in self.busy or \
                        w['tag'] in self.gas:
                    continue
                if w.get('orders'):
                    continue
                wx = float(w['x']); wy = float(w['y'])
                m = min(minr, key=lambda q: (float(q['x']) - wx) ** 2 +
                        (float(q['y']) - wy) ** 2)
                grp.setdefault(m['tag'], []).append(w['tag'])
            for mt in list(grp)[:16]:
                if len(out) >= 64:
                    break
                out.append({'ability': 295, 'units': grp[mt][:200],
                            'target': mt})
