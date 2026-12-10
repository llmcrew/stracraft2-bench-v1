import math
import random

class BotAI:
    def __init__(self):
        self.enemy_buildings = {}  # tag -> (x, y)
        self.explored_points = set()
        self.last_build_command_loop = -100
        self.last_gas_check_loop = -100
        self.last_bunker_load_loop = -100
        self.stim_researched = False
        self.shield_researched = False
        self.concussive_researched = False
        self.last_stim_loop = -1000
        self.addon_tried_rax = set()
        self.addon_tried_fac = set()
        self.attempted_builds = []  # (x, y, loop)

    def on_step(self, obs):
        commands = []
        loop = obs['game_loop']
        minerals = obs['minerals']
        vespene = obs['vespene']
        food_used = obs['food_used']
        food_cap = obs['food_cap']
        food_workers = obs['food_workers']
        food_army = obs['food_army']
        start_x, start_y = obs['start']
        starts = obs['starts']
        bounds = obs['bounds']

        enemy_start = starts[0] if starts else [bounds[2] / 2, bounds[3] / 2]
        max_d = -1
        for s in starts:
            d = math.hypot(s[0] - start_x, s[1] - start_y)
            if d > max_d:
                max_d = d
                enemy_start = s

        units = obs['units']
        my_units = []
        enemy_units = []
        neutral_units = []
        all_tags = set()

        for u in units:
            all_tags.add(u['tag'])
            if u['alliance'] == 'Self':
                my_units.append(u)
            elif u['alliance'] == 'Enemy':
                enemy_units.append(u)
            else:
                neutral_units.append(u)

        # Track enemy buildings
        ENEMY_STRUCTURES = {
            18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 36, 37, 38, 39, 40, 41, 42, 43, 46, 47, 129, 130, 132, 134,
            59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 133, 1909,
            86, 87, 88, 89, 90, 91, 92, 93, 94, 95, 96, 97, 98, 99, 100, 101, 102, 136, 137, 138, 139, 141, 503
        }
        for u in enemy_units:
            if u['type'] in ENEMY_STRUCTURES:
                self.enemy_buildings[u['tag']] = (u['x'], u['y'])

        to_del = []
        for b_tag, (bx, by) in self.enemy_buildings.items():
            if b_tag not in all_tags:
                for mu in my_units:
                    if math.hypot(mu['x'] - bx, mu['y'] - by) < 7.0:
                        to_del.append(b_tag)
                        break
        for b_tag in to_del:
            del self.enemy_buildings[b_tag]

        # Categorize my units
        ccs = []
        scvs = []
        depots = []
        barracks = []
        factories = []
        bunkers = []
        ebays = []
        turrets = []
        marines = []
        reapers = []
        marauders = []
        tanks_unsieged = []
        tanks_sieged = []
        refineries = []
        rax_techlabs = []
        rax_reactors = []
        fac_techlabs = []

        for u in my_units:
            t = u['type']
            if t in (18, 130, 132):
                ccs.append(u)
            elif t == 45:
                scvs.append(u)
            elif t in (19, 47):
                depots.append(u)
            elif t == 21:
                barracks.append(u)
            elif t == 27:
                factories.append(u)
            elif t == 24:
                bunkers.append(u)
            elif t == 22:
                ebays.append(u)
            elif t == 23:
                turrets.append(u)
            elif t == 48:
                marines.append(u)
            elif t == 49:
                reapers.append(u)
            elif t == 51:
                marauders.append(u)
            elif t == 33:
                tanks_unsieged.append(u)
            elif t == 32:
                tanks_sieged.append(u)
            elif t == 20:
                refineries.append(u)
            elif t in (5, 37):
                rax_techlabs.append(u)
            elif t in (6, 38):
                rax_reactors.append(u)
            elif t == 39:
                fac_techlabs.append(u)

        minerals_list = [u for u in neutral_units if u.get('mineral_contents', 0) > 0]
        geysers_list = [u for u in neutral_units if u.get('vespene_contents', 0) > 0]
        home_resources = [u for u in minerals_list + geysers_list if math.hypot(u['x'] - start_x, u['y'] - start_y) < 12.0]

        # Lower completed supply depots
        depots_to_lower = [d['tag'] for d in depots if d['type'] == 19 and d['build'] >= 1.0]
        if depots_to_lower:
            commands.append({"ability": 556, "units": depots_to_lower})

        # Detect enemy proxy structures near our base
        proxy_buildings = [e for e in enemy_units if e['type'] in ENEMY_STRUCTURES and math.hypot(e['x'] - start_x, e['y'] - start_y) < 35.0]

        # Reserve 150 minerals for Orbital Command as soon as 1st Barracks is complete (even if proxy building is spotted)
        need_orbital = (
            any(b['build'] >= 1.0 for b in barracks)
            and any(c['type'] == 18 and c['build'] >= 1.0 and not c.get('orders') for c in ccs)
        )

        # Orbital Command & MULEs & SCV training
        for cc in ccs:
            if cc['build'] < 1.0:
                continue
            orders = cc.get('orders', [])
            if cc['type'] == 132 and cc.get('energy', 0) >= 50:
                if minerals_list:
                    closest_min = min(minerals_list, key=lambda m: math.hypot(m['x'] - cc['x'], m['y'] - cc['y']))
                    commands.append({"ability": 171, "units": [cc['tag']], "target": closest_min['tag']})
            if not orders:
                if cc['type'] == 18 and any(b['build'] >= 1.0 for b in barracks) and minerals >= 150:
                    commands.append({"ability": 1516, "units": [cc['tag']]})
                    minerals -= 150
                    need_orbital = False
                elif not need_orbital and food_workers < min(48, len(ccs) * 20) and food_used < food_cap and minerals >= 50:
                    commands.append({"ability": 524, "units": [cc['tag']]})
                    minerals -= 50
                    food_used += 1

        # Count pending buildings via SCV orders
        pending_depots = sum(1 for d in depots if d['build'] < 1.0)
        pending_rax = sum(1 for b in barracks if b['build'] < 1.0)
        pending_facs = sum(1 for f in factories if f['build'] < 1.0)
        pending_bunkers = sum(1 for b in bunkers if b['build'] < 1.0)
        pending_ccs = sum(1 for c in ccs if c['build'] < 1.0)
        pending_refs = sum(1 for r in refineries if r['build'] < 1.0)
        pending_ebays = sum(1 for e in ebays if e['build'] < 1.0)
        pending_turrets = sum(1 for t in turrets if t['build'] < 1.0)
        for s in scvs:
            for o in s.get('orders', []):
                if o == 319: pending_depots += 1
                elif o == 321: pending_rax += 1
                elif o == 328: pending_facs += 1
                elif o == 324: pending_bunkers += 1
                elif o == 318: pending_ccs += 1
                elif o == 320: pending_refs += 1
                elif o == 322: pending_ebays += 1
                elif o == 323: pending_turrets += 1

        # Helper for valid building placement (Avoid mineral line, recently failed spots, and leave space for addon)
        self.attempted_builds = [(x, y, l) for (x, y, l) in self.attempted_builds if loop - l < 240]

        def get_build_pos(cx, cy, min_r, max_r, need_addon=False):
            for _ in range(120):
                ang = random.uniform(0, 2 * math.pi)
                r = random.uniform(min_r, max_r)
                px = round(cx + r * math.cos(ang)) + 0.5
                py = round(cy + r * math.sin(ang)) + 0.5
                if not (bounds[0] + 6 <= px <= bounds[2] - 8 and bounds[1] + 6 <= py <= bounds[3] - 6):
                    continue
                if any(math.hypot(px - ax, py - ay) < 2.5 for (ax, ay, _) in self.attempted_builds):
                    continue
                # Do not build behind or inside the home mineral line
                if home_resources:
                    mx = sum(m['x'] for m in home_resources) / len(home_resources)
                    my = sum(m['y'] for m in home_resources) / len(home_resources)
                    if (px - start_x) * (mx - start_x) + (py - start_y) * (my - start_y) > 10.0:
                        continue
                ok = True
                for u in my_units + neutral_units + enemy_units:
                    if u['type'] in (45, 48, 49, 51, 33, 267, 84, 73, 74, 104, 105):
                        continue
                    dist = math.hypot(u['x'] - px, u['y'] - py)
                    req = 5.5 if u['type'] in (18, 130, 132, 59, 86) else (4.4 if need_addon else 3.2)
                    if dist < req:
                        ok = False
                        break
                    if need_addon and math.hypot(u['x'] - (px + 2.5), u['y'] - py) < 3.4:
                        ok = False
                        break
                if ok:
                    self.attempted_builds.append((px, py, loop))
                    return [px, py]
            res = [round(cx + random.uniform(-9, 9)) + 0.5, round(cy + random.uniform(-9, 9)) + 0.5]
            self.attempted_builds.append((res[0], res[1], loop))
            return res

        BUILD_ORDERS = {318, 319, 320, 321, 322, 323, 324, 328, 329}
        available_scvs = [s for s in scvs if not any(o in BUILD_ORDERS for o in s.get('orders', [])) and s['health'] > 20]

        dx_e = enemy_start[0] - start_x
        dy_e = enemy_start[1] - start_y
        dist_e = max(1.0, math.hypot(dx_e, dy_e))
        front_x = start_x + (dx_e / dist_e) * 7.5
        front_y = start_y + (dy_e / dist_e) * 7.5

        if available_scvs and loop - self.last_build_command_loop >= 16:
            builder = min(available_scvs, key=lambda s: math.hypot(s['x'] - start_x, s['y'] - start_y))
            # 1. Supply Depot
            if food_cap < 200 and (food_cap - food_used <= 5 + len(barracks) * 2) and pending_depots < 2 and minerals >= 100:
                pos = get_build_pos(start_x, start_y, 5.5, 11.5)
                commands.append({"ability": 319, "units": [builder['tag']], "point": pos})
                minerals -= 100
                self.last_build_command_loop = loop
            # 2. First Barracks
            elif len(depots) >= 1 and len(barracks) + pending_rax < 1 and minerals >= 150:
                pos = get_build_pos(start_x, start_y, 5.5, 11.0, need_addon=True)
                commands.append({"ability": 321, "units": [builder['tag']], "point": pos})
                minerals -= 150
                self.last_build_command_loop = loop
            # 3. First Refinery early for TechLab + Marauders + Siege Tanks
            elif len(barracks) + pending_rax >= 1 and len(refineries) + pending_refs < 1 and minerals >= 75 and geysers_list:
                avail_g = [g for g in geysers_list if not any(math.hypot(r['x'] - g['x'], r['y'] - g['y']) < 2.0 for r in refineries)]
                if avail_g:
                    close_g = min(avail_g, key=lambda g: math.hypot(g['x'] - start_x, g['y'] - start_y))
                    if math.hypot(close_g['x'] - start_x, close_g['y'] - start_y) < 15.0:
                        commands.append({"ability": 320, "units": [builder['tag']], "target": close_g['tag']})
                        minerals -= 75
                        self.last_build_command_loop = loop
            # 4. Second Barracks
            elif len(barracks) + pending_rax < 2 and minerals >= 150 and not need_orbital:
                pos = get_build_pos(start_x, start_y, 5.5, 11.5, need_addon=True)
                commands.append({"ability": 321, "units": [builder['tag']], "point": pos})
                minerals -= 150
                self.last_build_command_loop = loop
            # 5. Defensive Bunker as soon as first Barracks finishes
            elif any(b['build'] >= 1.0 for b in barracks) and len(bunkers) + pending_bunkers < 1 and minerals >= 100 and loop < 4500:
                pos = get_build_pos(front_x, front_y, 1.0, 3.5)
                commands.append({"ability": 324, "units": [builder['tag']], "point": pos})
                minerals -= 100
                self.last_build_command_loop = loop
            # 6. Second Refinery for Siege Tanks & Upgrades
            elif len(barracks) + pending_rax >= 2 and len(refineries) + pending_refs < 2 and minerals >= 75 and geysers_list:
                avail_g = [g for g in geysers_list if not any(math.hypot(r['x'] - g['x'], r['y'] - g['y']) < 2.0 for r in refineries)]
                if avail_g:
                    close_g = min(avail_g, key=lambda g: math.hypot(g['x'] - start_x, g['y'] - start_y))
                    if math.hypot(close_g['x'] - start_x, close_g['y'] - start_y) < 15.0:
                        commands.append({"ability": 320, "units": [builder['tag']], "target": close_g['tag']})
                        minerals -= 75
                        self.last_build_command_loop = loop
            # 7. Second Bunker for rock-solid front defense
            elif len(barracks) >= 2 and len(bunkers) + pending_bunkers < 2 and minerals >= 100 and loop < 4500:
                pos = get_build_pos(front_x, front_y, 1.5, 4.0)
                commands.append({"ability": 324, "units": [builder['tag']], "point": pos})
                minerals -= 100
                self.last_build_command_loop = loop
            # 8. Third Barracks before Factory for uninterrupted bio flood
            elif len(barracks) + pending_rax < 3 and minerals >= 150:
                pos = get_build_pos(start_x, start_y, 5.5, 12.0, need_addon=True)
                commands.append({"ability": 321, "units": [builder['tag']], "point": pos})
                minerals -= 150
                self.last_build_command_loop = loop
            # 9. Factory for Siege Tanks
            elif any(b['build'] >= 1.0 for b in barracks) and len(factories) + pending_facs < 1 and minerals >= 150 and vespene >= 100:
                pos = get_build_pos(start_x, start_y, 5.5, 12.0, need_addon=True)
                commands.append({"ability": 328, "units": [builder['tag']], "point": pos})
                minerals -= 150
                vespene -= 100
                self.last_build_command_loop = loop
            # 10. Fourth Barracks
            elif len(barracks) + pending_rax < 4 and minerals >= 150:
                pos = get_build_pos(start_x, start_y, 5.5, 12.5, need_addon=True)
                commands.append({"ability": 321, "units": [builder['tag']], "point": pos})
                minerals -= 150
                self.last_build_command_loop = loop
            # 11. Engineering Bay for +1/+1 infantry upgrades and Missile Turrets
            elif len(barracks) >= 3 and len(ebays) + pending_ebays < 1 and minerals >= 125:
                pos = get_build_pos(start_x, start_y, 5.5, 11.5)
                commands.append({"ability": 322, "units": [builder['tag']], "point": pos})
                minerals -= 125
                self.last_build_command_loop = loop
            # 12. Missile Turret near front/base for detection against Lurkers/Mutas/Roach-Burrow
            elif any(e['build'] >= 1.0 for e in ebays) and len(turrets) + pending_turrets < 2 and minerals >= 100:
                pos = get_build_pos(front_x, front_y, 1.5, 4.5) if len(turrets) == 0 else get_build_pos(start_x, start_y, 4.0, 8.5)
                commands.append({"ability": 323, "units": [builder['tag']], "point": pos})
                minerals -= 100
                self.last_build_command_loop = loop
            # 13. Command Center
            elif len(ccs) + pending_ccs < 2 and minerals >= 400:
                pos = get_build_pos(start_x, start_y, 6.0, 12.5)
                commands.append({"ability": 318, "units": [builder['tag']], "point": pos})
                minerals -= 400
                self.last_build_command_loop = loop
            # 14. More Barracks up to 7
            elif len(barracks) + pending_rax < 7 and minerals >= 150:
                pos = get_build_pos(start_x, start_y, 6.0, 13.5, need_addon=True)
                commands.append({"ability": 321, "units": [builder['tag']], "point": pos})
                minerals -= 150
                self.last_build_command_loop = loop

        # Research at Barracks TechLab (Concussive Shells, Stimpack, Combat Shield) & Ebay (+1/+1)
        for tl in rax_techlabs:
            if tl['build'] >= 1.0 and not tl.get('orders'):
                if not self.concussive_researched and minerals >= 50 and vespene >= 50:
                    commands.append({"ability": 732, "units": [tl['tag']]})
                    minerals -= 50
                    vespene -= 50
                    self.concussive_researched = True
                elif not self.stim_researched and minerals >= 100 and vespene >= 100:
                    commands.append({"ability": 730, "units": [tl['tag']]})
                    minerals -= 100
                    vespene -= 100
                    self.stim_researched = True
                elif not self.shield_researched and minerals >= 100 and vespene >= 100:
                    commands.append({"ability": 731, "units": [tl['tag']]})
                    minerals -= 100
                    vespene -= 100
                    self.shield_researched = True

        for eb in ebays:
            if eb['build'] >= 1.0 and not eb.get('orders'):
                if minerals >= 100 and vespene >= 100:
                    commands.append({"ability": 652, "units": [eb['tag']]})
                elif minerals >= 100 and vespene >= 100:
                    commands.append({"ability": 656, "units": [eb['tag']]})

        # Factory Addon & Siege Tank / Widow Mine Training
        for fac in factories:
            if fac['build'] < 1.0:
                continue
            orders = fac.get('orders', [])
            addon_tag = fac.get('addon', 0)
            if not orders:
                if addon_tag == 0 and fac['tag'] not in self.addon_tried_fac and minerals >= 50 and vespene >= 25:
                    self.addon_tried_fac.add(fac['tag'])
                    commands.append({"ability": 454, "units": [fac['tag']]})
                    minerals -= 50
                    vespene -= 25
                elif addon_tag != 0 and minerals >= 150 and vespene >= 125 and food_used + 3 <= food_cap:
                    commands.append({"ability": 591, "units": [fac['tag']]})
                    minerals -= 150
                    vespene -= 125
                    food_used += 3
                elif addon_tag == 0 and minerals >= 75 and vespene >= 25 and food_used + 2 <= food_cap:
                    commands.append({"ability": 614, "units": [fac['tag']]})
                    minerals -= 75
                    vespene -= 25
                    food_used += 2

        # Barracks Addons & Unit Training
        tl_tags = {tl['tag'] for tl in rax_techlabs}
        for rax in barracks:
            if rax['build'] < 1.0:
                continue
            orders = rax.get('orders', [])
            addon_tag = rax.get('addon', 0)
            if not orders and addon_tag == 0 and rax['tag'] not in self.addon_tried_rax and minerals >= 50 and vespene >= 25 and len(marines) + len(marauders) >= 2:
                if len(rax_techlabs) < 2:
                    self.addon_tried_rax.add(rax['tag'])
                    commands.append({"ability": 421, "units": [rax['tag']]})
                    minerals -= 50
                    vespene -= 25
                    continue
                elif len(rax_reactors) < 2 and vespene >= 50:
                    self.addon_tried_rax.add(rax['tag'])
                    commands.append({"ability": 422, "units": [rax['tag']]})
                    minerals -= 50
                    vespene -= 50
                    continue
            max_q = 2 if (addon_tag != 0 and addon_tag not in tl_tags) else 1
            if len(orders) < max_q and food_used < food_cap:
                if addon_tag in tl_tags:
                    if minerals >= 100 and vespene >= 25 and food_used + 2 <= food_cap:
                        commands.append({"ability": 563, "units": [rax['tag']]})
                        minerals -= 100
                        vespene -= 25
                        food_used += 2
                    elif vespene < 25 and minerals >= 50:
                        commands.append({"ability": 560, "units": [rax['tag']]})
                        minerals -= 50
                        food_used += 1
                elif minerals >= 50 and (not need_orbital or minerals >= 200):
                    commands.append({"ability": 560, "units": [rax['tag']]})
                    minerals -= 50
                    food_used += 1

        # Check for enemies near base
        enemies_near_base = []
        for e in enemy_units:
            if e['type'] in (150, 102):
                continue
            for cc in ccs:
                if math.hypot(e['x'] - cc['x'], e['y'] - cc['y']) < 30.0:
                    enemies_near_base.append(e)
                    break

        # Repair damaged Bunkers, Siege Tanks, Turrets, CCs, or Wall buildings
        damaged_targets = [
            u for u in bunkers + tanks_sieged + tanks_unsieged + turrets + ccs + depots + barracks
            if u['build'] >= 1.0 and u['health'] < (
                400 if u['type'] == 24 else 175 if u['type'] in (32, 33) else 250 if u['type'] == 23 else 1500 if u['type'] in (18, 130, 132) else 350
            )
        ]
        repairers_assigned = set()
        if damaged_targets and available_scvs and minerals >= 10:
            target_struct = min(damaged_targets, key=lambda u: u['health'] - (2000 if u['type'] in (24, 32, 33) else 0))
            sorted_scvs = sorted(available_scvs, key=lambda s: math.hypot(s['x'] - target_struct['x'], s['y'] - target_struct['y']))
            num_rep = 8 if target_struct['type'] in (23, 24, 32, 33) and enemies_near_base else 3
            rep_tags = [s['tag'] for s in sorted_scvs[:num_rep]]
            if rep_tags:
                commands.append({"ability": 316, "units": rep_tags, "target": target_struct['tag']})
                repairers_assigned.update(rep_tags)

        # Emergency SCV defense only against combat units or actual cannon/bunker/spine rush (do not pull SCVs against proxy Nexus/Hatchery)
        combat_enemies_near = [e for e in enemies_near_base if e['type'] not in ENEMY_STRUCTURES]
        dangerous_proxies = [e for e in proxy_buildings if e['type'] in (24, 60, 66, 98)]
        if combat_enemies_near and food_army < 6:
            closest_e = min(combat_enemies_near, key=lambda e: math.hypot(e['x'] - start_x, e['y'] - start_y))
            if math.hypot(closest_e['x'] - start_x, closest_e['y'] - start_y) < 11.0:
                fighters = [s['tag'] for s in available_scvs if s['tag'] not in repairers_assigned][:5]
                if fighters:
                    commands.append({"ability": 23, "units": fighters, "target": closest_e['tag']})
                    repairers_assigned.update(fighters)
        elif dangerous_proxies and food_army < 6 and len(available_scvs) >= 13:
            closest_p = min(dangerous_proxies, key=lambda e: math.hypot(e['x'] - start_x, e['y'] - start_y))
            if math.hypot(closest_p['x'] - start_x, closest_p['y'] - start_y) < 15.0:
                fighters = [s['tag'] for s in available_scvs if s['tag'] not in repairers_assigned][:4]
                if fighters:
                    commands.append({"ability": 23, "units": fighters, "target": closest_p['tag']})
                    repairers_assigned.update(fighters)

        # Assign SCVs to completed Refineries
        if loop - self.last_gas_check_loop >= 32:
            self.last_gas_check_loop = loop
            for ref in refineries:
                if ref['build'] >= 1.0 and ref.get('assigned', 0) < 3:
                    workers = [
                        s for s in available_scvs
                        if s['tag'] not in repairers_assigned
                        and not any(math.hypot(s['x'] - r['x'], s['y'] - r['y']) < 3.0 for r in refineries)
                    ]
                    if workers:
                        w = min(workers, key=lambda s: math.hypot(s['x'] - ref['x'], s['y'] - ref['y']))
                        commands.append({"ability": 295, "units": [w['tag']], "target": ref['tag']})
                        repairers_assigned.add(w['tag'])

        # Idle SCVs mine minerals
        idle_scvs = [s for s in scvs if not s.get('orders') and s['tag'] not in repairers_assigned]
        if idle_scvs and minerals_list:
            closest_m = min(minerals_list, key=lambda m: math.hypot(m['x'] - start_x, m['y'] - start_y))
            commands.append({"ability": 295, "units": [s['tag'] for s in idle_scvs], "target": closest_m['tag']})

        # Siege Tank & Widow Mine Management
        vis_enemies = [e for e in enemy_units if e['type'] not in (150, 102)]
        widow_mines = [u for u in my_units if u['type'] == 498]
        for wm in widow_mines:
            if any(math.hypot(e['x'] - wm['x'], e['y'] - wm['y']) < 10.0 for e in vis_enemies) or math.hypot(wm['x'] - front_x, wm['y'] - front_y) < 5.0:
                commands.append({"ability": 2095, "units": [wm['tag']]})

        for t in tanks_unsieged:
            if any(math.hypot(e['x'] - t['x'], e['y'] - t['y']) < 12.5 for e in vis_enemies):
                commands.append({"ability": 388, "units": [t['tag']]})
            elif food_army < 34 and math.hypot(t['x'] - front_x, t['y'] - front_y) < 4.5:
                commands.append({"ability": 388, "units": [t['tag']]})

        for t in tanks_sieged:
            if food_army >= 34 and not any(math.hypot(e['x'] - t['x'], e['y'] - t['y']) < 13.5 for e in vis_enemies):
                commands.append({"ability": 390, "units": [t['tag']]})

        # Bio + Tank Army Management
        bio = marines + reapers + marauders
        army = bio + tanks_unsieged + widow_mines
        completed_bunkers = [b for b in bunkers if b['build'] >= 1.0]

        # Load Bunkers safely using SMART on bio units (avoids issuing LOAD_BUNKER or UNLOADALL_BUNKER on empty/full bunkers)
        bunker_Load_tags = set()
        if completed_bunkers and food_army < 28:
            if loop - self.last_bunker_load_loop >= 48:
                self.last_bunker_load_loop = loop
                for bk in completed_bunkers:
                    near_bio = sorted(
                        [u for u in bio if math.hypot(u['x'] - bk['x'], u['y'] - bk['y']) < 10.0],
                        key=lambda u: math.hypot(u['x'] - bk['x'], u['y'] - bk['y'])
                    )[:4]
                    if near_bio:
                        b_tags = [u['tag'] for u in near_bio]
                        commands.append({"ability": 1, "units": b_tags, "target": bk['tag']})
                        bunker_Load_tags.update(b_tags)

        if army:
            # Use Stimpack when fighting enemies
            if self.stim_researched and vis_enemies and loop - self.last_stim_loop >= 180:
                engaged_m = [m['tag'] for m in marines if m['health'] >= 40 and any(math.hypot(e['x'] - m['x'], e['y'] - m['y']) < 8.5 for e in vis_enemies)]
                engaged_mr = [m['tag'] for m in marauders if m['health'] >= 80 and any(math.hypot(e['x'] - m['x'], e['y'] - m['y']) < 8.5 for e in vis_enemies)]
                if len(engaged_m) + len(engaged_mr) >= 4:
                    if engaged_m:
                        commands.append({"ability": 380, "units": engaged_m})
                    if engaged_mr:
                        commands.append({"ability": 253, "units": engaged_mr})
                    self.last_stim_loop = loop

            active_army = [u for u in army if u['tag'] not in bunker_Load_tags]
            if enemies_near_base:
                priority_targets = combat_enemies_near if combat_enemies_near else enemies_near_base
                target_e = min(priority_targets, key=lambda e: math.hypot(e['x'] - start_x, e['y'] - start_y))
                defenders = [u for u in active_army if math.hypot(u['x'] - start_x, u['y'] - start_y) < 35.0 or food_army < 34]
                attackers = [u for u in active_army if u not in defenders]
                if defenders:
                    if completed_bunkers and combat_enemies_near and math.hypot(target_e['x'] - completed_bunkers[0]['x'], target_e['y'] - completed_bunkers[0]['y']) > 9.0:
                        rally_pt = [completed_bunkers[0]['x'], completed_bunkers[0]['y']]
                        commands.append({"ability": 23, "units": [u['tag'] for u in defenders], "point": rally_pt})
                    else:
                        commands.append({"ability": 23, "units": [u['tag'] for u in defenders], "point": [target_e['x'], target_e['y']]})
            else:
                sorted_by_home = sorted(active_army, key=lambda u: math.hypot(u['x'] - start_x, u['y'] - start_y))
                if food_army >= 34:
                    defenders = sorted_by_home[:4] if food_army >= 42 else []
                    attackers = [u for u in active_army if u not in defenders]
                else:
                    defenders = active_army
                    attackers = []
                if defenders:
                    rally_pt = [front_x, front_y]
                    if completed_bunkers:
                        rally_pt = [completed_bunkers[0]['x'], completed_bunkers[0]['y']]
                    idle_def = [u['tag'] for u in defenders if math.hypot(u['x'] - rally_pt[0], u['y'] - rally_pt[1]) > 4.0]
                    if idle_def:
                        commands.append({"ability": 23, "units": idle_def, "point": rally_pt})

            if attackers:
                ax = sum(u['x'] for u in attackers) / len(attackers)
                ay = sum(u['y'] for u in attackers) / len(attackers)
                local_enemies = [e for e in vis_enemies if math.hypot(e['x'] - ax, e['y'] - ay) < 22.0]
                if local_enemies:
                    t_e = min(local_enemies, key=lambda e: math.hypot(e['x'] - ax, e['y'] - ay))
                    commands.append({"ability": 23, "units": [u['tag'] for u in attackers], "point": [t_e['x'], t_e['y']]})
                elif self.enemy_buildings:
                    bx, by = min(self.enemy_buildings.values(), key=lambda b: math.hypot(b[0] - ax, b[1] - ay))
                    commands.append({"ability": 23, "units": [u['tag'] for u in attackers], "point": [bx, by]})
                else:
                    search_pts = [enemy_start] + [[m['x'], m['y']] for m in minerals_list]
                    if any(math.hypot(u['x'] - enemy_start[0], u['y'] - enemy_start[1]) < 8.0 for u in attackers):
                        self.explored_points.add((round(enemy_start[0]), round(enemy_start[1])))
                    target_pt = enemy_start
                    for pt in search_pts:
                        key = (round(pt[0]), round(pt[1]))
                        if key not in self.explored_points:
                            if any(math.hypot(u['x'] - pt[0], u['y'] - pt[1]) < 6.0 for u in attackers):
                                self.explored_points.add(key)
                            else:
                                target_pt = pt
                                break
                    else:
                        self.explored_points.clear()
                    commands.append({"ability": 23, "units": [u['tag'] for u in attackers], "point": target_pt})

        return commands[:64]
