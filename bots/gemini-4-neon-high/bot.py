import math

CC, OC, PF = 18, 132, 130
DEPOT, DEPOT_LOW = 19, 47
REF, REF_RICH = 20, 1943
RAX, EBAY, TURRET, BUNKER, FAC, SP, ARMORY = 21, 22, 23, 24, 27, 28, 29
TECHLAB, REACTOR = 5, 6
RAX_TL, RAX_RE = 37, 38
FAC_TL, FAC_RE = 39, 40
SP_TL, SP_RE = 41, 42
SCV, MULE = 45, 268
MARINE, REAPER, MARAUDER = 48, 49, 51
HELLION, HELLBAT = 53, 484
TANK, TANK_S = 33, 32
THOR, THOR_AP = 52, 691
MEDIVAC, VIKING_F, VIKING_A = 54, 35, 34

SMART, STOP, MOVE, ATTACK = 1, 4, 16, 23
CALLDOWN_MULE = 171
STIM_MARAUDER, STIM_MARINE = 253, 380
HARVEST_SCV, REPAIR_SCV = 295, 316
BUILD_CC, BUILD_DEPOT, BUILD_REF = 318, 319, 320
BUILD_RAX, BUILD_EBAY, BUILD_TURRET, BUILD_BUNKER = 321, 322, 323, 324
BUILD_FAC, BUILD_SP, BUILD_ARMORY = 328, 329, 331
MEDIVAC_HEAL = 386
SIEGE, UNSIEGE, SCAN = 388, 390, 399
VIKING_TO_AIR = 405
UNLOAD_BUNKER = 408
BUILD_RAX_TL, BUILD_RAX_RE = 421, 422
BUILD_FAC_TL = 454
BUILD_SP_RE = 488
TRAIN_SCV = 524
DEPOT_LOWER = 556
TRAIN_MARINE, TRAIN_MARAUDER = 560, 563
TRAIN_TANK, TRAIN_THOR, TRAIN_HELLION = 591, 594, 595
TRAIN_MEDIVAC, TRAIN_VIKING = 620, 624
RES_INF_WEP = (652, 653, 654)
RES_INF_ARM = (656, 657, 658)
RES_STIM, RES_SHIELD, RES_CONC = 730, 731, 732
RES_VEH_WEP = (855, 856, 857)
RES_VEH_ARM = (864, 865, 866)
UPGRADE_ORBITAL = 1516
MEDIVAC_BOOST = 2116
THOR_HIGH_IMPACT, THOR_EXPLOSIVE = 2362, 2364

TOWN_HALLS = {CC, OC, PF}
REFINERIES = {REF, REF_RICH}
ADDONS = {TECHLAB, REACTOR, RAX_TL, RAX_RE, FAC_TL, FAC_RE, SP_TL, SP_RE}
PROD_BUILDINGS = {RAX, FAC, SP}
MY_BUILDINGS = {
    CC, OC, PF, DEPOT, DEPOT_LOW, REF, REF_RICH, RAX, EBAY, TURRET, BUNKER, 25, 26, FAC, SP, ARMORY, 30,
} | ADDONS
BUILD_ABILITIES = {318, 319, 320, 321, 322, 323, 324, 326, 327, 328, 329, 331, 333}
CREEP_TUMORS = {87, 137, 138}
IGNORE_ENEMY = {103, 151} | CREEP_TUMORS
WORKERS = {45, 84, 104}
BANELINGS = {8, 9}
MELEE_COMBAT = {73, 105, 9, 109, 76, 484}
LIGHT_GROUND = {105, 9, 107, 104, 48, 49, 45, 73, 75, 76, 77, 311, 84}
STATIC_DEF_ENEMY = {24, 31, 66, 98, 130}
TERRAN_TYPES = {18, 19, 20, 21, 22, 23, 24, 27, 28, 29, 32, 33, 35, 45, 48, 49, 51, 52, 53, 54, 55, 57, 130, 132}
PROTOSS_TYPES = {59, 60, 61, 62, 63, 66, 67, 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 83, 84, 311, 495, 496}
ZERG_TYPES = {9, 86, 88, 89, 90, 91, 92, 96, 97, 98, 99, 100, 101, 104, 105, 106, 107, 108, 109, 110, 111, 114, 126, 688}
ENEMY_STRUCTURES = {
    18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 36, 37, 38, 39, 40, 41, 42, 43, 44, 46, 47, 130, 132, 134, 1943,
    59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 133, 1910, 1994,
    86, 88, 89, 90, 91, 92, 93, 94, 95, 96, 97, 98, 99, 100, 101, 102, 139, 140, 142, 504, 1995,
}
AIR_ENEMIES = {
    54, 55, 56, 57, 35, 689, 734, 78, 79, 80, 81, 136, 495, 496, 108, 112, 114, 10, 36, 43, 44, 46, 134, 893,
}
MASSIVE_AIR = {57, 79, 114, 496}
ALL_AIR_TARGETS = AIR_ENEMIES | {4, 106, 129, 1912, 82, 1911}
NON_COMBAT_AIR = {106, 129, 1912, 82, 1911}
FLYING_BUILDINGS = {36, 43, 44, 46, 134}
ARMORED_ENEMIES = {110, 688, 74, 51, 83, 33, 32, 52, 691, 109, 4, 114, 126}
CLOAK_ENEMIES = {76, 55, 50, 10, 82, 1911, 502, 503, 115, 116, 117, 118, 119, 120, 125, 127, 131, 493, 498, 500, 690}
CLOAK_TECH = {69, 504}
HIGH_PRIO_GROUND = {9, 111, 32, 33, 4, 75, 502, 503, 694, 126, 83, 688, 110, 107, 498, 500, 98, 109, 48, 51, 73, 74, 311, 105}
MAX_HP = {
    CC: 1500, OC: 1500, PF: 1500, BUNKER: 400, TURRET: 250, RAX: 1000, FAC: 1250, SP: 1300,
    HELLION: 90, TANK: 175, TANK_S: 175, THOR: 400, THOR_AP: 400, MEDIVAC: 150, VIKING_F: 135, VIKING_A: 135,
}
BUILD_TO_TYPE = {
    BUILD_CC: TOWN_HALLS, BUILD_DEPOT: {DEPOT, DEPOT_LOW}, BUILD_REF: REFINERIES,
    BUILD_RAX: {RAX}, BUILD_EBAY: {EBAY}, BUILD_TURRET: {TURRET}, BUILD_BUNKER: {BUNKER},
    BUILD_FAC: {FAC}, BUILD_SP: {SP}, BUILD_ARMORY: {ARMORY},
}


def _num(d, k, default=0):
    v = d.get(k)
    return default if v is None else v


def dist(ax, ay, bx, by):
    return math.hypot(ax - bx, ay - by)


def footprint(utype):
    if utype in TOWN_HALLS:
        return 2.5
    if utype in {DEPOT, DEPOT_LOW, TURRET} or utype in ADDONS:
        return 1.0
    return 1.5


class BotAI:
    def __init__(self):
        self.initialized = False
        self.start = (0.0, 0.0)
        self.bounds = (0.0, 0.0, 200.0, 200.0)
        self.map_center = (100.0, 100.0)
        self.base_out = (1.0, 0.0)
        self.enemy_starts = []
        self.known_minerals = {}
        self.known_geysers = {}
        self.num_min_cl = 0
        self.num_gey_cl = 0
        self.expansions = []
        self.nat_probes = []
        self.third_probes = []
        self.scout_tag = None
        self.scout_stage = 0
        self.scout_es_idx = 0
        self.scout_last_cmd = -100
        self.third_scout_tag = None
        self.third_probe_idx = 0
        self.third_last_cmd = -100
        self.sweep_points = []
        self.visited_at = {}
        self.known_enemy_structs = {}
        self.bad_circles = []
        self.exp_fail_counts = {}
        self.pending_builds = []
        self.addon_attempts = {}
        self.addon_blocked = set()
        self.research_started = {}
        self.research_seen_active = set()
        self.research_done = set()
        self.research_fails = {}
        self.stim_until = {}
        self.bio_kite_cd = {}
        self.hellion_shot = {}
        self.tank_cd = {}
        self.tank_no_target_since = {}
        self.build_prog = {}
        self.prev_hp = {}
        self.prev_pos = {}
        self.invis_hits = 0
        self.last_scan_loop = -1000
        self.medivac_boost_cd = {}
        self.bunker_cargo = {}
        self.bunker_candidates = {}
        self.scv_fighters = set()
        self.ref_assign_cd = {}
        self.enemy_race = None
        self.attacking = False
        self.proxy_detected = False
        self.early_rush = False
        self.saw_armored = False
        self.saw_banelings = False
        self.saw_lings = 0
        self.saw_air = False
        self.peak_air = 0
        self.saw_flying_struct = False
        self.saw_cloak = False
        self.saw_colossus = False
        self.hellions_built = 0
        self.seen_hellion_tags = set()
        self.last_rebal_loop = -100
        self.last_combat_loop = -100
        self.last_medivac_loop = -100
        self.last_viking_loop = -100
        self.last_hunt_loop = -100

    def _init_map(self, obs, minerals):
        st = obs.get("start") or [0.0, 0.0]
        self.start = (float(st[0]), float(st[1]))
        b = obs.get("bounds") or [0.0, 0.0, 200.0, 200.0]
        x1, y1, x2, y2 = float(b[0]), float(b[1]), float(b[2]), float(b[3])
        self.bounds = (x1, y1, x2, y2)
        self.map_center = ((x1 + x2) * 0.5, (y1 + y2) * 0.5)
        self.enemy_starts = [
            (float(s[0]), float(s[1]))
            for s in (obs.get("starts") or [])
            if dist(float(s[0]), float(s[1]), self.start[0], self.start[1]) > 15.0
        ]
        if not self.enemy_starts:
            mx, my = self.map_center
            self.enemy_starts = [(2.0 * mx - self.start[0], 2.0 * my - self.start[1])]
        self.enemy_starts.sort(key=lambda p: dist(p[0], p[1], self.start[0], self.start[1]))
        near_m = [m for m in minerals if dist(m["x"], m["y"], self.start[0], self.start[1]) < 12.0]
        if near_m:
            mcx = sum(m["x"] for m in near_m) / len(near_m)
            mcy = sum(m["y"] for m in near_m) / len(near_m)
            vx, vy = self.start[0] - mcx, self.start[1] - mcy
        else:
            vx, vy = self.map_center[0] - self.start[0], self.map_center[1] - self.start[1]
        vn = math.hypot(vx, vy) or 1.0
        self.base_out = (vx / vn, vy / vn)
        sx, sy = self.start
        dx, dy = self.map_center[0] - sx, self.map_center[1] - sy
        dn = math.hypot(dx, dy) or 1.0
        cx_u, cy_u = dx / dn, dy / dn
        ux, uy = self.base_out
        es0 = self.enemy_starts[0]

        def make_ring(radius, home_half=False):
            ring = []
            lo_x, hi_x = min(x1 + 8.0, x2 - 1.0), max(x2 - 8.0, x1 + 1.0)
            lo_y, hi_y = min(y1 + 8.0, y2 - 1.0), max(y2 - 8.0, y1 + 1.0)
            for i in range(8):
                ang = i * (math.pi * 0.25)
                ax, ay = math.cos(ang), math.sin(ang)
                px = min(max(sx + ax * radius, lo_x), hi_x)
                py = min(max(sy + ay * radius, lo_y), hi_y)
                if dist(px, py, sx, sy) < radius * 0.6:
                    continue
                if home_half and dist(px, py, sx, sy) > dist(px, py, es0[0], es0[1]):
                    continue
                score = -(ax * ux + ay * uy + 0.65 * (ax * cx_u + ay * cy_u))
                ring.append((score, (px, py)))
            ring.sort(key=lambda t: t[0])
            return [p for _, p in ring]

        self.nat_probes = make_ring(25.0) + make_ring(34.0)
        self.third_probes = make_ring(46.0, home_half=True) + make_ring(58.0, home_half=True)
        pts = []
        step = 18.0
        x = x1 + 9.0
        while x < x2 - 8.0:
            y = y1 + 9.0
            while y < y2 - 8.0:
                pts.append((x, y))
                y += step
            x += step
        for cx_c in (x1 + 6.0, x2 - 6.0):
            for cy_c in (y1 + 6.0, y2 - 6.0):
                pts.append((cx_c, cy_c))
        pts.sort(key=lambda p: dist(p[0], p[1], es0[0], es0[1]))
        self.sweep_points = pts
        self.initialized = True

    def _is_bad(self, x, y, loop):
        return any(exp > loop and dist(x, y, bx, by) < br for bx, by, br, exp in self.bad_circles)

    def _add_bad(self, x, y, r, exp):
        self.bad_circles.append((x, y, r, exp))
        if len(self.bad_circles) > 120:
            self.bad_circles = self.bad_circles[-80:]

    def _cluster_expansions(self):
        if len(self.known_minerals) <= self.num_min_cl and len(self.known_geysers) <= self.num_gey_cl:
            return
        self.num_min_cl = len(self.known_minerals)
        self.num_gey_cl = len(self.known_geysers)
        minerals = list(self.known_minerals.values())
        geysers = list(self.known_geysers.values())
        clusters = []
        for m in minerals:
            placed = False
            for c in clusters:
                if any(dist(m[0], m[1], om[0], om[1]) < 11.5 for om in c):
                    c.append(m)
                    placed = True
                    break
            if not placed:
                clusters.append([m])
        merged = True
        while merged:
            merged = False
            for i in range(len(clusters)):
                for j in range(i + 1, len(clusters)):
                    if any(dist(a[0], a[1], b[0], b[1]) < 11.5 for a in clusters[i] for b in clusters[j]):
                        clusters[i].extend(clusters[j])
                        clusters.pop(j)
                        merged = True
                        break
                if merged:
                    break
        x1, y1, x2, y2 = self.bounds
        exps = []
        for c in clusters:
            if len(c) < 4:
                continue
            mx = sum(m[0] for m in c) / len(c)
            my = sum(m[1] for m in c) / len(c)
            cg = [g for g in geysers if dist(g[0], g[1], mx, my) < 13.5]
            res = c + cg
            cands = []
            ix0, iy0 = int(round(mx)), int(round(my))
            for dx in range(-8, 9):
                cx = ix0 + dx + 0.5
                if not (x1 + 4.5 <= cx <= x2 - 4.5):
                    continue
                for dy in range(-8, 9):
                    cy = iy0 + dy + 0.5
                    if not (y1 + 4.5 <= cy <= y2 - 4.5):
                        continue
                    ok = True
                    for m in c:
                        ox = max(0.0, abs(cx - m[0]) - 3.5)
                        oy = max(0.0, abs(cy - m[1]) - 3.0)
                        if not (ox >= 3.0 or oy >= 3.0 or (ox >= 2.0 and oy >= 2.0)):
                            ok = False
                            break
                    if not ok:
                        continue
                    for g in cg:
                        ox = max(0.0, abs(cx - g[0]) - 4.0)
                        oy = max(0.0, abs(cy - g[1]) - 4.0)
                        if not (ox >= 3.0 or oy >= 3.0 or (ox >= 2.0 and oy >= 2.0)):
                            ok = False
                            break
                    if not ok:
                        continue
                    cands.append((sum(dist(cx, cy, r[0], r[1]) for r in res), cx, cy))
            cands.sort(key=lambda t: t[0])
            if cands:
                pts = [(cx, cy) for _, cx, cy in cands[:4]]
                exps.append({"center": pts[0], "cands": pts, "n_min": len(c)})
        exps.sort(key=lambda e: dist(e["center"][0], e["center"][1], self.start[0], self.start[1]))
        self.expansions = exps

    def _find_build_spot(self, btype, anchors, my_buildings, resources, loop, need_addon=False, near_minerals=False):
        x1, y1, x2, y2 = self.bounds
        is_2x2 = btype in {BUILD_DEPOT, BUILD_TURRET}
        nh = 1.0 if is_2x2 else 1.5
        ux, uy = self.base_out
        mcx, mcy = self.map_center
        for ax, ay in anchors:
            local_res = [r for r in resources if dist(ax, ay, r["x"], r["y"]) < 24.0]
            local_bld = [b for b in my_buildings if dist(ax, ay, b["x"], b["y"]) < 24.0]
            dxm, dym = mcx - ax, mcy - ay
            mn = math.hypot(dxm, dym) or 1.0
            dxm, dym = dxm / mn, dym / mn
            cands = []
            ix0, iy0 = int(round(ax)), int(round(ay))
            rng = 9 if btype in {BUILD_TURRET, BUILD_BUNKER} else (12 if is_2x2 else 13)
            max_x = x2 - (7.0 if need_addon else 5.0)
            for dx in range(-rng, rng + 1):
                cx = float(ix0 + dx) if is_2x2 else (ix0 + dx + 0.5)
                if not (x1 + 4.0 <= cx <= max_x):
                    continue
                for dy in range(-rng, rng + 1):
                    cy = float(iy0 + dy) if is_2x2 else (iy0 + dy + 0.5)
                    if not (y1 + 4.0 <= cy <= y2 - 4.0):
                        continue
                    d0 = dist(cx, cy, ax, ay)
                    if btype == BUILD_TURRET:
                        if d0 < 4.0 or d0 > 9.5:
                            continue
                    elif btype == BUILD_BUNKER:
                        if d0 < 4.5 or d0 > 7.5:
                            continue
                    elif d0 < 5.0 or d0 > 14.0:
                        continue
                    if self._is_bad(cx, cy, loop):
                        continue
                    ok = True
                    r_min = 3.0 if btype == BUILD_TURRET else (3.3 if btype == BUILD_BUNKER else (4.0 if is_2x2 else 4.6))
                    for r in local_res:
                        if dist(cx, cy, r["x"], r["y"]) < r_min:
                            ok = False
                            break
                        if need_addon and dist(cx + 2.5, cy - 0.5, r["x"], r["y"]) < 3.6:
                            ok = False
                            break
                    if not ok:
                        continue
                    for b in local_bld:
                        bh = footprint(b["type"])
                        gap = 0.5 if (is_2x2 and b["type"] in {DEPOT, DEPOT_LOW, TURRET}) else (0.5 if btype == BUILD_BUNKER else 1.4)
                        if abs(cx - b["x"]) < nh + bh + gap and abs(cy - b["y"]) < nh + bh + gap:
                            ok = False
                            break
                        if need_addon and abs((cx + 2.5) - b["x"]) < 2.0 + bh and abs((cy - 0.5) - b["y"]) < 2.0 + bh:
                            ok = False
                            break
                        if b["type"] in PROD_BUILDINGS and int(_num(b, "addon", 0)) == 0:
                            if abs(cx - (b["x"] + 2.5)) < nh + 1.6 and abs(cy - (b["y"] - 0.5)) < nh + 1.6:
                                ok = False
                                break
                    if not ok:
                        continue
                    for pb in self.pending_builds:
                        if dist(cx, cy, pb["x"], pb["y"]) < 3.6:
                            ok = False
                            break
                        if need_addon and dist(cx + 2.5, cy - 0.5, pb["x"], pb["y"]) < 3.2:
                            ok = False
                            break
                    if not ok:
                        continue
                    dot_out = ((cx - ax) * ux + (cy - ay) * uy) / (d0 or 1.0)
                    dot_mid = ((cx - ax) * dxm + (cy - ay) * dym) / (d0 or 1.0)
                    if btype == BUILD_TURRET:
                        score = abs(d0 - 5.6) + (2.2 * dot_out if near_minerals else -1.2 * dot_out)
                    elif btype == BUILD_BUNKER:
                        if near_minerals:
                            score = abs(d0 - 5.0) + 1.4 * dot_out
                        else:
                            score = abs(d0 - 5.2) - 1.8 * dot_out - 0.9 * dot_mid
                    elif is_2x2:
                        score = abs(d0 - 7.5) - 1.4 * dot_out
                    else:
                        score = abs(d0 - 8.5) - 1.8 * dot_out - 1.0 * dot_mid
                    cands.append((score, cx, cy))
            if cands:
                cands.sort(key=lambda t: t[0])
                return (cands[0][1], cands[0][2])
        return None

    def on_step(self, obs):
        loop = int(_num(obs, "game_loop", 0))
        minerals_val = int(_num(obs, "minerals", 0))
        vespene_val = int(_num(obs, "vespene", 0))
        food_used = int(_num(obs, "food_used", 0))
        food_cap = int(_num(obs, "food_cap", 0))
        food_army = int(_num(obs, "food_army", 0))
        units = obs.get("units") or []

        self_units, enemy_units, minerals, geysers = [], [], [], []
        all_tags, self_tags, self_by_tag, enemy_tags = set(), set(), {}, set()

        for u in units:
            tag = int(u["tag"])
            all_tags.add(tag)
            al = u.get("alliance")
            if al == "Self":
                self_units.append(u)
                self_tags.add(tag)
                self_by_tag[tag] = u
            elif al == "Enemy":
                enemy_units.append(u)
                enemy_tags.add(tag)
            else:
                if int(_num(u, "mineral_contents", 0)) > 0:
                    minerals.append(u)
                    self.known_minerals[(round(u["x"] * 2), round(u["y"] * 2))] = (float(u["x"]), float(u["y"]))
                elif int(_num(u, "vespene_contents", 0)) > 0:
                    geysers.append(u)
                    self.known_geysers[(round(u["x"] * 2), round(u["y"] * 2))] = (float(u["x"]), float(u["y"]))

        if not self.initialized:
            self._init_map(obs, minerals)
        self._cluster_expansions()
        self.bad_circles = [c for c in self.bad_circles if c[3] > loop]

        x1, y1, x2, y2 = self.bounds
        cmds = []

        def add_cmd(ability, u_tags, point=None, target=None, queue=False):
            if len(cmds) >= 64:
                return False
            seen = set()
            valid = []
            for t in u_tags:
                ti = int(t)
                if ti in self_tags and ti not in seen:
                    seen.add(ti)
                    valid.append(ti)
                    if len(valid) >= 256:
                        break
            if not valid:
                return False
            c = {"ability": int(ability), "units": valid}
            if target is not None:
                ti = int(target)
                if ti not in all_tags:
                    return False
                c["target"] = ti
            elif point is not None:
                px, py = float(point[0]), float(point[1])
                if not (math.isfinite(px) and math.isfinite(py)):
                    return False
                if x2 - x1 > 1.0:
                    px = min(max(px, x1 + 0.5), x2 - 0.5)
                if y2 - y1 > 1.0:
                    py = min(max(py, y1 + 0.5), y2 - 0.5)
                c["point"] = [px, py]
            if queue:
                c["queue"] = True
            cmds.append(c)
            return True

        ccs, depots, refs, raxes, ebays, turrets, bunkers, facs, sps, armories = [], [], [], [], [], [], [], [], [], []
        rax_tls, scvs, marines, marauders, hellions, tanks, tanks_s, thors, medivacs, vikings = [], [], [], [], [], [], [], [], [], []
        my_buildings = []
        for u in self_units:
            t = int(_num(u, "type", 0))
            if t in MY_BUILDINGS:
                my_buildings.append(u)
            if t in TOWN_HALLS:
                ccs.append(u)
            elif t in {DEPOT, DEPOT_LOW}:
                depots.append(u)
            elif t in REFINERIES:
                refs.append(u)
            elif t == RAX:
                raxes.append(u)
            elif t == EBAY:
                ebays.append(u)
            elif t == TURRET:
                turrets.append(u)
            elif t == BUNKER:
                bunkers.append(u)
            elif t == FAC:
                facs.append(u)
            elif t == SP:
                sps.append(u)
            elif t == ARMORY:
                armories.append(u)
            elif t == RAX_TL:
                rax_tls.append(u)
            elif t == SCV:
                scvs.append(u)
            elif t == MARINE:
                marines.append(u)
            elif t == MARAUDER:
                marauders.append(u)
            elif t in {HELLION, HELLBAT}:
                hellions.append(u)
                htag = int(u["tag"])
                if htag not in self.seen_hellion_tags:
                    self.seen_hellion_tags.add(htag)
                    self.hellions_built += 1
            elif t == TANK:
                tanks.append(u)
            elif t == TANK_S:
                tanks_s.append(u)
            elif t in {THOR, THOR_AP}:
                thors.append(u)
            elif t == MEDIVAC:
                medivacs.append(u)
            elif t in {VIKING_F, VIKING_A}:
                vikings.append(u)

        done_ccs = [c for c in ccs if float(_num(c, "build", 0.0)) >= 1.0]
        done_depots = [d for d in depots if float(_num(d, "build", 0.0)) >= 1.0]
        done_refs = [r for r in refs if float(_num(r, "build", 0.0)) >= 1.0]
        done_raxes = [r for r in raxes if float(_num(r, "build", 0.0)) >= 1.0]
        done_ebays = [e for e in ebays if float(_num(e, "build", 0.0)) >= 1.0]
        done_bunkers = [b for b in bunkers if float(_num(b, "build", 0.0)) >= 1.0]
        done_facs = [f for f in facs if float(_num(f, "build", 0.0)) >= 1.0]
        done_sps = [s for s in sps if float(_num(s, "build", 0.0)) >= 1.0]
        done_armories = [a for a in armories if float(_num(a, "build", 0.0)) >= 1.0]
        done_rax_tls = [tl for tl in rax_tls if float(_num(tl, "build", 0.0)) >= 1.0]
        orbitals = [c for c in done_ccs if int(_num(c, "type", 0)) == OC]
        tanks_all = tanks + tanks_s
        bio = marines + marauders
        ground_army = bio + hellions + tanks_all + thors
        all_combat = ground_army + medivacs + vikings
        resources = minerals + geysers

        # Enemy intel
        vis_air_combat = 0
        vis_lings = 0
        early_close_combat = 0
        early_gate_rax = 0
        visible_enemies = []
        for e in enemy_units:
            et = int(_num(e, "type", 0))
            if et in IGNORE_ENEMY:
                continue
            visible_enemies.append(e)
            ex, ey = float(e["x"]), float(e["y"])
            etag = int(e["tag"])
            if self.enemy_race is None:
                if et in TERRAN_TYPES:
                    self.enemy_race = "Terran"
                elif et in PROTOSS_TYPES:
                    self.enemy_race = "Protoss"
                elif et in ZERG_TYPES:
                    self.enemy_race = "Zerg"
            if et in ENEMY_STRUCTURES:
                self.known_enemy_structs[etag] = (ex, ey, et)
                if loop < 5000 and dist(ex, ey, self.start[0], self.start[1]) < 65.0:
                    self.proxy_detected = True
                    self.early_rush = True
                if et == 89 and loop < 1700:
                    self.early_rush = True
                if et == 97 and loop < 4200:
                    self.saw_armored = True
                    self.early_rush = True
                if et == 96:
                    self.saw_banelings = True
                if et in {62, 21} and loop < 2600:
                    early_gate_rax += 1
            if et == 105:
                vis_lings += 1
            if et in BANELINGS:
                self.saw_banelings = True
            if et in ARMORED_ENEMIES:
                self.saw_armored = True
            if et in AIR_ENEMIES:
                self.saw_air = True
                if et not in FLYING_BUILDINGS:
                    vis_air_combat += 1
            if et in FLYING_BUILDINGS:
                self.saw_flying_struct = True
            if et == 4:
                self.saw_colossus = True
            if et in CLOAK_ENEMIES or et in CLOAK_TECH:
                self.saw_cloak = True
            if loop < 4500 and et not in WORKERS and et not in NON_COMBAT_AIR and et not in ENEMY_STRUCTURES:
                if dist(ex, ey, self.start[0], self.start[1]) < 52.0:
                    early_close_combat += 1
        if vis_air_combat > self.peak_air:
            self.peak_air = vis_air_combat
        if vis_lings > self.saw_lings:
            self.saw_lings = vis_lings
        if early_close_combat >= 2 or (early_close_combat >= 1 and loop < 2800) or early_gate_rax >= 2:
            self.early_rush = True

        # Detect invisible attackers
        damaged_invis_pt = None
        for u in self_units:
            tag = int(u["tag"])
            hp = float(_num(u, "health", 0.0))
            old_hp = self.prev_hp.get(tag)
            if old_hp is not None and hp < old_hp - 1.5:
                ux, uy = float(u["x"]), float(u["y"])
                if not any(dist(ux, uy, e["x"], e["y"]) < 13.0 for e in visible_enemies):
                    self.invis_hits += 1
                    damaged_invis_pt = (ux, uy)
            self.prev_hp[tag] = hp
        if self.invis_hits >= 3:
            self.saw_cloak = True

        for stag, (sx_e, sy_e, _st) in list(self.known_enemy_structs.items()):
            if stag not in enemy_tags and any(dist(u["x"], u["y"], sx_e, sy_e) < 7.5 for u in self_units):
                self.known_enemy_structs.pop(stag, None)
        exp_centers = [e["center"] for e in self.expansions]
        for pt in self.enemy_starts + exp_centers + self.sweep_points:
            if any(dist(u["x"], u["y"], pt[0], pt[1]) < 8.5 for u in self_units):
                self.visited_at[pt] = loop

        # Pending builds
        new_pending = []
        for pb in self.pending_builds:
            ab = pb["ability"]
            px, py = pb["x"], pb["y"]
            types = BUILD_TO_TYPE.get(ab, set())
            if any(int(_num(b, "type", 0)) in types and dist(b["x"], b["y"], px, py) < 3.5 for b in my_buildings):
                continue
            scv_u = self_by_tag.get(pb["scv"])
            age = loop - pb["loop"]
            if scv_u is not None and ab in (scv_u.get("orders") or []) and age < 420:
                new_pending.append(pb)
            elif age < 16:
                new_pending.append(pb)
            else:
                self._add_bad(px, py, 2.5 if ab in {BUILD_DEPOT, BUILD_TURRET} else 3.4, loop + 2000)
                if pb.get("exp_idx") is not None:
                    ei = pb["exp_idx"]
                    self.exp_fail_counts[ei] = self.exp_fail_counts.get(ei, 0) + 1
        self.pending_builds = new_pending

        def pending_count(ab):
            return sum(1 for pb in self.pending_builds if pb["ability"] == ab)

        # Research tracking
        for ab, (btag, sloop) in list(self.research_started.items()):
            bu = self_by_tag.get(btag)
            if bu is None:
                self.research_started.pop(ab, None)
                self.research_seen_active.discard(ab)
                continue
            if ab in (bu.get("orders") or []):
                self.research_seen_active.add(ab)
            elif loop - sloop >= 48:
                if ab in self.research_seen_active and loop - sloop >= 500:
                    self.research_done.add(ab)
                else:
                    self.research_fails[ab] = self.research_fails.get(ab, 0) + 1
                self.research_started.pop(ab, None)
                self.research_seen_active.discard(ab)

        # Bunker cargo tracking
        done_bunker_tags = {int(b["tag"]) for b in done_bunkers}
        for bt in list(self.bunker_cargo.keys()):
            if bt not in done_bunker_tags:
                self.bunker_cargo.pop(bt, None)
                self.bunker_candidates.pop(bt, None)
        all_bunker_cand_tags = set()
        for b in done_bunkers:
            bt = int(b["tag"])
            cands = self.bunker_candidates.setdefault(bt, {})
            for mtag, (exp, cost) in list(cands.items()):
                if mtag not in self_by_tag:
                    pp = self.prev_pos.get(mtag)
                    php = self.prev_hp.get(mtag, 45.0)
                    if pp is not None and dist(pp[0], pp[1], b["x"], b["y"]) < 4.8 and php > 12.0:
                        self.bunker_cargo[bt] = min(4, self.bunker_cargo.get(bt, 0) + cost)
                    cands.pop(mtag, None)
                elif loop > exp:
                    cands.pop(mtag, None)
                else:
                    all_bunker_cand_tags.add(mtag)
        for u in self_units:
            self.prev_pos[int(u["tag"])] = (float(u["x"]), float(u["y"]))

        # Threat classification
        base_pts = [(float(c["x"]), float(c["y"])) for c in ccs] or [self.start]
        front_cc = max(base_pts, key=lambda p: dist(p[0], p[1], self.start[0], self.start[1]))
        home_combat_threats, main_combat_intruders, main_melee_combat = [], [], []
        enemy_workers_near, enemy_workers_main = [], []
        for e in visible_enemies:
            et = int(_num(e, "type", 0))
            if et in NON_COMBAT_AIR:
                continue
            ex, ey = float(e["x"]), float(e["y"])
            near_base = any(dist(ex, ey, bx, by) < 28.0 for bx, by in base_pts)
            close_main = dist(ex, ey, self.start[0], self.start[1]) < 18.0
            if et in WORKERS:
                if near_base:
                    enemy_workers_near.append(e)
                if close_main:
                    enemy_workers_main.append(e)
                continue
            if et in ENEMY_STRUCTURES:
                if et in STATIC_DEF_ENEMY and near_base:
                    home_combat_threats.append(e)
                    if close_main:
                        main_combat_intruders.append(e)
                continue
            if near_base:
                home_combat_threats.append(e)
            if close_main:
                main_combat_intruders.append(e)
                if et in MELEE_COMBAT:
                    main_melee_combat.append(e)
        if len(enemy_workers_near) >= 3:
            home_combat_threats.extend(enemy_workers_near)
            if loop < 4800:
                self.early_rush = True
        if len(enemy_workers_main) >= 3:
            main_combat_intruders.extend(enemy_workers_main)
        if self.early_rush and not home_combat_threats and ((len(tanks_all) >= 1 or len(hellions) >= 3) and food_army >= 16 and loop >= 4800 or loop >= 7200):
            self.early_rush = False

        # Lower depots
        raised_depots = [int(d["tag"]) for d in done_depots if int(_num(d, "type", 0)) == DEPOT]
        if raised_depots:
            add_cmd(DEPOT_LOWER, raised_depots)

        # Busy SCVs
        busy_scvs = set()
        if self.scout_tag in self_tags:
            busy_scvs.add(self.scout_tag)
        if self.third_scout_tag in self_tags:
            busy_scvs.add(self.third_scout_tag)
        for pb in self.pending_builds:
            busy_scvs.add(pb["scv"])
        for s in scvs:
            ords = s.get("orders") or []
            if any(o in BUILD_ABILITIES or o == REPAIR_SCV for o in ords):
                busy_scvs.add(int(s["tag"]))

        def nearest_mineral(px, py):
            return min(minerals, key=lambda m: dist(px, py, m["x"], m["y"])) if minerals else None

        main_minerals = [m for m in minerals if dist(m["x"], m["y"], self.start[0], self.start[1]) < 12.0]

        def pick_scv(tx, ty, allow_gas=False, min_hp=1.0):
            best, best_d = None, 1e9
            for s in scvs:
                st = int(s["tag"])
                if st in busy_scvs or st in self.scv_fighters:
                    continue
                if float(_num(s, "health", 45.0)) < min_hp:
                    continue
                ords = s.get("orders") or []
                if not allow_gas and HARVEST_SCV in ords:
                    if any(dist(s["x"], s["y"], r["x"], r["y"]) < 3.6 for r in done_refs):
                        continue
                d = dist(s["x"], s["y"], tx, ty) - (6.0 if not ords else 0.0)
                if d < best_d:
                    best_d, best = d, s
            return best

        # Resume stalled buildings (avoid feeding SCVs into melee packs)
        for b in my_buildings:
            bt = int(b["tag"])
            bp = float(_num(b, "build", 1.0))
            btype_u = int(_num(b, "type", 0))
            if bp >= 1.0 or btype_u in ADDONS:
                self.build_prog.pop(bt, None)
                continue
            prev = self.build_prog.get(bt)
            if prev is None or bp > prev[0] + 1e-4:
                self.build_prog[bt] = (bp, loop)
            elif loop - prev[1] >= 48:
                if btype_u != BUNKER and any(dist(b["x"], b["y"], e["x"], e["y"]) < 4.5 for e in main_melee_combat):
                    continue
                s = pick_scv(b["x"], b["y"], allow_gas=True, min_hp=24.0)
                if s is not None and add_cmd(SMART, [s["tag"]], target=bt):
                    busy_scvs.add(int(s["tag"]))
                    self.build_prog[bt] = (bp, loop)

        # Safe SCV Repair
        for s in scvs:
            if REPAIR_SCV in (s.get("orders") or []) and float(_num(s, "health", 45.0)) < 22.0:
                nm = nearest_mineral(s["x"], s["y"])
                if nm is not None:
                    add_cmd(HARVEST_SCV, [s["tag"]], target=nm["tag"])
                    busy_scvs.discard(int(s["tag"]))

        max_total_rep = 0 if len(scvs) <= 7 else min(4, max(1, (len(scvs) - 6) // 3))
        cur_total_rep = sum(1 for s in scvs if REPAIR_SCV in (s.get("orders") or []))
        if minerals_val >= 5 and cur_total_rep < max_total_rep:
            rep_targets = []
            for b in done_bunkers:
                if float(_num(b, "health", 400.0)) < 385.0:
                    rep_targets.append((0 if home_combat_threats else 2, min(3, max_total_rep), b))
            for u in hellions + tanks_all + thors:
                mhp = MAX_HP.get(int(_num(u, "type", 0)), 175)
                if float(_num(u, "health", mhp)) < mhp * 0.85 and any(dist(u["x"], u["y"], bx, by) < 22.0 for bx, by in base_pts):
                    rep_targets.append((1, min(2, max_total_rep), u))
            for b in turrets + done_ccs + done_raxes + done_facs:
                mhp = MAX_HP.get(int(_num(b, "type", 0)), 1000)
                if float(_num(b, "health", mhp)) < mhp * 0.65:
                    rep_targets.append((3, 1, b))
            rep_targets.sort(key=lambda x: x[0])
            for _prio, want_r, tgt in rep_targets[:2]:
                if cur_total_rep >= max_total_rep:
                    break
                cur_r = sum(1 for s in scvs if REPAIR_SCV in (s.get("orders") or []) and dist(s["x"], s["y"], tgt["x"], tgt["y"]) < 6.5)
                for _ in range(max(0, min(want_r - cur_r, max_total_rep - cur_total_rep))):
                    s = pick_scv(tgt["x"], tgt["y"], allow_gas=bool(home_combat_threats), min_hp=28.0)
                    if s is not None and dist(s["x"], s["y"], tgt["x"], tgt["y"]) < 22.0:
                        if add_cmd(REPAIR_SCV, [s["tag"]], target=tgt["tag"]):
                            busy_scvs.add(int(s["tag"]))
                            cur_total_rep += 1

        # Early SCV scout
        if loop >= 400 and self.scout_stage < 3:
            su = self_by_tag.get(self.scout_tag)
            if su is None and self.scout_stage == 0 and len(scvs) >= 13:
                s = pick_scv(self.map_center[0], self.map_center[1])
                if s is not None:
                    self.scout_tag = int(s["tag"])
                    busy_scvs.add(self.scout_tag)
                    su = s
            if su is not None:
                if float(_num(su, "health", 45.0)) < 24.0 and self.scout_stage == 1:
                    self.scout_stage = 2
                if self.scout_stage == 0:
                    if len(self.expansions) >= 2:
                        self.scout_stage = 1
                        self.scout_last_cmd = -100
                    elif self.nat_probes:
                        np0 = self.nat_probes[0]
                        if dist(su["x"], su["y"], np0[0], np0[1]) < 6.0:
                            self.scout_stage = 1
                            self.scout_last_cmd = -100
                        elif not (su.get("orders") or []) or loop - self.scout_last_cmd >= 64:
                            add_cmd(MOVE, [self.scout_tag], point=np0)
                            self.scout_last_cmd = loop
                if self.scout_stage == 1:
                    if self.enemy_race is not None and len(self.known_enemy_structs) >= 1 and loop >= 1650:
                        self.scout_stage = 2
                        self.scout_last_cmd = -100
                    elif self.scout_es_idx >= len(self.enemy_starts) or loop > 3600:
                        self.scout_stage = 2
                        self.scout_last_cmd = -100
                    else:
                        es_pt = self.enemy_starts[self.scout_es_idx]
                        if dist(su["x"], su["y"], es_pt[0], es_pt[1]) < 10.0:
                            self.scout_es_idx += 1
                            self.scout_last_cmd = -100
                        elif not (su.get("orders") or []) or loop - self.scout_last_cmd >= 64:
                            add_cmd(MOVE, [self.scout_tag], point=es_pt)
                            self.scout_last_cmd = loop
                if self.scout_stage == 2:
                    if dist(su["x"], su["y"], self.start[0], self.start[1]) < 10.0:
                        self.scout_stage = 3
                        self.scout_tag = None
                    elif not (su.get("orders") or []) or loop - self.scout_last_cmd >= 64:
                        add_cmd(MOVE, [self.scout_tag], point=self.start)
                        self.scout_last_cmd = loop
            elif self.scout_tag is not None:
                self.scout_stage = 3
                self.scout_tag = None

        # Midgame 3rd base scout
        if loop > 4800 and len(self.expansions) < 3 and len(ccs) >= 2 and self.third_probe_idx < len(self.third_probes):
            tu = self_by_tag.get(self.third_scout_tag)
            if tu is None and len(scvs) >= 22:
                tp = self.third_probes[self.third_probe_idx]
                s = pick_scv(tp[0], tp[1])
                if s is not None:
                    self.third_scout_tag = int(s["tag"])
                    busy_scvs.add(self.third_scout_tag)
                    tu = s
            if tu is not None:
                tp = self.third_probes[self.third_probe_idx]
                if dist(tu["x"], tu["y"], tp[0], tp[1]) < 6.0:
                    self.third_probe_idx += 1
                    self.third_last_cmd = -100
                elif not (tu.get("orders") or []) or loop - self.third_last_cmd >= 64:
                    add_cmd(MOVE, [self.third_scout_tag], point=tp)
                    self.third_last_cmd = loop
        elif self.third_scout_tag is not None:
            self.third_scout_tag = None

        # Smart SCV defense & mineral-walk evasion
        has_loaded_bunker = any(self.bunker_cargo.get(int(b["tag"]), 0) > 0 for b in done_bunkers)
        local_main_army = [u for u in bio + hellions + tanks_all if dist(u["x"], u["y"], self.start[0], self.start[1]) < 20.0]
        pull_scout = not main_combat_intruders and 1 <= len(enemy_workers_main) <= 2 and not local_main_army and len(scvs) >= 10
        pull_worker_rush = len(enemy_workers_main) >= 3 and not main_melee_combat and not has_loaded_bunker and len(scvs) >= 6
        pull_desperate = loop < 3400 and not hellions and not tanks_all and not has_loaded_bunker and len(main_combat_intruders) > 0 and len(local_main_army) < 3 and len(scvs) >= 9

        if pull_scout or pull_worker_rush or pull_desperate:
            pull_tgts = enemy_workers_main if (pull_scout or pull_worker_rush) else main_combat_intruders
            if pull_scout:
                want_pull = min(2, len(enemy_workers_main) + 1)
            elif pull_worker_rush:
                want_pull = min(max(0, len(scvs) - 2), len(enemy_workers_main) + 2)
            else:
                want_pull = min(max(0, len(scvs) - 6), max(4, len(pull_tgts) * 2))
            self.scv_fighters = {t for t in self.scv_fighters if t in self_tags}
            if len(self.scv_fighters) > want_pull:
                excess = list(self.scv_fighters)[want_pull:]
                for t in excess:
                    self.scv_fighters.discard(t)
                nm = nearest_mineral(self.start[0], self.start[1])
                if excess and nm is not None:
                    add_cmd(HARVEST_SCV, excess, target=nm["tag"])
            if len(self.scv_fighters) < want_pull:
                t0 = pull_tgts[0]
                cands = sorted(
                    [s for s in scvs if int(s["tag"]) not in busy_scvs and int(s["tag"]) not in self.scv_fighters and float(_num(s, "health", 45.0)) >= 24.0],
                    key=lambda s: dist(s["x"], s["y"], t0["x"], t0["y"]),
                )
                for s in cands[:want_pull - len(self.scv_fighters)]:
                    self.scv_fighters.add(int(s["tag"]))
            for t in [t for t in list(self.scv_fighters) if float(_num(self_by_tag[t], "health", 45.0)) < 20.0]:
                self.scv_fighters.discard(t)
                nm = nearest_mineral(self.start[0], self.start[1])
                if nm is not None:
                    add_cmd(HARVEST_SCV, [t], target=nm["tag"])
            if self.scv_fighters:
                t0 = min(pull_tgts, key=lambda e: dist(e["x"], e["y"], self.start[0], self.start[1]))
                add_cmd(ATTACK, list(self.scv_fighters), point=(t0["x"], t0["y"]))
        elif self.scv_fighters:
            ret = [t for t in self.scv_fighters if t in self_tags]
            self.scv_fighters.clear()
            nm = nearest_mineral(self.start[0], self.start[1])
            if ret and nm is not None:
                add_cmd(HARVEST_SCV, ret, target=nm["tag"])

        # Mineral-walk threatened SCVs away from melee attackers (ignores unit collision!)
        if main_melee_combat and not pull_desperate and main_minerals:
            fled = 0
            for s in scvs:
                if fled >= 5:
                    break
                st = int(s["tag"])
                if st in busy_scvs or st in self.scv_fighters:
                    continue
                ne = min(main_melee_combat, key=lambda e: dist(s["x"], s["y"], e["x"], e["y"]))
                if dist(s["x"], s["y"], ne["x"], ne["y"]) < 3.0:
                    far_m = max(main_minerals, key=lambda m: dist(m["x"], m["y"], ne["x"], ne["y"]))
                    add_cmd(HARVEST_SCV, [st], target=far_m["tag"])
                    fled += 1

        # Idle SCVs -> minerals
        if minerals:
            idle_scvs = [s for s in scvs if not (s.get("orders") or []) and int(s["tag"]) not in busy_scvs and int(s["tag"]) not in self.scv_fighters]
            for s in idle_scvs[:8]:
                best_cc = None
                if done_ccs:
                    undersat = [c for c in done_ccs if int(_num(c, "assigned", 0)) < max(1, int(_num(c, "ideal", 16)))]
                    best_cc = min(undersat or done_ccs, key=lambda c: dist(s["x"], s["y"], c["x"], c["y"]))
                nm = nearest_mineral(best_cc["x"], best_cc["y"]) if best_cc is not None else nearest_mineral(s["x"], s["y"])
                if nm is not None:
                    add_cmd(HARVEST_SCV, [s["tag"]], target=nm["tag"])

        # Gas saturation (pull off gas if mineral-starved with high gas!)
        if done_refs:
            if len(scvs) <= 11 or (vespene_val >= 220 and minerals_val < 160 and len(scvs) <= 20):
                desired_gas = 0
            elif vespene_val >= 350 and minerals_val < 220:
                desired_gas = 1
            elif len(scvs) <= 14:
                desired_gas = 2
            else:
                desired_gas = 3
            if desired_gas == 0 and minerals:
                gas_pull = [
                    int(s["tag"]) for s in scvs
                    if int(s["tag"]) not in busy_scvs and int(s["tag"]) not in self.scv_fighters
                    and HARVEST_SCV in (s.get("orders") or [])
                    and any(dist(s["x"], s["y"], r["x"], r["y"]) < 3.6 for r in done_refs)
                ]
                if gas_pull:
                    nm = nearest_mineral(self.start[0], self.start[1])
                    if nm is not None:
                        add_cmd(HARVEST_SCV, gas_pull, target=nm["tag"])
            else:
                for r in done_refs:
                    rt = int(r["tag"])
                    ass = int(_num(r, "assigned", 0))
                    if ass < desired_gas and loop >= self.ref_assign_cd.get(rt, -100):
                        sent = 0
                        for _ in range(min(3, desired_gas - ass)):
                            s = pick_scv(r["x"], r["y"])
                            if s is not None and dist(s["x"], s["y"], r["x"], r["y"]) < 18.0:
                                if add_cmd(HARVEST_SCV, [s["tag"]], target=rt):
                                    busy_scvs.add(int(s["tag"]))
                                    sent += 1
                        if sent > 0:
                            self.ref_assign_cd[rt] = loop + 48

        # Mineral rebalancing
        if loop - self.last_rebal_loop >= 96 and len(done_ccs) >= 2 and minerals:
            self.last_rebal_loop = loop
            over = [c for c in done_ccs if int(_num(c, "assigned", 0)) > int(_num(c, "ideal", 16)) + 1]
            under = [c for c in done_ccs if int(_num(c, "assigned", 0)) < int(_num(c, "ideal", 16)) - 1]
            if over and under:
                oc, uc = over[0], min(under, key=lambda c: int(_num(c, "assigned", 0)))
                nm = nearest_mineral(uc["x"], uc["y"])
                if nm is not None and dist(nm["x"], nm["y"], uc["x"], uc["y"]) < 12.0:
                    cnt = min(3, int(_num(oc, "assigned", 0)) - int(_num(oc, "ideal", 16)))
                    cands = [s for s in scvs if int(s["tag"]) not in busy_scvs and int(s["tag"]) not in self.scv_fighters and dist(s["x"], s["y"], oc["x"], oc["y"]) < 10.0]
                    if cands:
                        add_cmd(HARVEST_SCV, [s["tag"] for s in cands[:cnt]], target=nm["tag"])

        # Orbital Command: Scan & MULEs
        if orbitals:
            scan_pt = None
            cloaked_vis = [e for e in visible_enemies if int(_num(e, "type", 0)) in CLOAK_ENEMIES and any(dist(e["x"], e["y"], u["x"], u["y"]) < 13.0 for u in all_combat)]
            if cloaked_vis:
                scan_pt = (cloaked_vis[0]["x"], cloaked_vis[0]["y"])
            elif damaged_invis_pt is not None and self.invis_hits >= 2:
                scan_pt = damaged_invis_pt
            if scan_pt is not None and loop - self.last_scan_loop >= 200:
                oc_scan = max(orbitals, key=lambda c: float(_num(c, "energy", 0.0)))
                if float(_num(oc_scan, "energy", 0.0)) >= 50.0 and add_cmd(SCAN, [oc_scan["tag"]], point=scan_pt):
                    self.last_scan_loop = loop
                    self.invis_hits = 0
            reserve_oc = orbitals[0]["tag"] if self.saw_cloak else -1
            for oc in orbitals:
                min_en = 100.0 if oc["tag"] == reserve_oc else 50.0
                if float(_num(oc, "energy", 0.0)) >= min_en and minerals:
                    near_m = [m for m in minerals if dist(m["x"], m["y"], oc["x"], oc["y"]) < 12.0]
                    m_tgt = max(near_m, key=lambda m: int(_num(m, "mineral_contents", 0))) if near_m else nearest_mineral(oc["x"], oc["y"])
                    if m_tgt is not None:
                        add_cmd(CALLDOWN_MULE, [oc["tag"]], target=m_tgt["tag"])

        # === ECONOMY & PRODUCTION ===
        m_avail = minerals_val
        g_avail = vespene_val
        anchors = base_pts
        builds_this_step = 0
        prod_used = set()

        def try_build(ab, m_cost, g_cost, need_addon=False, near_minerals=False, custom_anchors=None):
            nonlocal m_avail, g_avail, builds_this_step
            if builds_this_step >= 3 or m_avail < m_cost or g_avail < g_cost:
                return False
            spot = self._find_build_spot(ab, custom_anchors or anchors, my_buildings, resources, loop, need_addon=need_addon, near_minerals=near_minerals)
            if spot is None:
                return False
            s = pick_scv(spot[0], spot[1], min_hp=20.0)
            if s is None:
                return False
            if add_cmd(ab, [s["tag"]], point=spot):
                busy_scvs.add(int(s["tag"]))
                self.pending_builds.append({"ability": ab, "x": spot[0], "y": spot[1], "scv": int(s["tag"]), "loop": loop})
                m_avail -= m_cost
                g_avail -= g_cost
                builds_this_step += 1
                return True
            return False

        def try_build_ref():
            nonlocal m_avail, builds_this_step
            if builds_this_step >= 3 or m_avail < 75 or not geysers:
                return False
            for c in done_ccs:
                for g in geysers:
                    if dist(g["x"], g["y"], c["x"], c["y"]) < 11.0:
                        if any(dist(r["x"], r["y"], g["x"], g["y"]) < 2.0 for r in refs):
                            continue
                        if any(pb["ability"] == BUILD_REF and dist(pb["x"], pb["y"], g["x"], g["y"]) < 2.0 for pb in self.pending_builds):
                            continue
                        s = pick_scv(g["x"], g["y"], min_hp=20.0)
                        if s is not None and add_cmd(BUILD_REF, [s["tag"]], target=g["tag"]):
                            busy_scvs.add(int(s["tag"]))
                            self.pending_builds.append({"ability": BUILD_REF, "x": float(g["x"]), "y": float(g["y"]), "scv": int(s["tag"]), "loop": loop})
                            m_avail -= 75
                            builds_this_step += 1
                            return True
            return False

        def try_addon(b, ab, m_cost, g_cost):
            nonlocal m_avail, g_avail
            bt = int(b["tag"])
            if main_combat_intruders:
                return False
            if bt in prod_used or bt in self.addon_blocked or int(_num(b, "addon", 0)) != 0 or (b.get("orders") or []):
                return False
            if m_avail < m_cost or g_avail < g_cost:
                return False
            cnt, last_l = self.addon_attempts.get(bt, (0, -999))
            if loop - last_l < 80:
                return False
            if cnt >= 3:
                self.addon_blocked.add(bt)
                return False
            if add_cmd(ab, [bt]):
                self.addon_attempts[bt] = (cnt + 1, loop)
                prod_used.add(bt)
                m_avail -= m_cost
                g_avail -= g_cost
                return True
            return False

        def try_expand():
            nonlocal m_avail, builds_this_step
            if builds_this_step >= 3 or m_avail < 400 or len(self.expansions) < 2:
                return False
            for ei, exp in enumerate(self.expansions):
                cx0, cy0 = exp["center"]
                if any(dist(cx0, cy0, c["x"], c["y"]) < 10.0 for c in ccs):
                    continue
                if any(pb["ability"] == BUILD_CC and dist(cx0, cy0, pb["x"], pb["y"]) < 10.0 for pb in self.pending_builds):
                    continue
                if any(dist(cx0, cy0, e["x"], e["y"]) < 12.0 for e in visible_enemies):
                    continue
                fi = self.exp_fail_counts.get(ei, 0)
                if fi >= len(exp["cands"]):
                    continue
                pt = exp["cands"][fi]
                if self._is_bad(pt[0], pt[1], loop):
                    continue
                s = pick_scv(pt[0], pt[1], min_hp=20.0)
                if s is not None and add_cmd(BUILD_CC, [s["tag"]], point=pt):
                    busy_scvs.add(int(s["tag"]))
                    self.pending_builds.append({"ability": BUILD_CC, "x": pt[0], "y": pt[1], "scv": int(s["tag"]), "loop": loop, "exp_idx": ei})
                    m_avail -= 400
                    builds_this_step += 1
                    return True
            return False

        def try_research(building, ab, m_cost, g_cost):
            nonlocal m_avail, g_avail
            bt = int(building["tag"])
            if bt in prod_used or (building.get("orders") or []):
                return False
            if ab in self.research_done or ab in self.research_started or self.research_fails.get(ab, 0) >= 3:
                return False
            if m_avail < m_cost or g_avail < g_cost:
                return False
            if add_cmd(ab, [bt]):
                self.research_started[ab] = (bt, loop)
                prod_used.add(bt)
                m_avail -= m_cost
                g_avail -= g_cost
                return True
            return False

        total_rax = len(raxes) + pending_count(BUILD_RAX)
        total_ref = len(refs) + pending_count(BUILD_REF)
        total_cc = len(ccs) + pending_count(BUILD_CC)
        total_bunker = len(bunkers) + pending_count(BUILD_BUNKER)
        total_fac = len(facs) + pending_count(BUILD_FAC)
        total_sp = len(sps) + pending_count(BUILD_SP)
        total_ebay = len(ebays) + pending_count(BUILD_EBAY)
        total_armory = len(armories) + pending_count(BUILD_ARMORY)

        def train_bio():
            nonlocal m_avail, g_avail, food_used
            for r in done_raxes:
                rt = int(r["tag"])
                if rt in prod_used:
                    continue
                atag = int(_num(r, "addon", 0))
                au = self_by_tag.get(atag)
                atype = int(_num(au, "type", 0)) if (au is not None and float(_num(au, "build", 0.0)) >= 1.0) else 0
                cap = 2 if atype == RAX_RE else 1
                if len(r.get("orders") or []) >= cap:
                    continue
                need_aa = self.saw_air and len(marines) < 10
                want_marauder = (
                    atype == RAX_TL and not need_aa and g_avail >= 25 and m_avail >= 100 and food_used + 2 <= food_cap
                    and (self.saw_armored or self.saw_banelings or self.enemy_race == "Protoss" or g_avail >= 200 or len(marauders) * 2 < len(marines))
                )
                if want_marauder:
                    if add_cmd(TRAIN_MARAUDER, [rt]):
                        prod_used.add(rt)
                        m_avail -= 100
                        g_avail -= 25
                        food_used += 2
                elif m_avail >= 50 and food_used + 1 <= food_cap:
                    if add_cmd(TRAIN_MARINE, [rt]):
                        prod_used.add(rt)
                        m_avail -= 50
                        food_used += 1

        # Decide Hellion anti-ling mode
        anti_ling_mode = (
            (self.enemy_race == "Zerg" and not self.saw_armored and (self.hellions_built < 4 or self.saw_lings >= 12))
            or len(main_melee_combat) >= 3
        )
        want_hellions = 0
        if anti_ling_mode:
            want_hellions = 6 if (self.saw_lings >= 14 or len(main_melee_combat) >= 6) else 4
        elif self.enemy_race == "Zerg" and not self.saw_armored and len(hellions) < 2 and loop < 6000:
            want_hellions = 2

        # 1. Supply Depots
        building_depots = sum(1 for d in depots if float(_num(d, "build", 0.0)) < 1.0) + pending_count(BUILD_DEPOT)
        building_ccs = sum(1 for c in ccs if float(_num(c, "build", 0.0)) < 1.0) + pending_count(BUILD_CC)
        eff_cap = food_cap + 8 * building_depots + 15 * building_ccs
        if food_cap < 200:
            buf = 2 if food_cap <= 15 else (4 if food_cap <= 31 else (8 if food_cap <= 62 else 14))
            max_sim = 1 if food_cap <= 39 else (2 if food_cap <= 94 else 3)
            if food_used + buf >= eff_cap and building_depots < max_sim:
                if not try_build(BUILD_DEPOT, 100, 0) and m_avail < 100 and (not home_combat_threats or food_used + 1 >= food_cap):
                    m_avail = 0

        # 2. NEVER let Rax #1 sit idle when we have < 6 bio or are under attack!
        if done_raxes and (home_combat_threats or len(bio) < 6):
            train_bio()

        # 3. Core Opening: Rax #1 -> Ref #1 -> Bunker #1 -> Orbital + Factory + Rax #2
        if len(done_depots) >= 1 and total_rax < 1:
            if not try_build(BUILD_RAX, 150, 0, need_addon=True) and m_avail < 150:
                m_avail = 0
        if total_rax >= 1 and total_ref < 1:
            try_build_ref()
        if len(done_raxes) >= 1 and total_bunker < 1:
            if not try_build(BUILD_BUNKER, 100, 0, custom_anchors=[self.start]) and m_avail < 100 and not home_combat_threats:
                m_avail = 0
        if self.enemy_race == "Zerg" and (self.early_rush or self.saw_lings >= 8 or len(main_melee_combat) >= 4) and len(done_raxes) >= 1 and total_bunker == 1 and len(bio) >= 2:
            try_build(BUILD_BUNKER, 100, 0, near_minerals=True, custom_anchors=[self.start])

        # Fast Orbital Command on finished CCs
        for c in done_ccs:
            ct = int(c["tag"])
            if ct in prod_used or int(_num(c, "type", 0)) != CC or (c.get("orders") or []):
                continue
            if len(done_raxes) >= 1 and total_bunker >= 1 and not main_combat_intruders:
                if m_avail >= 150:
                    if add_cmd(UPGRADE_ORBITAL, [ct]):
                        prod_used.add(ct)
                        m_avail -= 150
                elif len(scvs) >= 16 and len(bio) >= 1:
                    m_avail = 0

        # Factory #1 (fast!) & Rax #2
        if len(done_raxes) >= 1 and total_fac < 1 and g_avail >= 100:
            if not try_build(BUILD_FAC, 150, 100, need_addon=True) and m_avail < 150 and not home_combat_threats and len(bio) >= 2:
                m_avail = 0
        if total_rax == 1 and len(done_raxes) >= 1 and total_bunker >= 1 and (total_fac >= 1 or len(orbitals) >= 1 or any(UPGRADE_ORBITAL in (c.get("orders") or []) for c in ccs) or home_combat_threats):
            try_build(BUILD_RAX, 150, 0, need_addon=True)

        # 4. Factory Production: Hellions first vs Zerglings/melee, TechLab -> Tanks/Thors otherwise!
        want_thors = 3 if (self.peak_air >= 5 and done_armories) else (1 if (done_armories and g_avail >= 350 and len(tanks_all) >= 4) else 0)
        want_tanks = 12 if (self.saw_armored or self.saw_banelings or self.enemy_race == "Zerg" or self.proxy_detected) else 9
        for f in done_facs:
            ft = int(f["tag"])
            if ft in prod_used or (f.get("orders") or []):
                continue
            atag = int(_num(f, "addon", 0))
            au = self_by_tag.get(atag)
            has_tl = au is not None and int(_num(au, "type", 0)) == FAC_TL and float(_num(au, "build", 0.0)) >= 1.0
            # Train Hellions immediately if anti-ling mode or melee units inside main base without TL
            if len(hellions) < want_hellions and (not has_tl or len(main_melee_combat) >= 4):
                if m_avail >= 100 and food_used + 2 <= food_cap:
                    if add_cmd(TRAIN_HELLION, [ft]):
                        prod_used.add(ft)
                        m_avail -= 100
                        food_used += 2
                        continue
                elif len(hellions) < 3 and len(bio) >= 3:
                    m_avail = 0
                    continue
            if not has_tl and atag == 0 and ft not in self.addon_blocked:
                if len(hellions) >= want_hellions and not main_combat_intruders:
                    if g_avail >= 25:
                        if not try_addon(f, BUILD_FAC_TL, 50, 25) and m_avail < 50:
                            m_avail = 0
                continue
            if has_tl:
                if len(thors) < want_thors and m_avail >= 300 and g_avail >= 200 and food_used + 6 <= food_cap:
                    if add_cmd(TRAIN_THOR, [ft]):
                        prod_used.add(ft)
                        m_avail -= 300
                        g_avail -= 200
                        food_used += 6
                elif len(tanks_all) < want_tanks and food_used + 3 <= food_cap and g_avail >= 125:
                    if m_avail >= 150:
                        if add_cmd(TRAIN_TANK, [ft]):
                            prod_used.add(ft)
                            m_avail -= 150
                            g_avail -= 125
                            food_used += 3
                    elif (len(tanks_all) < 3 or home_combat_threats) and len(bio) >= 4:
                        m_avail = 0
                        g_avail = max(0, g_avail - 125)

        # SCV Production
        target_scvs = min(64, max(20, 21 * len(ccs)))
        if (self.early_rush or self.proxy_detected) and loop < 4600 and len(scvs) >= 20:
            target_scvs = 20
        for c in done_ccs:
            ct = int(c["tag"])
            if len(scvs) >= target_scvs or ct in prod_used or (c.get("orders") or []):
                continue
            if int(_num(c, "type", 0)) == CC and len(done_raxes) >= 1 and total_bunker >= 1 and len(scvs) >= 16 and not main_combat_intruders:
                continue
            if m_avail >= 50 and food_used < food_cap:
                if add_cmd(TRAIN_SCV, [ct]):
                    prod_used.add(ct)
                    m_avail -= 50
                    food_used += 1

        # Starport: Medivacs & Vikings
        want_vikings = max(3, min(14, self.peak_air + 2)) if (self.saw_air or self.saw_colossus or self.saw_flying_struct) else (2 if loop >= 8500 else 0)
        want_medivacs = min(8, max(2, len(bio) // 6))
        for sp in done_sps:
            st = int(sp["tag"])
            if st in prod_used or food_used + 2 > food_cap:
                continue
            atag = int(_num(sp, "addon", 0))
            au = self_by_tag.get(atag)
            has_re = au is not None and int(_num(au, "type", 0)) == SP_RE and float(_num(au, "build", 0.0)) >= 1.0
            if len(sp.get("orders") or []) >= (2 if has_re else 1):
                continue
            if len(vikings) < want_vikings and (len(medivacs) >= 2 or self.peak_air >= 5 or self.saw_flying_struct):
                if m_avail >= 150 and g_avail >= 75 and add_cmd(TRAIN_VIKING, [st]):
                    prod_used.add(st)
                    m_avail -= 150
                    g_avail -= 75
                    food_used += 2
                    continue
            if len(medivacs) < want_medivacs and m_avail >= 100 and g_avail >= 100 and add_cmd(TRAIN_MEDIVAC, [st]):
                prod_used.add(st)
                m_avail -= 100
                g_avail -= 100
                food_used += 2

        # Regular Bio Production
        train_bio()

        # 5. Expansions, Tech & Scaling
        tank_started = len(tanks_all) >= 1 or any(TRAIN_TANK in (f.get("orders") or []) for f in facs)
        # Natural Expansion & 3rd/4th Base
        want_cc2 = (
            total_cc < 2 and total_fac >= 1 and total_rax >= 2 and not home_combat_threats
            and (not self.early_rush or tank_started or len(hellions) >= 3 or loop >= 4800)
        )
        want_cc3 = (
            total_cc == 2 and len(done_ccs) >= 2 and total_sp >= 1 and not home_combat_threats
            and (len(scvs) >= 32 or m_avail >= 520 or loop >= 7200)
        )
        want_cc4 = (
            total_cc == 3 and len(done_ccs) >= 3 and not home_combat_threats
            and (len(scvs) >= 48 or m_avail >= 700 or loop >= 10800)
        )
        if want_cc2 or want_cc3 or want_cc4:
            if not try_expand() and want_cc2 and m_avail >= 260 and len(bio) + len(hellions) >= 8:
                m_avail = 0

        # Natural Bunker once CC #2 finishes
        if len(done_ccs) >= 2 and total_bunker < 2 and not self.attacking:
            try_build(BUILD_BUNKER, 100, 0, custom_anchors=[front_cc])

        # Refineries (NEVER build Ref #2 before Rax #2 + Fac #1 or when gas is already high!)
        desired_refs = 1
        if total_fac >= 1 and total_rax >= 2 and len(scvs) >= 20 and vespene_val < 180:
            desired_refs = min(2 * len(done_ccs), max(2, len(done_ccs) + 1))
        if total_ref < desired_refs and total_rax >= 1 and (not home_combat_threats or vespene_val < 120):
            try_build_ref()

        # Starport #1
        if len(done_facs) >= 1 and total_sp < 1 and not main_combat_intruders and (total_cc >= 2 or tank_started or len(hellions) >= 3 or loop >= 4800):
            try_build(BUILD_SP, 150, 100, need_addon=True)
        # Starport Reactor
        for sp in done_sps:
            if int(_num(sp, "addon", 0)) == 0 and (len(medivacs) >= 1 or self.saw_air) and not main_combat_intruders:
                try_addon(sp, BUILD_SP_RE, 50, 50)

        # Rax Addons (1-2 TechLabs, rest Reactors)
        tl_count = sum(1 for r in raxes if int(_num(r, "addon", 0)) in {int(tl["tag"]) for tl in rax_tls}) + sum(1 for r in raxes if BUILD_RAX_TL in (r.get("orders") or []))
        want_tl = 2 if (self.saw_armored or self.enemy_race == "Protoss") else 1
        if not main_combat_intruders and (total_fac >= 1 and (len(bio) >= 4 or not home_combat_threats)):
            for r in done_raxes:
                if int(_num(r, "addon", 0)) != 0 or (r.get("orders") or []):
                    continue
                if tl_count < want_tl:
                    if try_addon(r, BUILD_RAX_TL, 50, 25):
                        tl_count += 1
                elif len(done_raxes) >= 2 or total_cc >= 2:
                    try_addon(r, BUILD_RAX_RE, 50, 50)

        # Engineering Bay & Turrets (vs Cloak / Air)
        if total_ebay < 1 and not main_combat_intruders and (self.saw_cloak or self.saw_air or (total_cc >= 2 and total_sp >= 1) or loop >= 5600):
            try_build(BUILD_EBAY, 125, 0)
        if done_ebays and (self.saw_cloak or self.peak_air >= 2):
            for c in done_ccs:
                if not any(dist(t["x"], t["y"], c["x"], c["y"]) < 11.0 for t in turrets) and not any(pb["ability"] == BUILD_TURRET and dist(pb["x"], pb["y"], c["x"], c["y"]) < 11.0 for pb in self.pending_builds):
                    try_build(BUILD_TURRET, 100, 0, near_minerals=True, custom_anchors=[(c["x"], c["y"])])
                    break

        # Armory (enables +2/+2 Bio, Vehicle weapons, Thors)
        if total_armory < 1 and len(done_facs) >= 1 and not main_combat_intruders and (total_cc >= 2 and (len(done_ebays) >= 1 or self.peak_air >= 4) or loop >= 7600):
            try_build(BUILD_ARMORY, 150, 100)

        # Upgrades: Stim -> Combat Shield -> Concussive Shells
        for tl in done_rax_tls:
            if try_research(tl, RES_STIM, 100, 100):
                continue
            if RES_STIM in self.research_done or RES_STIM in self.research_started:
                if try_research(tl, RES_SHIELD, 100, 100):
                    continue
                if len(marauders) >= 2:
                    try_research(tl, RES_CONC, 50, 50)

        # Upgrades: Infantry Weapons & Armor
        for eb in done_ebays:
            done_w = sum(1 for a in RES_INF_WEP if a in self.research_done)
            done_a = sum(1 for a in RES_INF_ARM if a in self.research_done)
            if done_w <= done_a and done_w < 3:
                if done_w == 0 or done_armories:
                    cost = 100 + 75 * done_w
                    if try_research(eb, RES_INF_WEP[done_w], cost, cost):
                        continue
            if done_a < 3:
                if done_a == 0 or done_armories:
                    cost = 100 + 75 * done_a
                    try_research(eb, RES_INF_ARM[done_a], cost, cost)

        # Upgrades: Vehicle Weapons & Plating
        for arm in done_armories:
            done_vw = sum(1 for a in RES_VEH_WEP if a in self.research_done)
            done_va = sum(1 for a in RES_VEH_ARM if a in self.research_done)
            if done_vw <= done_va and done_vw < 3:
                cost = 100 + 75 * done_vw
                if try_research(arm, RES_VEH_WEP[done_vw], cost, cost):
                    continue
            if done_va < 3:
                cost = 100 + 75 * done_va
                try_research(arm, RES_VEH_ARM[done_va], cost, cost)

        # Production Scaling
        desired_rax = min(8, 2 * max(1, len(ccs)) + (1 if m_avail >= 450 else 0))
        if total_rax < desired_rax and (total_cc >= 2 or m_avail >= 300):
            try_build(BUILD_RAX, 150, 0, need_addon=True)
        desired_fac = 2 if (total_cc >= 2 and total_sp >= 1) else 1
        if total_fac < desired_fac and m_avail >= 250 and g_avail >= 150:
            try_build(BUILD_FAC, 150, 100, need_addon=True)
        desired_sp = 2 if (total_cc >= 3 and (self.peak_air >= 5 or self.saw_colossus)) else 1
        if total_sp < desired_sp and total_cc >= 3 and m_avail >= 250 and g_avail >= 150:
            try_build(BUILD_SP, 150, 100, need_addon=True)

        # === COMBAT & ARMY CONTROL ===
        # Decide attacking state
        if not self.attacking:
            if not home_combat_threats:
                if self.enemy_race == "Zerg":
                    ready_z = (food_army >= 36 and len(tanks_all) >= 2 and (len(medivacs) >= 1 or len(bio) >= 14)) or (food_army >= 44 and len(hellions) >= 3) or food_used >= 140
                    if ready_z:
                        self.attacking = True
                else:
                    ready_o = (food_army >= 30 and len(tanks_all) >= 2) or (self.proxy_detected and food_army >= 22 and len(tanks_all) >= 1) or food_used >= 135
                    if ready_o:
                        self.attacking = True
        else:
            if food_army < 10 and home_combat_threats:
                self.attacking = False
            elif food_army < 6 and loop < 9000:
                self.attacking = False

        # Bunker Load / Unload (NEVER unload while home_combat_threats exist!)
        assigned_to_bunker = set(all_bunker_cand_tags)
        if done_bunkers:
            if self.attacking and not home_combat_threats:
                to_unload = [int(b["tag"]) for b in done_bunkers if self.bunker_cargo.get(int(b["tag"]), 0) > 0]
                if to_unload:
                    add_cmd(UNLOAD_BUNKER, to_unload)
                    for bt in to_unload:
                        self.bunker_cargo[bt] = 0
                        self.bunker_candidates[bt] = {}
            else:
                want_fill = bool(home_combat_threats) or self.early_rush or self.enemy_race == "Zerg" or loop < 5400
                if want_fill:
                    for b in done_bunkers:
                        bt = int(b["tag"])
                        used_c = self.bunker_cargo.get(bt, 0) + sum(v[1] for v in self.bunker_candidates.get(bt, {}).values())
                        free_c = 4 - used_c
                        if free_c <= 0:
                            continue
                        cands = sorted(
                            [m for m in marines if int(m["tag"]) not in assigned_to_bunker and dist(m["x"], m["y"], b["x"], b["y"]) < 22.0],
                            key=lambda m: dist(m["x"], m["y"], b["x"], b["y"]),
                        )
                        for m in cands[:free_c]:
                            mt = int(m["tag"])
                            if add_cmd(SMART, [mt], target=bt):
                                self.bunker_candidates.setdefault(bt, {})[mt] = (loop + 80, 1)
                                assigned_to_bunker.add(mt)

        # Rally & Attack Target
        ux, uy = self.base_out
        dxm, dym = self.map_center[0] - front_cc[0], self.map_center[1] - front_cc[1]
        mn = math.hypot(dxm, dym) or 1.0
        rally_pt = (front_cc[0] + (ux * 0.5 + dxm / mn * 0.5) * 6.5, front_cc[1] + (uy * 0.5 + dym / mn * 0.5) * 6.5)

        def pick_attack_point(ref_x, ref_y):
            if home_combat_threats:
                # Prioritize threats near our SCVs/CCs
                t0 = min(home_combat_threats, key=lambda e: min(dist(e["x"], e["y"], bx, by) for bx, by in base_pts))
                return (float(t0["x"]), float(t0["y"]))
            if not self.attacking:
                return rally_pt
            vis_combat = [e for e in visible_enemies if int(_num(e, "type", 0)) not in NON_COMBAT_AIR]
            if vis_combat:
                t0 = min(vis_combat, key=lambda e: dist(ref_x, ref_y, e["x"], e["y"]))
                return (float(t0["x"]), float(t0["y"]))
            if self.known_enemy_structs:
                sx_e, sy_e, _ = min(self.known_enemy_structs.values(), key=lambda p: dist(ref_x, ref_y, p[0], p[1]))
                return (sx_e, sy_e)
            for es in self.enemy_starts:
                if es not in self.visited_at:
                    return es
            if exp_centers:
                unvis_e = [p for p in exp_centers if p not in self.visited_at]
                if unvis_e:
                    return min(unvis_e, key=lambda p: dist(ref_x, ref_y, p[0], p[1]))
            all_pts = self.enemy_starts + exp_centers + self.sweep_points
            return min(all_pts, key=lambda p: (self.visited_at.get(p, -99999), dist(ref_x, ref_y, p[0], p[1])))

        army_cx = sum(u["x"] for u in ground_army) / len(ground_army) if ground_army else front_cc[0]
        army_cy = sum(u["y"] for u in ground_army) / len(ground_army) if ground_army else front_cc[1]
        attack_pt = pick_attack_point(army_cx, army_cy)

        vis_ground = [e for e in visible_enemies if int(_num(e, "type", 0)) not in ALL_AIR_TARGETS]
        vis_air = [e for e in visible_enemies if int(_num(e, "type", 0)) in ALL_AIR_TARGETS]
        vis_melee_all = [e for e in visible_enemies if int(_num(e, "type", 0)) in (MELEE_COMBAT | BANELINGS)]
        stim_ready = RES_STIM in self.research_done

        # Siege Tank Micro
        for tk in tanks_all:
            tt = int(tk["tag"])
            is_sieged = int(_num(tk, "type", 0)) == TANK_S
            tx, ty = float(tk["x"]), float(tk["y"])
            in_range = [e for e in vis_ground if 2.4 <= dist(tx, ty, e["x"], e["y"]) <= 12.8]
            too_close = [e for e in vis_melee_all if dist(tx, ty, e["x"], e["y"]) < 2.2]
            if in_range:
                self.tank_no_target_since.pop(tt, None)
            elif tt not in self.tank_no_target_since:
                self.tank_no_target_since[tt] = loop
            if not is_sieged:
                want_siege = bool(in_range) or (not self.attacking and (self.early_rush or bool(home_combat_threats)) and dist(tx, ty, rally_pt[0], rally_pt[1]) < 6.0)
                if want_siege and loop >= self.tank_cd.get(tt, -100):
                    if add_cmd(SIEGE, [tt]):
                        self.tank_cd[tt] = loop + 64
            else:
                no_tgt_dur = loop - self.tank_no_target_since.get(tt, loop)
                need_move = (self.attacking or bool(home_combat_threats)) and dist(tx, ty, attack_pt[0], attack_pt[1]) > 8.5
                if ((no_tgt_dur >= 48 and need_move) or (too_close and not in_range)) and loop >= self.tank_cd.get(tt, -100):
                    if add_cmd(UNSIEGE, [tt]):
                        self.tank_cd[tt] = loop + 64

        # Unsieged tanks move/attack
        if tanks and (loop - self.last_combat_loop >= 16 or home_combat_threats):
            mov_tanks = [int(tk["tag"]) for tk in tanks if loop >= self.tank_cd.get(int(tk["tag"]), -100)]
            if mov_tanks:
                add_cmd(ATTACK, mov_tanks, point=attack_pt)

        # Hellion Micro (Kite melee & roast Zerglings!)
        if hellions:
            hellion_attack_grp = []
            kited_h = 0
            for h in hellions:
                ht = int(h["tag"])
                hx, hy = float(h["x"]), float(h["y"])
                near_melee = [e for e in vis_melee_all if dist(hx, hy, e["x"], e["y"]) < 10.0]
                if near_melee:
                    ne = min(near_melee, key=lambda e: dist(hx, hy, e["x"], e["y"]))
                    d_ne = dist(hx, hy, ne["x"], ne["y"])
                    if d_ne < 4.5 and loop - self.hellion_shot.get(ht, -100) < 32 and kited_h < 6:
                        dx, dy = hx - float(ne["x"]), hy - float(ne["y"])
                        dn = math.hypot(dx, dy) or 1.0
                        # Slight bias toward home CC when defending
                        bx_u, by_u = self.start[0] - hx, self.start[1] - hy
                        bn = math.hypot(bx_u, by_u) or 1.0
                        if home_combat_threats and dist(hx, hy, self.start[0], self.start[1]) > 7.0:
                            kx, ky = (dx / dn) * 0.7 + (bx_u / bn) * 0.3, (dy / dn) * 0.7 + (by_u / bn) * 0.3
                        else:
                            kx, ky = dx / dn, dy / dn
                        kn = math.hypot(kx, ky) or 1.0
                        add_cmd(MOVE, [ht], point=(hx + kx / kn * 5.0, hy + ky / kn * 5.0))
                        kited_h += 1
                    else:
                        add_cmd(ATTACK, [ht], target=ne["tag"])
                        self.hellion_shot[ht] = loop
                else:
                    hellion_attack_grp.append(ht)
            if hellion_attack_grp and (loop - self.last_combat_loop >= 16 or home_combat_threats):
                if home_combat_threats:
                    add_cmd(ATTACK, hellion_attack_grp, point=attack_pt)
                elif self.attacking:
                    add_cmd(ATTACK, hellion_attack_grp, point=attack_pt)
                else:
                    # Guard main/natural base against ling runbys
                    guard_pt = (front_cc[0] + ux * 4.5, front_cc[1] + uy * 4.5)
                    need_g = [t for t in hellion_attack_grp if dist(self_by_tag[t]["x"], self_by_tag[t]["y"], guard_pt[0], guard_pt[1]) > 6.5]
                    if need_g:
                        add_cmd(ATTACK, need_g, point=guard_pt)

        # Bio Micro (Stim, Kite Banelings/Melee, Batch Attack)
        free_bio = [u for u in bio if int(u["tag"]) not in assigned_to_bunker]
        if free_bio:
            if stim_ready:
                stim_m, stim_r = [], []
                for u in free_bio:
                    ut = int(u["tag"])
                    if loop < self.stim_until.get(ut, 0):
                        continue
                    t_u = int(_num(u, "type", 0))
                    min_hp = 35.0 if t_u == MARINE else 80.0
                    if float(_num(u, "health", 0.0)) < min_hp:
                        continue
                    if any(dist(u["x"], u["y"], e["x"], e["y"]) < 9.5 for e in visible_enemies if int(_num(e, "type", 0)) not in NON_COMBAT_AIR):
                        (stim_m if t_u == MARINE else stim_r).append(ut)
                        self.stim_until[ut] = loop + 240
                if stim_m:
                    add_cmd(STIM_MARINE, stim_m)
                if stim_r:
                    add_cmd(STIM_MARAUDER, stim_r)

            kited_bio = set()
            if vis_melee_all:
                for u in free_bio:
                    if len(kited_bio) >= 8:
                        break
                    ut = int(u["tag"])
                    ux_u, uy_u = float(u["x"]), float(u["y"])
                    ne = min(vis_melee_all, key=lambda e: dist(ux_u, uy_u, e["x"], e["y"]))
                    d_ne = dist(ux_u, uy_u, ne["x"], ne["y"])
                    is_bane = int(_num(ne, "type", 0)) in BANELINGS
                    thresh = 5.5 if is_bane else 3.0
                    if d_ne < thresh and loop >= self.bio_kite_cd.get(ut, -100):
                        dx, dy = ux_u - float(ne["x"]), uy_u - float(ne["y"])
                        dn = math.hypot(dx, dy) or 1.0
                        add_cmd(MOVE, [ut], point=(ux_u + dx / dn * 4.5, uy_u + dy / dn * 4.5))
                        self.bio_kite_cd[ut] = loop + 32
                        kited_bio.add(ut)

            atk_bio = [int(u["tag"]) for u in free_bio if int(u["tag"]) not in kited_bio]
            if atk_bio and (loop - self.last_combat_loop >= 16 or home_combat_threats):
                bio_target_pt = attack_pt
                if not home_combat_threats and self.attacking:
                    near_prio = [e for e in visible_enemies if int(_num(e, "type", 0)) in (HIGH_PRIO_GROUND | AIR_ENEMIES) and dist(e["x"], e["y"], army_cx, army_cy) < 16.0]
                    if near_prio:
                        e0 = min(near_prio, key=lambda e: dist(e["x"], e["y"], army_cx, army_cy))
                        bio_target_pt = (float(e0["x"]), float(e0["y"]))
                add_cmd(ATTACK, atk_bio, point=bio_target_pt)

        # Thor Micro
        if thors:
            want_hi = any(int(_num(e, "type", 0)) in MASSIVE_AIR for e in visible_enemies)
            for th in thors:
                tt = int(th["tag"])
                t_u = int(_num(th, "type", 0))
                if want_hi and t_u == THOR:
                    add_cmd(THOR_HIGH_IMPACT, [tt])
                elif not want_hi and t_u == THOR_AP:
                    add_cmd(THOR_EXPLOSIVE, [tt])
            if loop - self.last_combat_loop >= 16 or home_combat_threats:
                add_cmd(ATTACK, [int(th["tag"]) for th in thors], point=attack_pt)

        # Medivac Micro
        if medivacs and loop - self.last_medivac_loop >= 16:
            self.last_medivac_loop = loop
            if free_bio:
                bcx = sum(u["x"] for u in free_bio) / len(free_bio)
                bcy = sum(u["y"] for u in free_bio) / len(free_bio)
                wounded = sorted(
                    [u for u in free_bio if float(_num(u, "health", 45.0)) < (44.0 if int(_num(u, "type", 0)) == MARINE else 120.0)],
                    key=lambda u: float(_num(u, "health", 45.0)),
                )
                for i, mv in enumerate(medivacs[:6]):
                    mt = int(mv["tag"])
                    if (float(_num(mv, "health", 150.0)) < 100.0 or dist(mv["x"], mv["y"], bcx, bcy) > 12.0) and loop >= self.medivac_boost_cd.get(mt, -100):
                        if add_cmd(MEDIVAC_BOOST, [mt]):
                            self.medivac_boost_cd[mt] = loop + 330
                    if i < len(wounded) and dist(mv["x"], mv["y"], wounded[i]["x"], wounded[i]["y"]) < 15.0:
                        add_cmd(MEDIVAC_HEAL, [mt], target=wounded[i]["tag"])
                    elif dist(mv["x"], mv["y"], bcx, bcy) > 3.5:
                        add_cmd(MOVE, [mt], point=(bcx, bcy))
            else:
                add_cmd(MOVE, [int(m["tag"]) for m in medivacs], point=rally_pt)

        # Viking Micro
        if vikings and loop - self.last_viking_loop >= 16:
            self.last_viking_loop = loop
            landed = [int(v["tag"]) for v in vikings if int(_num(v, "type", 0)) == VIKING_A]
            if landed:
                add_cmd(VIKING_TO_AIR, landed)
            v_air = [int(v["tag"]) for v in vikings if int(_num(v, "type", 0)) == VIKING_F]
            if v_air:
                air_prio = [e for e in vis_air if int(_num(e, "type", 0)) not in NON_COMBAT_AIR] or vis_air
                if air_prio:
                    tgt_a = min(air_prio, key=lambda e: dist(army_cx, army_cy, e["x"], e["y"]))
                    add_cmd(ATTACK, v_air, target=tgt_a["tag"])
                elif self.attacking:
                    add_cmd(ATTACK, v_air, point=attack_pt)
                else:
                    add_cmd(MOVE, v_air, point=rally_pt)

        # Split-hunt when attacking and no enemy visible or known
        if self.attacking and not visible_enemies and not self.known_enemy_structs and loop - self.last_hunt_loop >= 64:
            self.last_hunt_loop = loop
            hunters = (vikings[:2] + hellions[:2] + free_bio[:2])[:3]
            hunt_pts = sorted(
                self.enemy_starts + exp_centers + self.sweep_points,
                key=lambda p: (self.visited_at.get(p, -99999), dist(army_cx, army_cy, p[0], p[1])),
            )
            for i, hu in enumerate(hunters):
                if i < len(hunt_pts):
                    add_cmd(ATTACK, [hu["tag"]], point=hunt_pts[i])

        if loop - self.last_combat_loop >= 16 or home_combat_threats:
            self.last_combat_loop = loop

        return cmds
