"""Scripted rule-based Commander operating strictly over the neutral 336-loop Commander interface."""
from math import hypot

from .schema import MAX_ORDERS_PER_ROUND, sha256_text

BASELINE_NAME = 'scripted_terran_v1'


def _dist(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


class ScriptedBaselineCommander:
    """Reference non-LLM Commander using the exact same observation schema, frequency, and 8-order cap."""

    def __init__(self, name=BASELINE_NAME):
        self.name = name
        self._seq = 0
        self._scouted_once = False
        self._scanned_once = False
        self._sweep_idx = 0

    def manifest_info(self):
        return {
            'kind': 'scripted_baseline',
            'model': self.name,
            'prompt_sha256': None,
            'policy_sha256': sha256_text(self.name),
        }

    def _oid(self, round_index, label):
        self._seq += 1
        return f'b-r{round_index}-{self._seq}-{label}'[:64]

    async def decide(self, request):
        obs = request['observation']
        r = int(request['round_index'])
        loop = int(obs['game_loop'])
        econ = obs['economy']
        ready = obs['structures']['ready']
        unfinished = obs['unfinished_structures']
        active = obs['active_orders']
        landmarks = obs['landmarks']
        own_units = obs['own_units']
        upgrades_done = set(obs['upgrades']['completed'])
        upgrades_prog = set(obs['upgrades']['in_progress'])

        def in_prog_count(prefix):
            return sum(1 for u in unfinished if u['type'] == prefix or u['type'].startswith(prefix))

        def active_has(order_type, token=None):
            for a in active:
                if a['type'] != order_type:
                    continue
                if token is None or token in a['summary']:
                    return True
            return False

        def total_planned(item):
            queued = sum(1 for a in active if a['type'] == 'build' and a['summary'].startswith(f'build({item} '))
            building = sum(
                1 for u in unfinished
                if u['type'] == item or (item == 'supply_depot' and u['type'].startswith('supply_depot'))
            )
            return ready.get(item, 0) + building + queued

        orders = []
        reasons = []

        def add(order_dict, reason):
            if len(orders) < MAX_ORDERS_PER_ROUND:
                orders.append(order_dict)
                reasons.append(reason)

        cc_ready = ready.get('command_center', 0)
        ref_ready = ready.get('refinery', 0)
        rax_ready = ready.get('barracks', 0)
        fac_ready = ready.get('factory', 0)
        sp_ready = ready.get('starport', 0)

        # 1. Economy target
        desired_scvs = min(46, 18 * max(1, cc_ready) + 3 * ref_ready)
        desired_gas = min(6, 3 * ref_ready)
        if econ['target_scvs'] != desired_scvs or econ['target_gas_workers'] != desired_gas:
            add({
                'order_id': f'econ-{desired_scvs}-{desired_gas}',
                'type': 'set_economy',
                'target_scvs': desired_scvs,
                'gas_workers': desired_gas,
                'priority': 60,
            }, f'Target {desired_scvs} SCVs and {desired_gas} gas workers for the current bases and refineries')

        # 2. Supply Depot management
        prod_weight = 2 + 2 * rax_ready + 3 * fac_ready + 2 * sp_ready
        pending_depots = in_prog_count('supply_depot') + sum(
            1 for a in active if a['type'] == 'build' and a['summary'].startswith('build(supply_depot ')
        )
        if econ['food_cap'] < 200 and pending_depots == 0:
            if ready.get('supply_depot', 0) == 0 or econ['food_free'] <= prod_weight:
                add({
                    'order_id': self._oid(r, 'depot'),
                    'type': 'build',
                    'item': 'supply_depot',
                    'count': 1,
                    'target': 'main',
                    'priority': 92,
                }, 'Build a Supply Depot before production runs out of supply')

        # 3. Core structures, natural expansion, addons, and upgrades
        threats_home = [
            e for e in obs['visible_enemies']
            if _dist((e['x'], e['y']), landmarks['main']) <= 28.0
            or (landmarks['natural_revealed'] and _dist((e['x'], e['y']), landmarks['natural']) <= 22.0)
        ]

        if total_planned('supply_depot') >= 1 and total_planned('barracks') < 1:
            add({
                'order_id': self._oid(r, 'rax1'),
                'type': 'build',
                'item': 'barracks',
                'count': 1,
                'target': 'main',
                'priority': 88,
            }, 'Start infantry production now that a depot is planned')

        if total_planned('barracks') >= 1 and total_planned('refinery') < 1 and econ['scv_count'] >= 13:
            add({
                'order_id': self._oid(r, 'ref1'),
                'type': 'build',
                'item': 'refinery',
                'count': 1,
                'target': 'main',
                'priority': 84,
            }, 'Open gas after the first Barracks is planned and the worker count reaches 13')

        if rax_ready >= 1 and ready.get('orbital_command', 0) < cc_ready and not active_has('build', 'orbital_command'):
            add({
                'order_id': self._oid(r, 'orbital'),
                'type': 'build',
                'item': 'orbital_command',
                'count': 1,
                'target': 'main',
                'priority': 85,
            }, 'Upgrade to an Orbital Command now that a Barracks is ready')

        if not self._scouted_once and rax_ready >= 1 and econ['scv_count'] >= 14:
            self._scouted_once = True
            add({
                'order_id': 'scout-enemy-main',
                'type': 'scout',
                'unit_type': 'scv',
                'target': 'enemy_main',
                'group': 'scout',
                'priority': 70,
            }, 'Send the first scout now that the economy has 14 SCVs and a Barracks')

        if rax_ready >= 1 and loop >= 1680 and total_planned('command_center') < 2 and not threats_home:
            add({
                'order_id': 'expand-natural',
                'type': 'build',
                'item': 'command_center',
                'count': 1,
                'target': 'natural',
                'priority': 86,
            }, 'Expand at the natural while no enemy is visible near the bases')

        if rax_ready >= 1 and ref_ready >= 1 and total_planned('barracks_tech_lab') < 1:
            add({
                'order_id': self._oid(r, 'rax-tl'),
                'type': 'build',
                'item': 'barracks_tech_lab',
                'count': 1,
                'priority': 78,
            }, 'Add a Barracks Tech Lab now that gas is available')

        if ready.get('barracks_tech_lab', 0) >= 1 and 'stimpack' not in upgrades_done and 'stimpack' not in upgrades_prog and not active_has('research', 'stimpack'):
            add({
                'order_id': 'research-stimpack',
                'type': 'research',
                'item': 'stimpack',
                'priority': 77,
            }, 'Research Stimpack now that a Barracks Tech Lab is ready')

        if rax_ready >= 1 and ref_ready >= 1 and total_planned('factory') < 1 and loop >= 2016:
            add({
                'order_id': self._oid(r, 'factory'),
                'type': 'build',
                'item': 'factory',
                'count': 1,
                'target': 'main',
                'priority': 79,
            }, 'Start the Factory once the Barracks, gas, and timing requirements are met')

        if (cc_ready >= 2 or loop >= 3360) and total_planned('refinery') < 2 and ref_ready >= 1:
            add({
                'order_id': self._oid(r, 'ref2'),
                'type': 'build',
                'item': 'refinery',
                'count': 1,
                'target': 'natural' if cc_ready >= 2 else 'main',
                'priority': 76,
            }, 'Add a second Refinery for the expanding economy')

        if fac_ready >= 1 and total_planned('factory_tech_lab') < 1:
            add({
                'order_id': self._oid(r, 'fac-tl'),
                'type': 'build',
                'item': 'factory_tech_lab',
                'count': 1,
                'priority': 76,
            }, 'Add a Factory Tech Lab to unlock Siege Tanks')

        if rax_ready >= 1 and loop >= 3024 and total_planned('engineering_bay') < 1:
            add({
                'order_id': self._oid(r, 'ebay'),
                'type': 'build',
                'item': 'engineering_bay',
                'count': 1,
                'target': 'main',
                'priority': 73,
            }, 'Add an Engineering Bay for infantry upgrades')

        if ready.get('engineering_bay', 0) >= 1 and 'infantry_weapons_1' not in upgrades_done and 'infantry_weapons_1' not in upgrades_prog and not active_has('research', 'infantry_weapons_1'):
            add({
                'order_id': 'research-weapons-1',
                'type': 'research',
                'item': 'infantry_weapons_1',
                'priority': 72,
            }, 'Start Infantry Weapons 1 now that the Engineering Bay is ready')

        if fac_ready >= 1 and total_planned('starport') < 1 and loop >= 3696:
            add({
                'order_id': self._oid(r, 'starport'),
                'type': 'build',
                'item': 'starport',
                'count': 1,
                'target': 'main',
                'priority': 74,
            }, 'Open air production once the Factory and timing requirements are met')

        desired_rax = 3 if cc_ready >= 2 or econ['minerals'] >= 450 else 2
        if rax_ready >= 1 and (total_planned('command_center') >= 2 or econ['minerals'] >= 350) and total_planned('barracks') < desired_rax:
            add({
                'order_id': self._oid(r, 'rax-extra'),
                'type': 'build',
                'item': 'barracks',
                'count': 1,
                'target': 'main',
                'priority': 71,
            }, 'Add infantry capacity now that a second base is planned or minerals are banked')

        if rax_ready >= 2 and total_planned('barracks_reactor') < 1 and ready.get('barracks_tech_lab', 0) >= 1:
            add({
                'order_id': self._oid(r, 'rax-reac'),
                'type': 'build',
                'item': 'barracks_reactor',
                'count': 1,
                'priority': 70,
            }, 'Increase infantry throughput with a Reactor on an extra Barracks')

        # 4. Orbital energy (Scan once if blind midgame, otherwise MULE)
        orbitals = obs['structures']['orbitals']
        if any(o['energy'] >= 50.0 for o in orbitals):
            if loop >= 4032 and not self._scanned_once and not obs['visible_enemies'] and not obs['remembered_contacts']:
                self._scanned_once = True
                add({
                    'order_id': self._oid(r, 'scan'),
                    'type': 'use_ability',
                    'ability': 'scan',
                    'target': 'enemy_main',
                    'priority': 68,
                }, 'Scan the enemy main because no enemy positions are known')
            else:
                mule_site = 'natural' if cc_ready >= 2 and landmarks['natural_revealed'] else 'main'
                add({
                    'order_id': self._oid(r, 'mule'),
                    'type': 'use_ability',
                    'ability': 'mule',
                    'target': mule_site,
                    'priority': 68,
                }, 'Use surplus Orbital energy on mineral income')

        # 5. Finite unit production batches
        tanks = own_units.get('siege_tank', 0) + own_units.get('siege_tank_sieged', 0)
        medivacs = own_units.get('medivac', 0)
        marauders = own_units.get('marauder', 0)
        marines = own_units.get('marine', 0)

        if ready.get('factory_tech_lab', 0) >= 1 and not active_has('train', 'siege_tank') and tanks < 6:
            add({
                'order_id': self._oid(r, 'tank'),
                'type': 'train',
                'item': 'siege_tank',
                'count': 1,
                'priority': 65,
            }, 'Train a Siege Tank to reach the target of six')

        if sp_ready >= 1 and not active_has('train', 'medivac') and medivacs < 3:
            add({
                'order_id': self._oid(r, 'medivac'),
                'type': 'train',
                'item': 'medivac',
                'count': 1,
                'priority': 64,
            }, 'Train a Medivac to reach the target of three')

        if ready.get('barracks_tech_lab', 0) >= 1 and not active_has('train', 'marauder') and marauders < 6:
            add({
                'order_id': self._oid(r, 'marauder'),
                'type': 'train',
                'item': 'marauder',
                'count': 2,
                'priority': 57,
            }, 'Train Marauders to reach the target of six')

        if rax_ready >= 1 and not active_has('train', 'marine'):
            batch = min(6, max(2, 2 * rax_ready))
            add({
                'order_id': self._oid(r, 'marine'),
                'type': 'train',
                'item': 'marine',
                'count': batch,
                'priority': 55,
            }, 'Queue the next Marine batch while none is active')

        # 6. Army groups, siege mode, stim, defense, and attack push
        army_supply = marines + 2 * marauders + 3 * tanks + 2 * medivacs
        main_group = obs['groups'].get('main_army')
        group_center = tuple(main_group['center']) if main_group else tuple(landmarks['main'])
        sieged_tanks = main_group['sieged_tanks'] if main_group else 0
        unsieged_tanks = main_group['unsieged_tanks'] if main_group else 0

        close_enemies = [
            e for e in obs['visible_enemies']
            if _dist((e['x'], e['y']), group_center) <= 13.5
        ]

        if close_enemies and unsieged_tanks > 0 and len(orders) < MAX_ORDERS_PER_ROUND:
            add({
                'order_id': self._oid(r, 'siege'),
                'type': 'siege',
                'group': 'all_army',
                'mode': 'siege',
                'priority': 82,
            }, 'Siege the tanks because enemies are close to the army')
        elif not close_enemies and sieged_tanks > 0 and len(orders) < MAX_ORDERS_PER_ROUND:
            add({
                'order_id': self._oid(r, 'unsiege'),
                'type': 'siege',
                'group': 'all_army',
                'mode': 'unsiege',
                'priority': 80,
            }, 'Unsiege the tanks because no enemies are close to the army')

        if close_enemies and 'stimpack' in upgrades_done and (marines >= 4 or marauders >= 2) and medivacs >= 1 and len(orders) < MAX_ORDERS_PER_ROUND:
            add({
                'order_id': self._oid(r, 'stim'),
                'type': 'use_ability',
                'ability': 'stim',
                'group': 'main_army',
                'priority': 81,
            }, 'Use Stim against nearby enemies with Medivac support')

        if army_supply >= 1 and len(orders) < MAX_ORDERS_PER_ROUND:
            if threats_home:
                t0 = threats_home[0]
                add({
                    'order_id': self._oid(r, 'defend'),
                    'type': 'attack',
                    'group': 'all_army',
                    'target': [t0['x'], t0['y']],
                    'priority': 89,
                }, 'Defend against a visible threat near the bases')
            elif army_supply >= 16 or (loop >= 6720 and army_supply >= 10):
                if obs['visible_enemies']:
                    e0 = obs['visible_enemies'][0]
                    goal = [e0['x'], e0['y']]
                elif obs['remembered_contacts']:
                    structs = [c for c in obs['remembered_contacts'] if c['is_structure']]
                    pick = structs[0] if structs else obs['remembered_contacts'][0]
                    goal = pick['last_seen_pos']
                else:
                    sweep_targets = ('enemy_natural', 'enemy_main', 'center', 'third')
                    goal = sweep_targets[self._sweep_idx % len(sweep_targets)]
                    self._sweep_idx += 1
                add({
                    'order_id': self._oid(r, 'push'),
                    'type': 'attack',
                    'group': 'all_army',
                    'target': goal,
                    'priority': 75,
                }, f'Push with {army_supply} army supply, enough for the current timing')
            elif army_supply >= 4 and not active_has('move') and not active_has('attack'):
                rally = 'natural' if landmarks['natural_revealed'] else [
                    round(0.82 * landmarks['main'][0] + 0.18 * landmarks['center'][0], 1),
                    round(0.82 * landmarks['main'][1] + 0.18 * landmarks['center'][1], 1),
                ]
                add({
                    'order_id': self._oid(r, 'rally'),
                    'type': 'move',
                    'group': 'main_army',
                    'target': rally,
                    'priority': 45,
                }, 'Rally the army while it is too small to push and has no movement order')

        return {
            'orders': orders,
            'rationale': '; '.join(reasons) + '.' if reasons else 'No rule calls for a new order this round.',
        }
