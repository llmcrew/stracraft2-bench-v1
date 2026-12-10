"""Frozen selection-panel opponent: economic Orbital macro into defensive timing push."""
from math import cos, hypot, pi, sin


def dist(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


class BotAI:
    def __init__(self):
        self.probe = {319: 0, 321: 0}
        self.cooldown = {}
        self.pushing = False

    def on_step(self, observation):
        t = observation['game_loop']
        home = tuple(observation['start'])
        x1, y1, x2, y2 = observation['bounds']
        enemy_starts = [tuple(p) for p in observation['starts'] if dist(p, home) > 5]
        enemy_home = max(enemy_starts, key=lambda p: dist(p, home), default=((x1 + x2) / 2, (y1 + y2) / 2))

        own, enemies, patches = [], [], []
        by_type = {}
        for u in observation['units']:
            if u['alliance'] == 'Self':
                own.append(u)
                by_type.setdefault(u['type'], []).append(u)
            elif u['alliance'] == 'Enemy':
                enemies.append(u)
            elif u['alliance'] == 'Neutral' and u.get('mineral_contents', 0) > 0:
                patches.append(u)

        ccs = by_type.get(18, [])
        orbitals = by_type.get(132, [])
        bases = ccs + orbitals
        scvs = by_type.get(45, [])
        depots = by_type.get(19, []) + by_type.get(47, [])
        barracks = by_type.get(21, [])
        marines = by_type.get(48, [])

        minerals = observation['minerals']
        supply_free = observation['food_cap'] - observation['food_used']
        commands = []
        used = set()

        def clamp(pt):
            return [float(min(max(pt[0], x1 + 0.5), x2 - 0.5)), float(min(max(pt[1], y1 + 0.5), y2 - 0.5))]

        def issue(ability, units, point=None, target=None, cost=0, food=0):
            nonlocal minerals, supply_free
            if len(commands) >= 64 or minerals < cost or (food > 0 and supply_free < food):
                return False
            tags = [u['tag'] for u in units if u['tag'] not in used][:256]
            if not tags:
                return False
            cmd = {'ability': ability, 'units': tags}
            if point is not None:
                cmd['point'] = clamp(point)
            elif target is not None:
                cmd['target'] = target['tag']
            commands.append(cmd)
            used.update(tags)
            minerals -= cost
            supply_free -= food
            return True

        structures = {18, 19, 20, 21, 47, 130, 132}
        obstacles = [((u['x'], u['y']), 2.6 if u['type'] in (18, 130, 132) else 1.7)
                     for u in own + enemies if u['type'] in structures]
        obstacles += [((u['x'], u['y']), 1.4) for u in patches]
        build_orders = {318, 319, 320, 321}

        def place_structure(ability, cost, size):
            if t < self.cooldown.get(ability, 0) or minerals < cost:
                return False
            if any(ability in u['orders'] for u in scvs):
                return False
            free_scvs = [u for u in scvs if u['tag'] not in used and not build_orders.intersection(u['orders'])]
            if not free_scvs:
                return False
            for _ in range(48):
                idx = self.probe[ability]
                self.probe[ability] = idx + 1
                angle = idx * pi * (3 - 5 ** 0.5)
                radius = 5.25 + (idx % 30) * 0.35
                shift = 0.5 if size == 1.5 else 0.0
                px = round(home[0] + radius * cos(angle) - shift) + shift
                py = round(home[1] + radius * sin(angle) - shift) + shift
                if not (x1 + size + 1 <= px < x2 - size - 1 and y1 + size + 1 <= py < y2 - size - 1):
                    continue
                if any(abs(px - ox) < size + r + 0.3 and abs(py - oy) < size + r + 0.3 for (ox, oy), r in obstacles):
                    continue
                builder = min(free_scvs, key=lambda u: (dist((u['x'], u['y']), (px, py)), u['tag']))
                if issue(ability, [builder], point=(px, py), cost=cost):
                    self.cooldown[ability] = t + 32
                    obstacles.append(((px, py), size))
                    return True
            return False

        for depot in by_type.get(19, []):
            if depot['build'] >= 1.0 and not depot['orders']:
                issue(556, [depot])

        if observation['food_cap'] < 200 and sum(d['build'] < 1.0 for d in depots) < (2 if len(barracks) >= 2 else 1):
            if not depots or supply_free <= 4 + len(barracks):
                place_structure(319, 100, 1.0)

        depot_ready = any(d['build'] >= 1.0 for d in depots)
        rax_ready = any(r['build'] >= 1.0 for r in barracks)

        if rax_ready and not orbitals:
            for cc in ccs:
                if cc['build'] >= 1.0 and not cc['orders']:
                    issue(1516, [cc], cost=150)
                    break

        local_patches = [p for p in patches if dist((p['x'], p['y']), home) <= 14] or patches
        if local_patches:
            rich_patch = max(local_patches, key=lambda p: (p.get('mineral_contents', 0), -p['tag']))
            for orb in orbitals:
                if orb['build'] >= 1.0 and orb.get('energy', 0) >= 50:
                    issue(171, [orb], target=rich_patch)

        if depot_ready and len(barracks) < (3 if orbitals else 1):
            place_structure(321, 150, 1.5)

        for rax in barracks:
            if rax['build'] >= 1.0 and not rax['orders']:
                issue(560, [rax], cost=50, food=1)

        orbital_pending = rax_ready and not orbitals and any(cc['build'] >= 1.0 and not cc['orders'] for cc in ccs)
        if len(scvs) < 22 and not (orbital_pending and minerals < 200):
            for base in bases:
                if base['build'] >= 1.0 and not base['orders']:
                    issue(524, [base], cost=50, food=1)

        if local_patches and t % 32 == 0:
            idle_scvs = [u for u in scvs if u['tag'] not in used and not u['orders']]
            for worker in idle_scvs:
                patch = min(local_patches, key=lambda p: (dist((worker['x'], worker['y']), (p['x'], p['y'])), p['tag']))
                issue(295, [worker], target=patch)

        if observation['food_army'] >= 12 or t >= 6720:
            self.pushing = True
        elif observation['food_army'] <= 4:
            self.pushing = False

        ready_marines = [m for m in marines if m['build'] >= 1.0 and m['tag'] not in used]
        if ready_marines:
            near_threats = [e for e in enemies if dist((e['x'], e['y']), home) <= 28]
            if near_threats:
                target = min(near_threats, key=lambda e: (e['health'], dist((e['x'], e['y']), home), e['tag']))
                issue(3674, ready_marines, target=target)
            elif self.pushing:
                if enemies:
                    structures_set = {18, 19, 20, 21, 47, 130, 132}
                    target = min(enemies, key=lambda e: (e['type'] in structures_set, e['health'], e['tag']))
                    issue(3674, ready_marines, target=target)
                elif t % 48 == 0:
                    issue(3674, ready_marines, point=enemy_home)
            elif t % 48 == 0:
                dx, dy = enemy_home[0] - home[0], enemy_home[1] - home[1]
                norm = max(hypot(dx, dy), 1.0)
                guard = (home[0] + 7.5 * dx / norm, home[1] + 7.5 * dy / norm)
                strays = [m for m in ready_marines if dist((m['x'], m['y']), guard) > 3.5]
                if strays:
                    issue(3674, strays, point=guard)

        return commands
