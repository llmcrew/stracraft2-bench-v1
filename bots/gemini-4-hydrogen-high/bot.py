import math


MINERALS = {146, 147, 341, 483, 665, 666, 796, 797, 884, 885, 886, 887, 1996, 1997, 1998}
GEYSERS = {342, 343, 344, 608, 880, 881}
REFINERIES = {20, 1943}
CCS = {18, 132, 130}
DEPOTS = {19, 47}
PROD_ADDON = {21, 27, 28}
SIZE_3X3 = {21, 22, 24, 27, 28, 29}
SIZE_2X2 = {19, 47, 23, 37, 38, 39, 40, 41, 42}
BUILD_ABS = {318, 319, 320, 321, 322, 323, 324, 328, 329, 331}
AB_TO_TYPES = {
    318: CCS,
    319: DEPOTS,
    320: REFINERIES,
    321: {21, 46},
    322: {22},
    323: {23},
    324: {24},
    328: {27, 43},
    329: {28, 44},
    331: {29},
}
FLYING_STRUCTS = {36, 43, 44, 46, 134}
ENEMY_STRUCTS = {
    18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 36, 37, 38, 39, 40, 41, 42, 43, 44, 46, 47, 130, 132, 134, 1943,
    59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 133, 1910, 1994,
    86, 88, 89, 90, 91, 92, 93, 94, 95, 96, 97, 98, 99, 100, 101, 102, 139, 140, 142, 504, 901, 1995,
}
COMBAT_TYPES = {48, 49, 50, 51, 52, 53, 32, 33, 34, 35, 54, 55, 56, 57, 484, 498, 500, 689, 734, 692}
BIO_TYPES = {48, 51, 49}
ARMY_SUPPLY = {48: 1, 49: 1, 51: 2, 32: 3, 33: 3, 54: 2, 34: 2, 35: 2, 53: 2, 692: 3}
NON_THREAT = {151, 103, 12, 13, 14, 15, 16, 17, 106, 87, 137, 138, 85, 135, 733, 801, 830}
PASSIVE_STRUCTS = ENEMY_STRUCTS - {23, 24, 66, 98, 99, 130}
AIR_UNITS = {108, 112, 114, 106, 129, 78, 79, 80, 81, 82, 495, 496, 54, 55, 56, 57, 35, 689} | FLYING_STRUCTS
COMBAT_AIR = {108, 112, 114, 78, 79, 80, 495, 496, 55, 57, 35, 689}
MELEE_ENEMIES = {105, 9, 73, 76, 109, 289, 104, 84, 45}
CLOAK_INDICATORS = {55, 69, 76, 504, 502, 503, 498, 500, 115, 117, 118, 119}
MAX_HP = {
    18: 1500, 132: 1500, 130: 1500, 19: 400, 47: 400, 24: 400,
    21: 1000, 27: 1250, 28: 1300, 22: 850, 29: 750, 23: 250,
    32: 175, 33: 175, 53: 90, 34: 135, 35: 135, 52: 400,
}


def _dist(ax, ay, bx, by):
    return math.hypot(ax - bx, ay - by)


def _rot(dx, dy, deg):
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    return dx * c - dy * s, dx * s + dy * c


class BotAI:
    def __init__(self):
        self.init_done = False
        self.start = (0.0, 0.0)
        self.bounds = [0.0, 0.0, 200.0, 200.0]
        self.base_dir = (1.0, 0.0)
        self.min_clear = 5.95
        self.gey_clear = 6.85
        self.known_res = {}
        self.exp_spots = []
        self.enemy_starts = []
        self.unvisited_starts = []
        self.sweep_pts = []
        self.sweep_target = None
        self.sweep_since = 0
        self.enemy_blds = {}
        self.pending_builds = {}
        self.bad_spots = {}
        self.addon_tries = {}
        self.res_active = {}
        self.res_seen = set()
        self.done_upgrades = set()
        self.last_stim = {}
        self.last_kite = {}
        self.repair_assign = {}
        self.tank_idle_since = {}
        self.bunker_cargo = {}
        self.loading_bunker = {}
        self.prev_hp = {}
        self.last_cloak_pos = None
        self.last_scan_loop = -999
        self.seen_air = False
        self.seen_cloak = False
        self.committed_push = False
        self.last_gas_assign = -100
        self.scout_tag = None
        self.scout_sent = False
        self.scout_done = False
        self.nat_scout_tag = None
        self.nat_pts = []
        self.nat_idx = 0
        self.nat_step_loop = 0
        self.enemy_rush = None
        self.cc_tries = 0

    def _clamp(self, x, y):
        x1, y1, x2, y2 = self.bounds
        nx = min(max(float(x), x1 + 1.0), x2 - 1.5)
        ny = min(max(float(y), y1 + 1.0), y2 - 1.5)
        return [round(nx, 2), round(ny, 2)]

    def _make_sweep(self):
        x1, y1, x2, y2 = self.bounds
        w, h = x2 - x1, y2 - y1
        pts = [p[0] for p in self.exp_spots]
        pts.extend(
            (x1 + w * fx, y1 + h * fy)
            for fx in (0.12, 0.30, 0.50, 0.70, 0.88)
            for fy in (0.12, 0.30, 0.50, 0.70, 0.88)
        )
        self.sweep_pts = pts
        self.sweep_target = None

    def _init_map(self, obs, units):
        self.start = (float(obs["start"][0]), float(obs["start"][1]))
        self.bounds = [float(v) for v in obs["bounds"]]
        sx, sy = self.start
        self.enemy_starts = [
            (float(p[0]), float(p[1]))
            for p in obs.get("starts", [])
            if _dist(p[0], p[1], sx, sy) > 8.0
        ]
        self.unvisited_starts = list(self.enemy_starts)
        mins = [u for u in units if u["alliance"] == "Neutral" and u["type"] in MINERALS]
        geys = [u for u in units if u["alliance"] == "Neutral" and u["type"] in GEYSERS]
        near_m = [u for u in mins if _dist(u["x"], u["y"], sx, sy) < 12.0]
        near_g = [u for u in geys if _dist(u["x"], u["y"], sx, sy) < 12.0]
        if near_m:
            mx = sum(u["x"] for u in near_m) / len(near_m)
            my = sum(u["y"] for u in near_m) / len(near_m)
            dx, dy = sx - mx, sy - my
            n = math.hypot(dx, dy) or 1.0
            self.base_dir = (dx / n, dy / n)
            min_dm = min(_dist(u["x"], u["y"], sx, sy) for u in near_m)
            self.min_clear = max(5.5, min_dm - 0.05)
        if near_g:
            min_dg = min(_dist(u["x"], u["y"], sx, sy) for u in near_g)
            self.gey_clear = max(6.4, min_dg - 0.05)
        dx, dy = self.base_dir
        x1, y1, x2, y2 = self.bounds
        for ang in (0, 45, -45, 90, -90, 135, -135):
            rx, ry = _rot(dx, dy, ang)
            px = min(max(sx + rx * 27.0, x1 + 4.0), x2 - 4.0)
            py = min(max(sy + ry * 27.0, y1 + 4.0), y2 - 4.0)
            self.nat_pts.append((px, py))
        for r in mins + geys:
            self.known_res[r["tag"]] = {"tag": r["tag"], "x": r["x"], "y": r["y"], "type": r["type"]}
        self._rebuild_expansions(list(self.known_res.values()))
        self._make_sweep()
        self.init_done = True

    def _rebuild_expansions(self, res_list):
        clusters = []
        for r in res_list:
            rx, ry = r["x"], r["y"]
            placed = False
            for cl in clusters:
                if any(_dist(rx, ry, u["x"], u["y"]) < 12.0 for u in cl):
                    cl.append(r)
                    placed = True
                    break
            if not placed:
                clusters.append([r])
        sx, sy = self.start
        exps = []
        for cl in clusters:
            cmins = [u for u in cl if u["type"] in MINERALS]
            cgeys = [u for u in cl if u["type"] in GEYSERS]
            if len(cmins) < 4:
                continue
            cx = sum(u["x"] for u in cl) / len(cl)
            cy = sum(u["y"] for u in cl) / len(cl)
            d_home = _dist(cx, cy, sx, sy)
            if d_home < 14.0:
                continue
            mcx = sum(u["x"] for u in cmins) / len(cmins)
            mcy = sum(u["y"] for u in cmins) / len(cmins)
            bx0, by0 = math.floor(mcx), math.floor(mcy)
            cands = []
            for mc, gc in ((self.min_clear, self.gey_clear), (5.5, 6.3)):
                for ix in range(bx0 - 9, bx0 + 10):
                    px = ix + 0.5
                    for iy in range(by0 - 9, by0 + 10):
                        py = iy + 0.5
                        if any(_dist(px, py, u["x"], u["y"]) < mc for u in cmins):
                            continue
                        if any(_dist(px, py, u["x"], u["y"]) < gc for u in cgeys):
                            continue
                        score = sum(_dist(px, py, u["x"], u["y"]) for u in cmins)
                        cands.append((score, px, py))
                if cands:
                    break
            cands.sort()
            if cands:
                exps.append((d_home, [(x, y) for _, x, y in cands[:24]]))
        exps.sort(key=lambda t: t[0])
        self.exp_spots = [pts for _, pts in exps]

    def _update_intel(self, loop, self_units, enemies):
        sx, sy = self.start
        vis_enemy_tags = set()
        for e in enemies:
            vis_enemy_tags.add(e["tag"])
            if e["type"] in COMBAT_AIR:
                self.seen_air = True
            if e["type"] in CLOAK_INDICATORS:
                self.seen_cloak = True
                self.last_cloak_pos = (e["x"], e["y"], loop)
            if e["type"] in ENEMY_STRUCTS:
                self.enemy_blds[e["tag"]] = (e["x"], e["y"], e["type"], loop)
            if loop < 2600 and e["type"] in (89, 105):
                self.enemy_rush = "ling"
            elif loop < 5500 and e["type"] in (97, 110):
                self.enemy_rush = "roach"
            elif loop < 3800 and ((e["type"] in (21, 46) and _dist(e["x"], e["y"], sx, sy) < 55.0) or (e["type"] == 48 and _dist(e["x"], e["y"], sx, sy) < 42.0)):
                self.enemy_rush = "proxy_rax"
        for u in self_units:
            if u["type"] in COMBAT_TYPES or u["type"] == 45:
                prev = self.prev_hp.get(u["tag"])
                if prev is not None and u["health"] < prev and loop - self.last_stim.get(u["tag"], -999) > 32:
                    if not any(_dist(u["x"], u["y"], e["x"], e["y"]) < 12.5 for e in enemies if e["type"] not in NON_THREAT):
                        self.seen_cloak = True
                        self.last_cloak_pos = (u["x"], u["y"], loop)
        self.prev_hp = {u["tag"]: u["health"] for u in self_units}
        for tag in list(self.enemy_blds):
            if tag in vis_enemy_tags:
                continue
            ex, ey, _, _ = self.enemy_blds[tag]
            if any(_dist(u["x"], u["y"], ex, ey) < (7.5 if u["type"] in (35, 54) else 4.5) for u in self_units):
                del self.enemy_blds[tag]
        self.unvisited_starts = [
            p for p in self.unvisited_starts
            if not any(_dist(u["x"], u["y"], p[0], p[1]) < 6.5 for u in self_units)
        ]
        if loop < 3200 and not self.unvisited_starts and self.enemy_rush is None:
            if any(t in CCS for _, _, t, _ in self.enemy_blds.values()):
                if not any(t in (21, 46) and any(_dist(ex, ey, es[0], es[1]) < 26.0 for es in self.enemy_starts) for ex, ey, t, _ in self.enemy_blds.values()):
                    self.enemy_rush = "proxy_rax"
        self.sweep_pts = [
            p for p in self.sweep_pts
            if not any(_dist(u["x"], u["y"], p[0], p[1]) < 8.5 for u in self_units)
        ]
        if self.sweep_target not in self.sweep_pts:
            self.sweep_target = None

    def _boxes(self, self_blds):
        boxes = []
        for b in self_blds:
            t, bx, by = b["type"], b["x"], b["y"]
            if t in CCS:
                boxes.append((bx - 2.5, by - 2.5, bx + 2.5, by + 2.5))
            elif t in SIZE_3X3:
                boxes.append((bx - 1.5, by - 1.5, bx + 1.5, by + 1.5))
                if t in PROD_ADDON:
                    boxes.append((bx + 1.5, by - 1.5, bx + 3.5, by + 0.5))
            elif t in SIZE_2X2 or t in REFINERIES:
                boxes.append((bx - 1.0, by - 1.0, bx + 1.0, by + 1.0))
        for ab, px, py, _ in self.pending_builds.values():
            if ab in (319, 323):
                boxes.append((px - 1.0, py - 1.0, px + 1.0, py + 1.0))
            elif ab == 318:
                boxes.append((px - 2.5, py - 2.5, px + 2.5, py + 2.5))
            elif ab != 320:
                boxes.append((px - 1.5, py - 1.5, px + 1.5, py + 1.5))
                if ab in (321, 328, 329):
                    boxes.append((px + 1.5, py - 1.5, px + 3.5, py + 0.5))
        return boxes

    def _spot_free(self, cx, cy, half, addon, boxes, res_list, pad, loop):
        if self.bad_spots.get((cx, cy), -1) > loop:
            return False
        x1, y1, x2, y2 = self.bounds
        if cx - half < x1 + 2.0 or cx + half > x2 - 2.0 or cy - half < y1 + 2.0 or cy + half > y2 - 2.0:
            return False
        if addon and cx + 3.5 > x2 - 2.0:
            return False
        for r in res_list:
            if _dist(cx, cy, r["x"], r["y"]) < (3.8 if half > 1.2 else 3.2):
                return False
            if addon and _dist(cx + 2.5, cy - 0.5, r["x"], r["y"]) < 3.2:
                return False
        cboxes = [(cx - half, cy - half, cx + half, cy + half)]
        if addon:
            cboxes.append((cx + 1.5, cy - 1.5, cx + 3.5, cy + 0.5))
        for ax1, ay1, ax2, ay2 in cboxes:
            for bx1, by1, bx2, by2 in boxes:
                if not (ax2 + pad <= bx1 or ax1 - pad >= bx2 or ay2 + pad <= by1 or ay1 - pad >= by2):
                    return False
        return True

    def _find_spot(self, is_3x3, addon, boxes, res_list, loop, fwd=6.5, anchor=None):
        sx, sy = anchor if anchor is not None else self.start
        dx, dy = self.base_dir
        ax, ay = sx + dx * fwd, sy + dy * fwd
        half = 1.5 if is_3x3 else 1.0
        off = 0.5 if is_3x3 else 0.0
        ix0, iy0 = int(round(ax)), int(round(ay))
        cands = []
        for ix in range(ix0 - 14, ix0 + 15):
            cx = ix + off
            for iy in range(iy0 - 14, iy0 + 15):
                cy = iy + off
                d_start = _dist(cx, cy, sx, sy)
                if d_start < 4.5 or d_start > 19.0:
                    continue
                cands.append((_dist(cx, cy, ax, ay) + 0.15 * d_start, cx, cy))
        cands.sort()
        for pad in (0.85, 0.15):
            for _, cx, cy in cands:
                if self._spot_free(cx, cy, half, addon, boxes, res_list, pad, loop):
                    return (cx, cy)
        return None

    def _pick_builder(self, scvs, pt, used):
        best, bd = None, 1e9
        for s in scvs:
            if s["tag"] in used or s["tag"] == self.scout_tag or s["tag"] == self.nat_scout_tag:
                continue
            ords = s["orders"]
            if any(o in BUILD_ABS or o == 316 for o in ords):
                continue
            d = _dist(s["x"], s["y"], pt[0], pt[1])
            if len(ords) == 0:
                d -= 3.0
            if d < bd:
                bd, best = d, s
        return best

    def on_step(self, obs):
        units = obs.get("units", [])
        if not units:
            return []
        loop = int(obs.get("game_loop", 0))
        self_units = [u for u in units if u["alliance"] == "Self"]
        enemies = [u for u in units if u["alliance"] == "Enemy"]
        if not self.init_done:
            self._init_map(obs, units)
        mins_list = [u for u in units if u["alliance"] == "Neutral" and u["type"] in MINERALS]
        geys_list = [u for u in units if u["alliance"] == "Neutral" and u["type"] in GEYSERS]
        res_list = mins_list + geys_list
        added_res = False
        for r in res_list:
            if r["tag"] not in self.known_res:
                self.known_res[r["tag"]] = {"tag": r["tag"], "x": r["x"], "y": r["y"], "type": r["type"]}
                added_res = True
        if added_res:
            self._rebuild_expansions(list(self.known_res.values()))
            if not self.committed_push:
                self._make_sweep()
        self._update_intel(loop, self_units, enemies)

        by_tag = {u["tag"]: u for u in units}
        self_blds = [u for u in self_units if u["type"] not in COMBAT_TYPES and u["type"] not in (45, 268)]
        scvs = [u for u in self_units if u["type"] == 45]
        mules = [u for u in self_units if u["type"] == 268]
        ccs = [u for u in self_blds if u["type"] in CCS]
        ccs_done = [u for u in ccs if u["build"] >= 1.0]
        refs = [u for u in self_blds if u["type"] in REFINERIES]
        rax_all = [u for u in self_blds if u["type"] in (21, 46)]
        rax_done = [u for u in rax_all if u["build"] >= 1.0]
        fac_all = [u for u in self_blds if u["type"] in (27, 43)]
        fac_done = [u for u in fac_all if u["build"] >= 1.0]
        sp_all = [u for u in self_blds if u["type"] in (28, 44)]
        sp_done = [u for u in sp_all if u["build"] >= 1.0]
        ebays = [u for u in self_blds if u["type"] == 22]
        armories = [u for u in self_blds if u["type"] == 29]
        turrets = [u for u in self_blds if u["type"] == 23]
        depots = [u for u in self_blds if u["type"] in DEPOTS]
        depots_done = [d for d in depots if d["build"] >= 1.0]
        bunkers = [u for u in self_blds if u["type"] == 24]
        bunkers_done = [b for b in bunkers if b["build"] >= 1.0]

        cmds = []
        used = set()
        mins = int(obs["minerals"])
        gas = int(obs["vespene"])
        sup_free = int(obs["food_cap"]) - int(obs["food_used"])
        sx, sy = self.start
        dx, dy = self.base_dir

        bunker_tags = {b["tag"] for b in bunkers}
        for bt in list(self.bunker_cargo):
            if bt not in bunker_tags:
                del self.bunker_cargo[bt]
        for mtag in list(self.loading_bunker):
            btag, lx, ly, lloop, lhp = self.loading_bunker[mtag]
            if btag not in bunker_tags:
                del self.loading_bunker[mtag]
            elif mtag not in by_tag:
                bu = by_tag[btag]
                if lhp >= 18 and _dist(lx, ly, bu["x"], bu["y"]) < 2.8:
                    self.bunker_cargo[btag] = min(4, self.bunker_cargo.get(btag, 0) + 1)
                del self.loading_bunker[mtag]
            else:
                mu = by_tag[mtag]
                if loop - lloop > 180 and 1 not in mu["orders"]:
                    del self.loading_bunker[mtag]
                else:
                    self.loading_bunker[mtag] = (btag, mu["x"], mu["y"], lloop, mu["health"])

        for st in list(self.pending_builds):
            ab, px, py, sloop = self.pending_builds[st]
            tset = AB_TO_TYPES.get(ab, set())
            started = any(b["type"] in tset and b["build"] < 1.0 and _dist(b["x"], b["y"], px, py) < 2.2 for b in self_blds)
            if started:
                del self.pending_builds[st]
                continue
            su = by_tag.get(st)
            if su is None or su["alliance"] != "Self":
                del self.pending_builds[st]
                continue
            timeout = 360 if ab == 318 else 180
            if ab not in su["orders"] and loop - sloop >= 1:
                if ab != 320:
                    self.bad_spots[(px, py)] = loop + 320
                del self.pending_builds[st]
            elif loop - sloop > timeout:
                if ab != 320:
                    self.bad_spots[(px, py)] = loop + 320
                del self.pending_builds[st]
                cmds.append({"ability": 4, "units": [st]})
                used.add(st)

        for bt in list(self.res_active):
            ab = self.res_active[bt]
            bu = by_tag.get(bt)
            if bu is None:
                del self.res_active[bt]
                continue
            if ab in bu["orders"]:
                self.res_seen.add((bt, ab))
            else:
                if (bt, ab) in self.res_seen:
                    self.done_upgrades.add(ab)
                    self.res_seen.discard((bt, ab))
                del self.res_active[bt]

        for stag in list(self.repair_assign):
            ttag, aloop = self.repair_assign[stag]
            su = by_tag.get(stag)
            tu = by_tag.get(ttag)
            if su is None or tu is None or (316 not in su["orders"] and loop - aloop > 24):
                del self.repair_assign[stag]

        up_depots = [d["tag"] for d in depots if d["type"] == 19 and d["build"] >= 1.0 and len(d["orders"]) == 0 and d["tag"] not in used]
        if up_depots:
            cmds.append({"ability": 556, "units": up_depots[:256]})
            used.update(up_depots)

        for b in self_blds:
            if b["build"] >= 1.0 or b["type"] in (37, 38, 39, 40, 41, 42):
                continue
            if any(_dist(s["x"], s["y"], b["x"], b["y"]) < 4.5 and any(o in BUILD_ABS or o == 316 for o in s["orders"]) for s in scvs):
                continue
            if any(_dist(b["x"], b["y"], px, py) < 2.2 for _, px, py, _ in self.pending_builds.values()):
                continue
            scv = self._pick_builder(scvs, (b["x"], b["y"]), used)
            if scv:
                cmds.append({"ability": 1, "units": [scv["tag"]], "target": b["tag"]})
                used.add(scv["tag"])

        threat_enemies = [
            e for e in enemies
            if e["type"] not in NON_THREAT and any(_dist(e["x"], e["y"], c["x"], c["y"]) < 18.5 for c in ccs)
        ]

        pend_counts = {}
        for ab, _, _, _ in self.pending_builds.values():
            pend_counts[ab] = pend_counts.get(ab, 0) + 1

        if self.scout_tag is not None and self.scout_tag not in by_tag:
            self.scout_tag = None
            self.scout_done = True
        if not self.scout_sent and (len(depots) > 0 or len(scvs) >= 13) and self.unvisited_starts:
            scv = self._pick_builder(scvs, self.unvisited_starts[0], used)
            if scv:
                self.scout_tag = scv["tag"]
                self.scout_sent = True
        if self.scout_tag is not None and not self.scout_done:
            sc = by_tag.get(self.scout_tag)
            if sc and sc["tag"] not in used:
                if sc["health"] < 28 or not self.unvisited_starts or loop > 3100 or (len(self.enemy_blds) > 0 and loop > 2000):
                    self.scout_done = True
                    if mins_list:
                        m = min(mins_list, key=lambda x: _dist(sc["x"], sc["y"], x["x"], x["y"]))
                        cmds.append({"ability": 295, "units": [sc["tag"]], "target": m["tag"]})
                        used.add(sc["tag"])
                else:
                    tp = self._clamp(self.unvisited_starts[0][0], self.unvisited_starts[0][1])
                    if 16 not in sc["orders"] or loop % 32 == 0:
                        cmds.append({"ability": 16, "units": [sc["tag"]], "point": tp})
                    used.add(sc["tag"])

        has_near_exp = any(_dist(sx, sy, pts[0][0], pts[0][1]) < 48.0 for pts in self.exp_spots)
        if self.nat_scout_tag is not None:
            nsc = by_tag.get(self.nat_scout_tag)
            if nsc is None or has_near_exp or threat_enemies or nsc["health"] < 30 or self.nat_idx >= len(self.nat_pts) or loop >= 7000:
                if nsc and nsc["tag"] not in used and mins_list:
                    m = min(mins_list, key=lambda x: _dist(nsc["x"], nsc["y"], x["x"], x["y"]))
                    cmds.append({"ability": 295, "units": [nsc["tag"]], "target": m["tag"]})
                    used.add(nsc["tag"])
                self.nat_scout_tag = None
            elif nsc["tag"] not in used:
                np = self.nat_pts[self.nat_idx]
                if _dist(nsc["x"], nsc["y"], np[0], np[1]) < 4.5 or loop - self.nat_step_loop > 96:
                    self.nat_idx += 1
                    self.nat_step_loop = loop
                if self.nat_idx < len(self.nat_pts):
                    np = self.nat_pts[self.nat_idx]
                    if 16 not in nsc["orders"] or loop % 32 == 0:
                        cmds.append({"ability": 16, "units": [nsc["tag"]], "point": self._clamp(np[0], np[1])})
                    used.add(nsc["tag"])
        elif not has_near_exp and len(fac_all) >= 1 and not threat_enemies and self.nat_idx < len(self.nat_pts) and loop < 7000:
            nsc = self._pick_builder(scvs, self.nat_pts[self.nat_idx], used)
            if nsc:
                self.nat_scout_tag = nsc["tag"]
                self.nat_step_loop = loop

        num_oc = sum(1 for c in ccs if c["type"] == 132 or 1516 in c["orders"])
        if rax_done and num_oc < len(ccs):
            for c in ccs:
                if c["type"] == 18 and c["build"] >= 1.0 and len(c["orders"]) == 0 and c["tag"] not in used and mins >= 150:
                    cmds.append({"ability": 1516, "units": [c["tag"]]})
                    used.add(c["tag"])
                    mins -= 150
                    break

        ocs = [c for c in ccs_done if c["type"] == 132]
        if ocs:
            combat_units_tmp = [u for u in self_units if u["type"] in COMBAT_TYPES]
            for oc in ocs:
                if oc["tag"] in used or oc["energy"] < 50:
                    continue
                if self.seen_cloak and self.last_cloak_pos and loop - self.last_scan_loop >= 180:
                    cx, cy, cloop = self.last_cloak_pos
                    if loop - cloop < 220 and any(_dist(u["x"], u["y"], cx, cy) < 10.5 for u in combat_units_tmp + ccs):
                        cmds.append({"ability": 399, "units": [oc["tag"]], "point": self._clamp(cx, cy)})
                        used.add(oc["tag"])
                        self.last_scan_loop = loop
                        continue
                if self.seen_cloak and oc["energy"] < 100:
                    continue
                best_m, best_score = None, -1e9
                for m in mins_list:
                    d = _dist(m["x"], m["y"], oc["x"], oc["y"])
                    if d < 12.0:
                        sc = m.get("mineral_contents", 900) - d * 10.0
                        if sc > best_score:
                            best_score, best_m = sc, m
                if best_m is None and mins_list:
                    best_m = min(mins_list, key=lambda m: _dist(m["x"], m["y"], oc["x"], oc["y"]))
                if best_m:
                    cmds.append({"ability": 171, "units": [oc["tag"]], "target": best_m["tag"]})
                    used.add(oc["tag"])

        if loop % 400 == 0:
            self.cc_tries = 0
        boxes = self._boxes(self_blds)
        combat_units = [u for u in self_units if u["type"] in COMBAT_TYPES]
        eff_army_sup = max(sum(ARMY_SUPPLY.get(u["type"], 1) for u in combat_units), int(obs.get("food_army", 0)))
        tank_cnt = sum(1 for u in self_units if u["type"] in (32, 33))
        tank_prog = tank_cnt + sum(1 for f in fac_done if 591 in f["orders"])
        hold_proxy = self.enemy_rush == "proxy_rax" and tank_cnt < 2 and loop < 7200
        tank1_gas_res = 0
        if len(fac_all) >= 1 and tank_prog == 0:
            tank1_gas_res = 150 if any(f["addon"] == 0 for f in fac_all) else 125

        safe_exps = []
        for pts in self.exp_spots:
            if any(_dist(c["x"], c["y"], pts[0][0], pts[0][1]) < 8.0 for c in ccs):
                continue
            if any(_dist(ex, ey, pts[0][0], pts[0][1]) < 9.0 for ex, ey, _, _ in self.enemy_blds.values()):
                continue
            if any(_dist(e["x"], e["y"], pts[0][0], pts[0][1]) < 9.5 for e in enemies if e["type"] not in NON_THREAT):
                continue
            safe_exps.append(pts)

        need_army_exp = 20 if self.enemy_rush == "proxy_rax" else 8
        exp_ready = (tank_cnt >= 2 or (tank_cnt >= 1 and loop >= 7200)) if self.enemy_rush == "proxy_rax" else (tank_prog >= 1 or loop >= 4200)
        want_expand = (
            len(ccs) + pend_counts.get(318, 0) == 1
            and len(fac_all) >= 1
            and exp_ready
            and eff_army_sup >= need_army_exp
            and not threat_enemies
            and len(safe_exps) > 0
            and self.cc_tries < 12
        )
        saving_for_cc = want_expand and mins >= 160
        cc_res = 400 if saving_for_cc else 0
        inprog_depots = sum(1 for d in depots if d["build"] < 1.0) + pend_counts.get(319, 0)
        fcap = int(obs["food_cap"])
        dep_thresh = 9 if fcap >= 55 else (7 if fcap >= 31 else 4)
        if saving_for_cc and sup_free >= 3:
            dep_thresh = 2
        max_pend_depots = 2 if fcap >= 70 else 1
        want_depot = (fcap < 200) and (
            (len(depots) == 0 and len(scvs) >= 13)
            or (sup_free + inprog_depots * 8 <= dep_thresh)
        )

        def try_build(ab, is_3x3, addon, spot=None, fwd=6.5, anchor=None):
            nonlocal mins, gas
            if spot is None:
                spot = self._find_spot(is_3x3, addon, boxes, res_list, loop, fwd=fwd, anchor=anchor)
            if spot is None:
                return False
            scv = self._pick_builder(scvs, spot, used)
            if scv is None:
                return False
            pt = self._clamp(spot[0], spot[1])
            cmds.append({"ability": ab, "units": [scv["tag"]], "point": pt})
            used.add(scv["tag"])
            self.pending_builds[scv["tag"]] = (ab, spot[0], spot[1], loop)
            px, py = spot
            if ab in (319, 323):
                boxes.append((px - 1.0, py - 1.0, px + 1.0, py + 1.0))
            elif ab == 318:
                boxes.append((px - 2.5, py - 2.5, px + 2.5, py + 2.5))
            else:
                boxes.append((px - 1.5, py - 1.5, px + 1.5, py + 1.5))
                if ab in (321, 328, 329):
                    boxes.append((px + 1.5, py - 1.5, px + 3.5, py + 0.5))
            return True

        if want_depot and inprog_depots < max_pend_depots and mins >= 100:
            if try_build(319, False, False, fwd=4.0):
                mins -= 100

        if len(rax_all) + pend_counts.get(321, 0) == 0 and len(depots_done) > 0 and mins >= 150:
            if try_build(321, True, True, fwd=5.5):
                mins -= 150

        want_bunkers = 2 if self.enemy_rush in ("proxy_rax", "roach") else 1
        bunk_cnt = len(bunkers) + pend_counts.get(324, 0)
        if len(rax_done) >= 1 and bunk_cnt < want_bunkers and loop < 6500 and eff_army_sup < (22 if want_bunkers == 2 else 16) and mins >= 100:
            if bunk_cnt == 0 or len(fac_all) >= 1:
                bfwd = 3.5 if bunk_cnt == 0 else 6.0
                if try_build(324, True, False, fwd=bfwd):
                    mins -= 100
                    bunk_cnt += 1

        max_refs = 1
        if len(ccs) >= 2 or (len(fac_done) >= 1 and len(rax_all) >= 2 and gas < 150):
            max_refs = 2
        if len(ccs) >= 2 and len(sp_all) >= 1:
            max_refs = min(4, len(ccs) * 2)
        if len(rax_all) + pend_counts.get(321, 0) >= 1 and len(refs) + pend_counts.get(320, 0) < max_refs and mins - 75 >= cc_res:
            if len(refs) + pend_counts.get(320, 0) == 0 or (gas < 180 and (len(fac_done) >= 1 or len(ccs) >= 2)):
                avail_g = []
                for g in geys_list:
                    if any(_dist(g["x"], g["y"], c["x"], c["y"]) < 11.5 for c in ccs):
                        if not any(_dist(g["x"], g["y"], r["x"], r["y"]) < 1.5 for r in refs):
                            if not any(ab == 320 and _dist(g["x"], g["y"], px, py) < 1.5 for ab, px, py, _ in self.pending_builds.values()):
                                avail_g.append(g)
                if avail_g:
                    g = avail_g[0]
                    scv = self._pick_builder(scvs, (g["x"], g["y"]), used)
                    if scv:
                        cmds.append({"ability": 320, "units": [scv["tag"]], "target": g["tag"]})
                        used.add(scv["tag"])
                        self.pending_builds[scv["tag"]] = (320, g["x"], g["y"], loop)
                        mins -= 75

        want_ccs = 2 if (len(rax_done) >= 1 and len(fac_all) >= 1 and exp_ready and eff_army_sup >= need_army_exp and not threat_enemies) else 1
        if eff_army_sup >= 22 and len(ccs) >= 2 and not threat_enemies:
            want_ccs = 3
        if len(ccs) + pend_counts.get(318, 0) < want_ccs and mins >= 400 and len(rax_all) >= 1:
            placed_cc = False
            for pts in safe_exps:
                for px, py in pts:
                    if self._spot_free(px, py, 2.5, False, boxes, [], 0.2, loop):
                        if try_build(318, True, False, spot=(px, py)):
                            mins -= 400
                            placed_cc = True
                            self.cc_tries = 0
                            want_expand = False
                            saving_for_cc = False
                            cc_res = 0
                            break
                if placed_cc:
                    break
            if not placed_cc:
                self.cc_tries += 1

        safe_for_tech = (not threat_enemies) or eff_army_sup >= 6 or len(bunkers_done) >= 1
        rax_techlabs = [b for b in self_blds if b["type"] == 37]
        rax_reactors = [b for b in self_blds if b["type"] == 38]
        tl_cnt, re_cnt = len(rax_techlabs), len(rax_reactors)
        if safe_for_tech:
            for f in fac_done:
                if f["tag"] in used or f["addon"] != 0 or len(f["orders"]) > 0:
                    continue
                if self.addon_tries.get(f["tag"], 0) >= 3:
                    continue
                if mins - 50 >= cc_res and gas >= 25:
                    cmds.append({"ability": 454, "units": [f["tag"]]})
                    used.add(f["tag"])
                    self.addon_tries[f["tag"]] = self.addon_tries.get(f["tag"], 0) + 1
                    mins -= 50
                    gas -= 25

            need_tl_early = (self.enemy_rush == "roach" and len(fac_all) >= 1)
            for r in rax_done:
                if r["tag"] in used or r["addon"] != 0 or len(r["orders"]) > 0:
                    continue
                if self.addon_tries.get(r["tag"], 0) >= 3 or eff_army_sup < 4:
                    continue
                if not hold_proxy and tl_cnt == 0 and (len(rax_done) >= 2 or need_tl_early) and mins - 50 >= cc_res and gas - 25 >= (0 if need_tl_early else tank1_gas_res):
                    cmds.append({"ability": 421, "units": [r["tag"]]})
                    used.add(r["tag"])
                    self.addon_tries[r["tag"]] = self.addon_tries.get(r["tag"], 0) + 1
                    tl_cnt += 1
                    mins -= 50
                    gas -= 25
                elif (re_cnt < 2 or tl_cnt >= 1 or hold_proxy) and (len(rax_done) >= 2 or hold_proxy) and len(fac_all) >= 1 and mins - 50 >= cc_res and gas - 50 >= tank1_gas_res:
                    cmds.append({"ability": 422, "units": [r["tag"]]})
                    used.add(r["tag"])
                    self.addon_tries[r["tag"]] = self.addon_tries.get(r["tag"], 0) + 1
                    re_cnt += 1
                    mins -= 50
                    gas -= 50

        med_cnt = sum(1 for u in self_units if u["type"] == 54)
        vik_cnt = sum(1 for u in self_units if u["type"] in (34, 35))
        need_vik_fly = any(e["type"] in FLYING_STRUCTS for e in enemies) or any(t in FLYING_STRUCTS for _, _, t, _ in self.enemy_blds.values())
        need_vik_sweep = self.committed_push and not self.enemy_blds and not enemies and not self.unvisited_starts and loop > 8000 and vik_cnt < 1
        for sp in sp_done:
            if sp["tag"] in used:
                continue
            addon = by_tag.get(sp["addon"])
            max_q = 2 if (addon and addon["type"] == 42 and addon["build"] >= 1.0) else 1
            if len(sp["orders"]) >= max_q:
                continue
            if (self.seen_air or need_vik_fly or need_vik_sweep) and vik_cnt < (2 if need_vik_fly and not self.seen_air else (1 if need_vik_sweep and not self.seen_air else 4)) and (med_cnt >= 1 or vik_cnt < 2) and mins - 150 >= cc_res and gas >= 75 and sup_free >= 2:
                cmds.append({"ability": 624, "units": [sp["tag"]]})
                used.add(sp["tag"])
                mins -= 150
                gas -= 75
                sup_free -= 2
                vik_cnt += 1
            elif med_cnt < 5 and mins - 100 >= cc_res and gas >= 100 and sup_free >= 2:
                cmds.append({"ability": 620, "units": [sp["tag"]]})
                used.add(sp["tag"])
                mins -= 100
                gas -= 100
                sup_free -= 2

        max_tanks = 10 if eff_army_sup >= 30 else 8
        for f in fac_done:
            if f["tag"] in used or len(f["orders"]) > 0:
                continue
            addon = by_tag.get(f["addon"])
            if addon and addon["type"] == 39 and addon["build"] >= 1.0:
                req_res = 0 if tank_cnt < 2 else cc_res
                if tank_cnt < max_tanks and mins - 150 >= req_res and gas >= 125 and sup_free >= 3:
                    cmds.append({"ability": 591, "units": [f["tag"]]})
                    used.add(f["tag"])
                    mins -= 150
                    gas -= 125
                    sup_free -= 3
                    tank_prog += 1
                    tank1_gas_res = 0

        marines_cnt = sum(1 for u in self_units if u["type"] == 48)
        mar_cnt = sum(1 for u in self_units if u["type"] == 51)
        for r in rax_done:
            if r["tag"] in used:
                continue
            addon = by_tag.get(r["addon"])
            if addon and addon["type"] == 38 and addon["build"] >= 1.0:
                if len(r["orders"]) < 2 and mins - 50 >= cc_res and sup_free >= 1:
                    cmds.append({"ability": 560, "units": [r["tag"]]})
                    used.add(r["tag"])
                    mins -= 50
                    sup_free -= 1
            elif addon and addon["type"] == 37 and addon["build"] >= 1.0:
                if len(r["orders"]) == 0:
                    want_marauder = (not hold_proxy) and (self.enemy_rush == "roach" or mar_cnt * 3 < marines_cnt)
                    if want_marauder and mins - 100 >= cc_res and gas - 25 >= tank1_gas_res and sup_free >= 2:
                        cmds.append({"ability": 563, "units": [r["tag"]]})
                        used.add(r["tag"])
                        mins -= 100
                        gas -= 25
                        sup_free -= 2
                    elif mins - 50 >= cc_res and sup_free >= 1:
                        cmds.append({"ability": 560, "units": [r["tag"]]})
                        used.add(r["tag"])
                        mins -= 50
                        sup_free -= 1
            elif len(r["orders"]) == 0 and mins - 50 >= cc_res and sup_free >= 1:
                cmds.append({"ability": 560, "units": [r["tag"]]})
                used.add(r["tag"])
                mins -= 50
                sup_free -= 1

        if len(rax_done) >= 1 and len(fac_all) + pend_counts.get(328, 0) == 0 and mins - 150 >= cc_res and gas >= 100:
            if try_build(328, True, True, fwd=4.0):
                mins -= 150
                gas -= 100

        want_rax = 3 if (self.enemy_rush == "proxy_rax" and len(fac_all) >= 1 and mins >= 250) else (2 if len(ccs) < 2 else (4 if len(sp_all) >= 1 else 3))
        if mins >= 450 and len(ccs) >= 2:
            want_rax = min(6, want_rax + 2)
        if not want_expand and len(rax_all) + pend_counts.get(321, 0) < want_rax and len(rax_done) >= 1 and mins >= 150:
            if len(rax_all) < 2 or len(fac_all) >= 1:
                if try_build(321, True, True, fwd=5.5):
                    mins -= 150

        if not want_expand and not hold_proxy and len(fac_done) >= 1 and len(sp_all) + pend_counts.get(329, 0) == 0 and mins >= 150 and gas - 100 >= tank1_gas_res:
            if try_build(329, True, True, fwd=4.0):
                mins -= 150
                gas -= 100

        if (len(ccs) >= 2 or self.seen_air or self.seen_cloak) and (not want_expand or self.seen_air or self.seen_cloak) and len(ebays) + pend_counts.get(322, 0) == 0 and mins >= 125:
            if try_build(322, True, False, fwd=4.0):
                mins -= 125

        if (self.seen_air or self.seen_cloak) and any(e["build"] >= 1.0 for e in ebays) and mins - 100 >= cc_res:
            for c in ccs_done:
                if not any(_dist(t["x"], t["y"], c["x"], c["y"]) < 10.5 for t in turrets):
                    if not any(ab == 323 and _dist(px, py, c["x"], c["y"]) < 10.5 for ab, px, py, _ in self.pending_builds.values()):
                        if try_build(323, False, False, fwd=-2.0, anchor=(c["x"], c["y"])):
                            mins -= 100
                            break

        if not want_expand and len(fac_done) >= 1 and (652 in self.done_upgrades or 656 in self.done_upgrades) and len(armories) + pend_counts.get(331, 0) == 0 and mins - 150 >= cc_res and gas - 100 >= tank1_gas_res:
            if try_build(331, True, False, fwd=4.0):
                mins -= 150
                gas -= 100

        hold_for_oc = (num_oc == 0 and any(r["build"] >= 0.82 for r in rax_all))
        target_scvs = min(60, len(ccs) * 22)
        scv_total = max(len(scvs), int(obs.get("food_workers", len(scvs)))) + sum(1 for c in ccs if 524 in c["orders"])
        for c in ccs_done:
            if scv_total >= target_scvs or mins - 50 < (0 if c["type"] == 132 else cc_res) or sup_free < 1:
                break
            if c["tag"] in used or len(c["orders"]) > 0:
                continue
            if c["type"] == 18 and (hold_for_oc or (rax_done and num_oc < len(ccs))):
                continue
            cmds.append({"ability": 524, "units": [c["tag"]]})
            used.add(c["tag"])
            mins -= 50
            sup_free -= 1
            scv_total += 1

        if safe_for_tech and not hold_proxy:
            for tl in rax_techlabs:
                if tl["build"] < 1.0 or tl["tag"] in used or len(tl["orders"]) > 0:
                    continue
                for ab, mc, gc in ((730, 100, 100), (731, 100, 100), (732, 50, 50)):
                    if ab == 732 and mar_cnt == 0 and marines_cnt >= 4 and 730 not in self.done_upgrades:
                        continue
                    if ab not in self.done_upgrades and ab not in self.res_active.values() and mins - mc >= cc_res and gas - gc >= tank1_gas_res:
                        cmds.append({"ability": ab, "units": [tl["tag"]]})
                        used.add(tl["tag"])
                        self.res_active[tl["tag"]] = ab
                        mins -= mc
                        gas -= gc
                        break

            armory_done = any(a["build"] >= 1.0 for a in armories)
            for eb in ebays:
                if eb["build"] < 1.0 or eb["tag"] in used or len(eb["orders"]) > 0:
                    continue
                seq = [
                    (652, True), (656, True),
                    (653, armory_done and 652 in self.done_upgrades),
                    (657, armory_done and 656 in self.done_upgrades),
                    (654, armory_done and 653 in self.done_upgrades),
                    (658, armory_done and 657 in self.done_upgrades),
                ]
                for ab, ok in seq:
                    if ok and ab not in self.done_upgrades and ab not in self.res_active.values() and mins - 100 >= cc_res and gas - 100 >= tank1_gas_res:
                        cmds.append({"ability": ab, "units": [eb["tag"]]})
                        used.add(eb["tag"])
                        self.res_active[eb["tag"]] = ab
                        mins -= 100
                        gas -= 100
                        break

            for ar in armories:
                if ar["build"] < 1.0 or ar["tag"] in used or len(ar["orders"]) > 0:
                    continue
                for ab, ok in ((855, 652 in self.done_upgrades), (856, 855 in self.done_upgrades)):
                    if ok and ab not in self.done_upgrades and ab not in self.res_active.values() and mins - 100 >= cc_res and gas - 150 >= tank1_gas_res:
                        cmds.append({"ability": ab, "units": [ar["tag"]]})
                        used.add(ar["tag"])
                        self.res_active[ar["tag"]] = ab
                        mins -= 100
                        gas -= 150
                        break

        if mins >= 5:
            repair_targets = []
            for u in self_blds + [cu for cu in combat_units if cu["type"] in (32, 33, 52, 53)]:
                mhp = MAX_HP.get(u["type"])
                if mhp and u["build"] >= 1.0 and u["health"] < mhp:
                    if u["type"] not in (24, 32, 33) and not threat_enemies and u["health"] > mhp * 0.9:
                        continue
                    prio = 0 if u["type"] == 24 else (1 if u["type"] in (32, 33) else 2)
                    want_rep = 4 if (u["type"] == 24 and (u["health"] < 350 or threat_enemies)) else (2 if u["health"] < mhp * 0.65 and threat_enemies else 1)
                    repair_targets.append((prio, u["health"] / mhp, want_rep, u))
            repair_targets.sort(key=lambda t: (t[0], t[1]))
            max_rep_scvs = max(0, len(scvs) - 6)
            cur_rep_scvs = sum(1 for s in scvs if 316 in s["orders"])
            for _, _, want_rep, rt in repair_targets:
                already_rep = sum(1 for tt, _ in self.repair_assign.values() if tt == rt["tag"])
                already_rep = max(already_rep, sum(1 for s in scvs if 316 in s["orders"] and _dist(s["x"], s["y"], rt["x"], rt["y"]) < 5.5))
                need_rep = min(want_rep - already_rep, max(0, max_rep_scvs - cur_rep_scvs))
                for _ in range(max(0, need_rep)):
                    scv = self._pick_builder(scvs, (rt["x"], rt["y"]), used)
                    if scv and _dist(scv["x"], scv["y"], rt["x"], rt["y"]) < 18.0:
                        cmds.append({"ability": 316, "units": [scv["tag"]], "target": rt["tag"]})
                        used.add(scv["tag"])
                        self.repair_assign[scv["tag"]] = (rt["tag"], loop)
                        cur_rep_scvs += 1

        ground_threats = [e for e in threat_enemies if e["type"] not in AIR_UNITS]
        def_army = [u for u in combat_units if any(_dist(u["x"], u["y"], c["x"], c["y"]) < 24.0 for c in ccs)]
        bunker_marines = sum(self.bunker_cargo.values())
        def_army_cnt = len(def_army) + bunker_marines
        bunker_has_def = any(
            self.bunker_cargo.get(b["tag"], 0) >= 2
            and any(_dist(e["x"], e["y"], b["x"], b["y"]) < 7.5 for e in ground_threats)
            for b in bunkers_done
        )
        melee_threats = [e for e in ground_threats if e["type"] in MELEE_ENEMIES and any(_dist(e["x"], e["y"], c["x"], c["y"]) < (8.5 if bunker_has_def else 14.5) for c in ccs)]
        ranged_threats = [e for e in ground_threats if e["type"] not in MELEE_ENEMIES and any(_dist(e["x"], e["y"], c["x"], c["y"]) < 12.5 for c in ccs)]
        cannon_rush = [e for e in ground_threats if loop < 2500 and e["type"] == 66 and e["build"] < 1.0 and any(_dist(e["x"], e["y"], c["x"], c["y"]) < 16.0 for c in ccs)]
        pull_threats = []
        if melee_threats and def_army_cnt < (max(3, len(melee_threats)) if bunker_has_def else max(2, len(melee_threats) + 2)):
            pull_threats = melee_threats
        elif cannon_rush and def_army_cnt < 4:
            pull_threats = cannon_rush
        elif ranged_threats and not bunker_has_def and def_army_cnt < 3 and len(ranged_threats) <= 3:
            pull_threats = ranged_threats
        if pull_threats:
            need_pull = min(len(pull_threats) * 2 + 1, 8, max(0, len(scvs) - 6))
            t0 = min(pull_threats, key=lambda e: _dist(e["x"], e["y"], sx, sy))
            cand_scvs = []
            for s in scvs:
                if s["tag"] in used or s["tag"] == self.scout_tag or s["tag"] == self.nat_scout_tag or s["health"] < 22:
                    continue
                if any(o in BUILD_ABS or o == 316 for o in s["orders"]):
                    continue
                if any(_dist(s["x"], s["y"], r["x"], r["y"]) < 5.0 for r in refs):
                    continue
                cand_scvs.append((_dist(s["x"], s["y"], t0["x"], t0["y"]), s["tag"]))
            cand_scvs.sort()
            pull_tags = [tg for _, tg in cand_scvs[:need_pull]]
            if pull_tags:
                cmds.append({"ability": 23, "units": pull_tags[:256], "target": t0["tag"]})
                used.update(pull_tags)

        if mins_list:
            danger_enemies = [e for e in enemies if e["type"] not in NON_THREAT and e["type"] not in PASSIVE_STRUCTS]
            near_mins = [m for m in mins_list if any(_dist(m["x"], m["y"], c["x"], c["y"]) < 12.0 for c in ccs)] or mins_list
            for s in scvs:
                if s["tag"] in used or (s["tag"] == self.scout_tag and not self.scout_done) or s["tag"] == self.nat_scout_tag:
                    continue
                ords = s["orders"]
                if any(o in BUILD_ABS or o == 316 for o in ords):
                    continue
                if s["health"] < 20 and 23 not in ords:
                    close_e = [e for e in danger_enemies if _dist(s["x"], s["y"], e["x"], e["y"]) < 3.2]
                    if close_e:
                        ne = min(close_e, key=lambda e: _dist(s["x"], s["y"], e["x"], e["y"]))
                        safe_m = max(near_mins, key=lambda x: _dist(x["x"], x["y"], ne["x"], ne["y"]) - 0.3 * _dist(x["x"], x["y"], sx, sy))
                        cmds.append({"ability": 295, "units": [s["tag"]], "target": safe_m["tag"]})
                        used.add(s["tag"])
                        continue
                if 23 in ords:
                    if s["health"] < 20 or not pull_threats:
                        m = min(mins_list, key=lambda x: _dist(s["x"], s["y"], x["x"], x["y"]))
                        cmds.append({"ability": 295, "units": [s["tag"]], "target": m["tag"]})
                        used.add(s["tag"])
                        continue
                if len(ords) == 0:
                    under = [c for c in ccs_done if c.get("assigned", 0) < c.get("ideal", 16)]
                    if under:
                        tc = min(under, key=lambda c: _dist(s["x"], s["y"], c["x"], c["y"]))
                        m = min(mins_list, key=lambda x: _dist(tc["x"], tc["y"], x["x"], x["y"]))
                    else:
                        m = min(mins_list, key=lambda x: _dist(s["x"], s["y"], x["x"], x["y"]))
                    cmds.append({"ability": 295, "units": [s["tag"]], "target": m["tag"]})
                    used.add(s["tag"])

            for mu in mules:
                if mu["tag"] not in used and len(mu["orders"]) == 0:
                    m = min(mins_list, key=lambda x: _dist(mu["x"], mu["y"], x["x"], x["y"]))
                    cmds.append({"ability": 166, "units": [mu["tag"]], "target": m["tag"]})
                    used.add(mu["tag"])

        want_gas_per_ref = 1 if (gas >= 280 and mins < 140) else (2 if len(scvs) < 16 else 3)
        if loop - self.last_gas_assign >= 32:
            for rf in refs:
                cap_gas = min(want_gas_per_ref, rf.get("ideal", 3))
                if rf["build"] >= 1.0 and rf.get("assigned", 0) < cap_gas:
                    best_s, bd = None, 1e9
                    for s in scvs:
                        if s["tag"] in used or (s["tag"] == self.scout_tag and not self.scout_done) or s["tag"] == self.nat_scout_tag:
                            continue
                        if any(o in BUILD_ABS or o in (23, 316) for o in s["orders"]):
                            continue
                        if any(_dist(s["x"], s["y"], r["x"], r["y"]) < 5.5 for r in refs):
                            continue
                        d = _dist(s["x"], s["y"], rf["x"], rf["y"])
                        if d < bd:
                            bd, best_s = d, s
                    if best_s:
                        cmds.append({"ability": 295, "units": [best_s["tag"]], "target": rf["tag"]})
                        used.add(best_s["tag"])
                        self.last_gas_assign = loop
                        break

        if eff_army_sup >= 26 or (loop > 13000 and eff_army_sup >= 10):
            self.committed_push = True
        elif eff_army_sup < 8:
            self.committed_push = False

        bunk_under_threat = {
            b["tag"] for b in bunkers_done
            if any(_dist(e["x"], e["y"], b["x"], b["y"]) < 7.5 for e in threat_enemies)
        }
        cc_close_threat = any(_dist(e["x"], e["y"], c["x"], c["y"]) < 12.5 for e in threat_enemies for c in ccs)
        for b in bunkers_done:
            if b["tag"] in used or self.bunker_cargo.get(b["tag"], 0) <= 0:
                continue
            if (self.committed_push and not threat_enemies) or (cc_close_threat and b["tag"] not in bunk_under_threat):
                cmds.append({"ability": 408, "units": [b["tag"]]})
                used.add(b["tag"])
                self.bunker_cargo[b["tag"]] = 0
                for mt in list(self.loading_bunker):
                    if self.loading_bunker[mt][0] == b["tag"]:
                        del self.loading_bunker[mt]
        if bunkers_done and not self.committed_push:
            for b in bunkers_done:
                if cc_close_threat and b["tag"] not in bunk_under_threat:
                    continue
                pend_load = sum(1 for bt, _, _, _, _ in self.loading_bunker.values() if bt == b["tag"])
                slots = 4 - self.bunker_cargo.get(b["tag"], 0) - pend_load
                if slots <= 0:
                    continue
                cand_m = [
                    u for u in combat_units
                    if u["type"] == 48 and u["tag"] not in used and u["tag"] not in self.loading_bunker
                    and _dist(u["x"], u["y"], b["x"], b["y"]) < 22.0
                ]
                cand_m.sort(key=lambda u: _dist(u["x"], u["y"], b["x"], b["y"]))
                for m in cand_m[:slots]:
                    cmds.append({"ability": 1, "units": [m["tag"]], "target": b["tag"]})
                    used.add(m["tag"])
                    self.loading_bunker[m["tag"]] = (b["tag"], m["x"], m["y"], loop, m["health"])

        if bunkers:
            bf = max(bunkers, key=lambda b: _dist(b["x"], b["y"], sx, sy))
            rally_pt = self._clamp(bf["x"] - dx * 2.0, bf["y"] - dy * 2.0)
        else:
            rally_pt = self._clamp(sx + dx * 6.5, sy + dy * 6.5)
        if len(ccs) >= 2 and not threat_enemies:
            front_cc = max(ccs, key=lambda c: _dist(c["x"], c["y"], sx, sy))
            if self.unvisited_starts:
                tx, ty = self.unvisited_starts[0]
            elif self.enemy_blds:
                _, (tx, ty, _, _) = next(iter(self.enemy_blds.items()))
            else:
                x1, y1, x2, y2 = self.bounds
                tx, ty = (x1 + x2) * 0.5, (y1 + y2) * 0.5
            fx, fy = tx - front_cc["x"], ty - front_cc["y"]
            fn = math.hypot(fx, fy) or 1.0
            rally_pt = self._clamp(front_cc["x"] + 5.5 * fx / fn, front_cc["y"] + 5.5 * fy / fn)

        bio = [u for u in combat_units if u["type"] in BIO_TYPES]
        if bio:
            acx = sum(u["x"] for u in bio) / len(bio)
            acy = sum(u["y"] for u in bio) / len(bio)
        elif combat_units:
            acx = sum(u["x"] for u in combat_units) / len(combat_units)
            acy = sum(u["y"] for u in combat_units) / len(combat_units)
        else:
            acx, acy = sx, sy

        ground_enemies = [e for e in enemies if e["type"] not in AIR_UNITS and e["type"] not in NON_THREAT]
        at_enemy_bld = any(_dist(acx, acy, ex, ey) < 18.0 for ex, ey, _, _ in self.enemy_blds.values())
        has_combat_air = any(e["type"] in COMBAT_AIR for e in enemies)
        for tk in combat_units:
            if tk["tag"] in used:
                continue
            if tk["type"] == 33:
                if 388 in tk["orders"]:
                    continue
                s_range = 16.5 if (not self.committed_push and threat_enemies and _dist(tk["x"], tk["y"], rally_pt[0], rally_pt[1]) < 12.0) else 12.5
                in_range = [e for e in ground_enemies if _dist(tk["x"], tk["y"], e["x"], e["y"]) <= s_range]
                if in_range:
                    too_close = len(in_range) <= 2 and all(_dist(tk["x"], tk["y"], e["x"], e["y"]) < 2.6 for e in in_range)
                    if not too_close:
                        cmds.append({"ability": 388, "units": [tk["tag"]]})
                        used.add(tk["tag"])
                        self.tank_idle_since.pop(tk["tag"], None)
            elif tk["type"] == 32:
                if 390 in tk["orders"]:
                    continue
                if any(_dist(tk["x"], tk["y"], e["x"], e["y"]) <= 16.5 for e in ground_enemies):
                    self.tank_idle_since.pop(tk["tag"], None)
                else:
                    since = self.tank_idle_since.setdefault(tk["tag"], loop)
                    far_from_rally = (not self.committed_push and _dist(tk["x"], tk["y"], rally_pt[0], rally_pt[1]) > 8.0)
                    delay = 72 if (self.committed_push or far_from_rally) else 96
                    if loop - since >= delay and (self.committed_push or threat_enemies or far_from_rally):
                        cmds.append({"ability": 390, "units": [tk["tag"]]})
                        used.add(tk["tag"])
                        self.tank_idle_since.pop(tk["tag"], None)
            elif tk["type"] == 35:
                if not has_combat_air and not need_vik_fly and at_enemy_bld and len(bio) >= 8 and any(_dist(tk["x"], tk["y"], e["x"], e["y"]) < 10.0 for e in ground_enemies):
                    cmds.append({"ability": 403, "units": [tk["tag"]]})
                    used.add(tk["tag"])
            elif tk["type"] == 34:
                if has_combat_air or need_vik_fly or (not at_enemy_bld and not any(_dist(tk["x"], tk["y"], e["x"], e["y"]) < 10.0 for e in ground_enemies)):
                    cmds.append({"ability": 405, "units": [tk["tag"]]})
                    used.add(tk["tag"])

        if 730 in self.done_upgrades:
            stim_enemies = [e for e in enemies if e["type"] not in NON_THREAT and e["type"] not in PASSIVE_STRUCTS]
            stim_m, stim_r = [], []
            for u in bio:
                if u["tag"] in used or loop - self.last_stim.get(u["tag"], -999) < 255:
                    continue
                if not any(_dist(u["x"], u["y"], e["x"], e["y"]) < 9.0 for e in stim_enemies):
                    continue
                if u["type"] == 48 and u["health"] >= 30:
                    stim_m.append(u["tag"])
                    self.last_stim[u["tag"]] = loop
                elif u["type"] == 51 and u["health"] >= 65:
                    stim_r.append(u["tag"])
                    self.last_stim[u["tag"]] = loop
            if stim_m:
                cmds.append({"ability": 380, "units": stim_m[:256]})
            if stim_r:
                cmds.append({"ability": 253, "units": stim_r[:256]})

        medivacs = [u for u in combat_units if u["type"] == 54 and u["tag"] not in used]
        if medivacs:
            m_max = 53.0 if 731 in self.done_upgrades else 43.0
            hurt_bio = [b for b in bio if (b["type"] == 48 and b["health"] < m_max) or (b["type"] == 51 and b["health"] < 122.0)]
            heal_picked = set()
            for mv in medivacs:
                near_aa = [e for e in enemies if e["type"] not in NON_THREAT and _dist(mv["x"], mv["y"], e["x"], e["y"]) < 9.0]
                if mv["health"] < 65 and near_aa:
                    ne = min(near_aa, key=lambda e: _dist(mv["x"], mv["y"], e["x"], e["y"]))
                    kx, ky = mv["x"] - ne["x"], mv["y"] - ne["y"]
                    n = math.hypot(kx, ky) or 1.0
                    cmds.append({"ability": 16, "units": [mv["tag"]], "point": self._clamp(mv["x"] + 5.0 * kx / n, mv["y"] + 5.0 * ky / n)})
                    used.add(mv["tag"])
                elif 386 in mv["orders"]:
                    used.add(mv["tag"])
                elif hurt_bio and mv.get("energy", 50) >= 10 and len(mv["orders"]) == 0:
                    pool = [b for b in hurt_bio if b["tag"] not in heal_picked and _dist(mv["x"], mv["y"], b["x"], b["y"]) < 15.0]
                    if pool:
                        hb = min(pool, key=lambda b: _dist(mv["x"], mv["y"], b["x"], b["y"]))
                        cmds.append({"ability": 386, "units": [mv["tag"]], "target": hb["tag"]})
                        heal_picked.add(hb["tag"])
                        used.add(mv["tag"])
                elif bio:
                    pt = self._clamp(acx, acy)
                    if _dist(mv["x"], mv["y"], pt[0], pt[1]) > 5.0 and (16 not in mv["orders"] or loop % 32 == 0):
                        cmds.append({"ability": 16, "units": [mv["tag"]], "point": pt})
                        used.add(mv["tag"])

        atk_pt = None
        push_far = self.committed_push and _dist(acx, acy, sx, sy) > 38.0
        big_home_threat = (len(ground_threats) >= 3 or (self.seen_cloak and self.last_cloak_pos and loop - self.last_cloak_pos[2] < 120)) and not at_enemy_bld
        if threat_enemies and (not push_far or big_home_threat):
            close_threats = [e for e in threat_enemies if any(_dist(e["x"], e["y"], c["x"], c["y"]) < 12.5 for c in ccs) or any(_dist(e["x"], e["y"], b["x"], b["y"]) < 7.5 for b in bunkers_done)]
            if close_threats or (not bunkers_done and def_army_cnt >= 4) or def_army_cnt >= len(threat_enemies) + 4 or self.committed_push:
                te = min(threat_enemies, key=lambda e: _dist(e["x"], e["y"], sx, sy))
                atk_pt = (te["x"], te["y"])
        elif self.committed_push:
            vis_combat = [e for e in enemies if e["type"] not in NON_THREAT]
            near_vis = [e for e in vis_combat if _dist(e["x"], e["y"], acx, acy) < 35.0]
            if near_vis:
                ne = min(near_vis, key=lambda e: _dist(e["x"], e["y"], acx, acy))
                atk_pt = (ne["x"], ne["y"])
            elif self.enemy_blds:
                _, (ex, ey, _, _) = min(self.enemy_blds.items(), key=lambda kv: _dist(kv[1][0], kv[1][1], acx, acy))
                atk_pt = (ex, ey)
            elif vis_combat:
                ne = min(vis_combat, key=lambda e: _dist(e["x"], e["y"], acx, acy))
                atk_pt = (ne["x"], ne["y"])
            elif self.unvisited_starts:
                atk_pt = min(self.unvisited_starts, key=lambda p: _dist(p[0], p[1], acx, acy))
            else:
                if not self.sweep_pts:
                    self._make_sweep()
                if self.sweep_target is not None and loop - self.sweep_since > 180:
                    if self.sweep_target in self.sweep_pts:
                        self.sweep_pts.remove(self.sweep_target)
                    self.sweep_target = None
                    if not self.sweep_pts:
                        self._make_sweep()
                if self.sweep_target is None:
                    self.sweep_target = min(self.sweep_pts, key=lambda p: _dist(p[0], p[1], acx, acy))
                    self.sweep_since = loop
                atk_pt = self.sweep_target

        if atk_pt is not None:
            if not (threat_enemies and bunker_has_def):
                for u in bio:
                    if u["tag"] in used or u["tag"] in self.loading_bunker:
                        continue
                    if loop - self.last_kite.get(u["tag"], -999) < 28:
                        continue
                    close_m = [e for e in enemies if e["type"] in MELEE_ENEMIES and _dist(u["x"], u["y"], e["x"], e["y"]) < 2.6]
                    if close_m:
                        ne = min(close_m, key=lambda e: _dist(u["x"], u["y"], e["x"], e["y"]))
                        kx, ky = u["x"] - ne["x"], u["y"] - ne["y"]
                        n = math.hypot(kx, ky) or 1.0
                        cmds.append({"ability": 16, "units": [u["tag"]], "point": self._clamp(u["x"] + 4.0 * kx / n, u["y"] + 4.0 * ky / n)})
                        used.add(u["tag"])
                        self.last_kite[u["tag"]] = loop
            pt = self._clamp(atk_pt[0], atk_pt[1])
            atk_tags = [
                u["tag"] for u in combat_units
                if u["tag"] not in used and u["tag"] not in self.loading_bunker and u["type"] not in (32, 54)
                and (23 not in u["orders"] or loop % 32 == 0)
            ]
            if atk_tags:
                cmds.append({"ability": 23, "units": atk_tags[:256], "point": pt})
        else:
            rally_tags = [
                u["tag"] for u in combat_units
                if u["tag"] not in used and u["tag"] not in self.loading_bunker and u["type"] not in (32, 54)
                and _dist(u["x"], u["y"], rally_pt[0], rally_pt[1]) > 5.5
                and (23 not in u["orders"] or loop % 48 == 0)
            ]
            if rally_tags:
                cmds.append({"ability": 23, "units": rally_tags[:256], "point": rally_pt})

        return cmds[:64]
