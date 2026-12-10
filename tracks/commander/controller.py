"""Single-Commander Terran controller and 8-loop deterministic executor."""
import asyncio
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from math import atan2 as math_atan2, cos, hypot, pi, sin
import os
from pathlib import Path

from s2clientprotocol import error_pb2

from arena.gateway import ParticipantError
from .schema import (
    ABILITY_CATALOG,
    BUILD_CATALOG,
    CANONICAL_EQUIVALENTS,
    CATALOG_VERSION,
    COMBAT_UNIT_TYPES,
    CONTROLLER_VERSION,
    DATASET_ROW_SCHEMA,
    DECISION_INTERVAL_LOOPS,
    DEFAULT_DECISION_DEADLINE_SECONDS,
    GROUPS,
    HISTORY_LIMIT,
    MAX_CONSECUTIVE_FAILURES,
    MAX_ORDERS_PER_ROUND,
    QUEUE_LIMIT,
    RESEARCH_CATALOG,
    TERRAN_STRUCTURES,
    TOWNHALL_TYPES,
    TRAIN_CATALOG,
    UNIT_TYPE_NAMES,
    UPGRADE_NAMES,
    WORKER_BUILD_ABILITIES,
    canonical_order_payload,
    order_summary,
    parse_decision_payload,
    unit_name,
    validate_dataset_row,
    validate_order,
)


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def _pos(unit):
    return (float(unit['x']), float(unit['y']))


def _dist(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


def _clamp_point(point, bounds, margin=0.05):
    x1, y1, x2, y2 = bounds
    return [
        round(min(max(float(point[0]), x1 + margin), x2 - margin), 2),
        round(min(max(float(point[1]), y1 + margin), y2 - margin), 2),
    ]


def _append_jsonl(path, record):
    if path is None:
        return
    with path.open('a', encoding='utf-8') as out:
        out.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')
        out.flush()
        os.fsync(out.fileno())


def _action_result_name(code):
    try:
        return error_pb2.ActionResult.Name(int(code))
    except ValueError:
        return f'Code{code}'


class CommanderController:
    """Trusted side controller: queries one Commander every 336 loops, executes finite tasks every 8 loops."""

    def __init__(self, policy, *, decision_interval_loops=DECISION_INTERVAL_LOOPS,
                 decision_deadline_seconds=DEFAULT_DECISION_DEADLINE_SECONDS):
        self.policy = policy
        self.decision_interval_loops = decision_interval_loops
        self.decision_deadline_seconds = decision_deadline_seconds

        self.match_id = 'unbound'
        self.directory = None
        self.journal_path = None
        self.dataset_path = None
        self.side = 'a'
        self.player_id = 1
        self.home = (0.0, 0.0)
        self.starts = []
        self.bounds = [0.0, 0.0, 200.0, 200.0]

        self.round_index = 0
        self.next_decision_loop = 0
        self.active_round_id = None
        self.last_game_loop = 0
        self.consecutive_failures = 0

        self.orders_by_id = {}
        self.order_seq = 0
        self.recent_outcomes = []
        self.round_records = []
        self.history = []

        self.target_scvs = None
        self.target_gas_workers = 0
        self.active_economy_order_id = None

        self.unit_groups = {}
        self.known_own_tags_by_type = defaultdict(set)
        self.initialized_initial_units = False
        self.completed_upgrades = set()
        self.contact_book = {}
        self.known_minerals = {}
        self.known_geysers = {}
        self.invalid_build_points = defaultdict(set)
        self.spiral_cursor = defaultdict(int)
        self.last_gas_balance_loop = -100

        self._pending_action_meta = []
        self._last_shown = None
        self._finalized = False

    def manifest_info(self):
        return {
            'controller_version': CONTROLLER_VERSION,
            'catalog_version': CATALOG_VERSION,
            'dataset_row_schema': DATASET_ROW_SCHEMA,
            'decision_interval_loops': self.decision_interval_loops,
            'decision_deadline_seconds': self.decision_deadline_seconds,
            'max_orders_per_round': MAX_ORDERS_PER_ROUND,
            'policy': self.policy.manifest_info(),
        }

    def bind(self, *, match_id, directory, side, player_id, start, starts, bounds):
        self.match_id = match_id
        self.directory = Path(directory) if directory is not None else None
        self.side = side
        self.player_id = int(player_id)
        self.home = (float(start[0]), float(start[1]))
        self.starts = [(float(p[0]), float(p[1])) for p in starts]
        self.bounds = [float(v) for v in bounds]
        if self.directory is not None:
            self.journal_path = self.directory / f'commander-player-{self.player_id}.jsonl'
            self.dataset_path = self.directory / f'commander-dataset-player-{self.player_id}.jsonl'

    def _log(self, event, game_loop, **fields):
        record = {
            'at': _utc(),
            'event': event,
            'match_id': self.match_id,
            'side': self.side,
            'player_id': self.player_id,
            'game_loop': int(game_loop),
            'controller_version': CONTROLLER_VERSION,
            **fields,
        }
        _append_jsonl(self.journal_path, record)

    def _transition(self, task, new_status, game_loop, reason=None):
        old_status = task['status']
        old_reason = task.get('reason')
        if old_status == new_status and old_reason == reason:
            return
        task['status'] = new_status
        task['reason'] = reason
        if new_status == 'dispatched' and task['dispatched_loop'] is None:
            task['dispatched_loop'] = int(game_loop)
        if new_status in ('completed', 'failed', 'rejected', 'deduplicated'):
            task['resolved_loop'] = int(game_loop)
            self.recent_outcomes.append({
                'order_id': task['order_id'],
                'type': task['order']['type'],
                'summary': task['summary'],
                'status': new_status,
                'reason': reason,
                'resolved_loop': int(game_loop),
            })
            self.recent_outcomes = self.recent_outcomes[-32:]
        self._log(
            'order_status',
            game_loop,
            order_id=task['order_id'],
            order_type=task['order']['type'],
            summary=task['summary'],
            from_status=old_status,
            status=new_status,
            reason=reason,
            progress=self._task_progress_str(task),
        )

    def _task_progress_str(self, task):
        kind = task['order']['type']
        if kind in ('build', 'train'):
            return f"{task['completed_count']}/{task['order']['count']}"
        return '1/1' if task['status'] == 'completed' else '0/1'

    def _landmarks(self, bases):
        x1, y1, x2, y2 = self.bounds
        center = (round((x1 + x2) / 2.0, 1), round((y1 + y2) / 2.0, 1))
        other_starts = [p for p in self.starts if _dist(p, self.home) > 5.0]
        enemy_main = max(other_starts, key=lambda p: _dist(p, self.home), default=center)

        clusters = self._mineral_clusters()
        non_main = [c for c in clusters if _dist(c['center'], self.home) > 13.0 and _dist(c['center'], enemy_main) > 18.0]
        non_main.sort(key=lambda c: _dist(c['center'], self.home))

        if non_main:
            natural_pt = non_main[0]['townhall']
            natural_revealed = True
        else:
            vx, vy = center[0] - self.home[0], center[1] - self.home[1]
            norm = hypot(vx, vy) or 1.0
            natural_pt = _clamp_point(
                [self.home[0] + 24.0 * vx / norm, self.home[1] + 24.0 * vy / norm],
                self.bounds, margin=4.0,
            )
            natural_revealed = False

        if len(non_main) >= 2:
            third_pt = non_main[1]['townhall']
        else:
            vx, vy = center[0] - self.home[0], center[1] - self.home[1]
            norm = hypot(vx, vy) or 1.0
            px, py = -vy / norm, vx / norm
            third_pt = _clamp_point(
                [self.home[0] + 30.0 * vx / norm + 16.0 * px, self.home[1] + 30.0 * vy / norm + 16.0 * py],
                self.bounds, margin=4.0,
            )

        evx, evy = center[0] - enemy_main[0], center[1] - enemy_main[1]
        enorm = hypot(evx, evy) or 1.0
        enemy_natural = _clamp_point(
            [enemy_main[0] + 24.0 * evx / enorm, enemy_main[1] + 24.0 * evy / enorm],
            self.bounds, margin=4.0,
        )

        return {
            'main': [round(self.home[0], 1), round(self.home[1], 1)],
            'natural': [round(natural_pt[0], 1), round(natural_pt[1], 1)],
            'natural_revealed': natural_revealed,
            'third': [round(third_pt[0], 1), round(third_pt[1], 1)],
            'center': [center[0], center[1]],
            'enemy_main': [round(enemy_main[0], 1), round(enemy_main[1], 1)],
            'enemy_natural': [round(enemy_natural[0], 1), round(enemy_natural[1], 1)],
            'bounds': [round(v, 1) for v in self.bounds],
        }

    def _mineral_clusters(self):
        points = list(self.known_minerals.values())
        visited = set()
        clusters = []
        for idx, p in enumerate(points):
            if idx in visited:
                continue
            member_idx = [j for j, q in enumerate(points) if _dist(p, q) <= 9.5]
            if len(member_idx) < 4:
                continue
            visited.update(member_idx)
            minerals = [points[j] for j in member_idx]
            cx = sum(q[0] for q in minerals) / len(minerals)
            cy = sum(q[1] for q in minerals) / len(minerals)
            geysers = [g for g in self.known_geysers.values() if _dist(g, (cx, cy)) <= 13.0]
            candidates = self._expansion_candidates(minerals, geysers)
            townhall = candidates[0] if candidates else (round(cx - 0.5) + 0.5, round(cy - 0.5) + 0.5)
            clusters.append({
                'center': (cx, cy),
                'minerals': minerals,
                'geysers': geysers,
                'candidates': candidates,
                'townhall': townhall,
            })
        return clusters

    def _expansion_candidates(self, minerals, geysers):
        all_res = minerals + geysers
        cx = sum(q[0] for q in all_res) / len(all_res)
        cy = sum(q[1] for q in all_res) / len(all_res)
        x1, y1, x2, y2 = self.bounds
        scored = []
        base_ix, base_iy = int(round(cx)), int(round(cy))
        for dx in range(-9, 10):
            for dy in range(-9, 10):
                px, py = base_ix + dx + 0.5, base_iy + dy + 0.5
                if not (x1 + 3.0 <= px <= x2 - 3.0 and y1 + 3.0 <= py <= y2 - 3.0):
                    continue
                if (round(px, 2), round(py, 2)) in self.invalid_build_points[318]:
                    continue
                min_m = min(_dist((px, py), m) for m in minerals)
                if min_m < 5.3 or min_m > 8.6:
                    continue
                if any(_dist((px, py), g) < 6.2 for g in geysers):
                    continue
                score = sum(abs(_dist((px, py), r) - 6.8) for r in all_res) + 0.08 * _dist((px, py), self.home)
                scored.append((score, (px, py)))
        scored.sort(key=lambda item: item[0])
        return [pt for _, pt in scored]

    def _resolve_target_point(self, target, landmarks):
        if isinstance(target, str):
            return tuple(landmarks[target])
        return tuple(_clamp_point(target, self.bounds, margin=0.5))

    def _sync_world(self, shown, upgrades):
        game_loop = int(shown['game_loop'])
        self.last_game_loop = game_loop
        self._last_shown = shown

        if upgrades is not None:
            self.completed_upgrades.update(int(u) for u in upgrades)

        own_units, enemy_units, neutral_units = [], [], []
        own_by_tag = {}
        own_by_type = defaultdict(list)
        for u in shown['units']:
            if u['alliance'] == 'Self':
                own_units.append(u)
                own_by_tag[u['tag']] = u
                own_by_type[u['type']].append(u)
            elif u['alliance'] == 'Enemy':
                enemy_units.append(u)
            elif u['alliance'] == 'Neutral':
                neutral_units.append(u)

        for u in neutral_units:
            if u.get('mineral_contents', 0) > 0:
                self.known_minerals[u['tag']] = _pos(u)
            elif u.get('vespene_contents', 0) > 0:
                self.known_geysers[u['tag']] = _pos(u)

        live_own_tags = set(own_by_tag)
        for tag in list(self.unit_groups):
            if tag not in live_own_tags:
                self.unit_groups.pop(tag, None)

        if not self.initialized_initial_units:
            for u in own_units:
                self.known_own_tags_by_type[u['type']].add(u['tag'])
                if u['type'] in COMBAT_UNIT_TYPES:
                    self.unit_groups.setdefault(u['tag'], 'main_army')
            self.initialized_initial_units = True

        self._update_contacts(own_units, enemy_units, game_loop)
        self._reconcile_tasks(own_units, own_by_tag, own_by_type, enemy_units, game_loop, upgrades_supplied=upgrades is not None)

        for u in own_units:
            if u['type'] in COMBAT_UNIT_TYPES and u['tag'] not in self.unit_groups:
                self.unit_groups[u['tag']] = 'main_army'
            self.known_own_tags_by_type[u['type']].add(u['tag'])

        return own_units, own_by_tag, own_by_type, enemy_units, neutral_units

    def _update_contacts(self, own_units, enemy_units, game_loop):
        visible_tags = set()
        for e in enemy_units:
            visible_tags.add(e['tag'])
            self.contact_book[e['tag']] = {
                'tag': e['tag'],
                'unit_type': unit_name(e['type']),
                'type_id': e['type'],
                'is_structure': e['type'] in TERRAN_STRUCTURES or e['build'] < 1.0,
                'last_seen_pos': [round(float(e['x']), 1), round(float(e['y']), 1)],
                'last_seen_loop': game_loop,
            }
        for tag in list(self.contact_book):
            if tag in visible_tags:
                continue
            pos = tuple(self.contact_book[tag]['last_seen_pos'])
            if any(_dist(_pos(u), pos) <= 7.0 for u in own_units if u['build'] >= 1.0):
                self.contact_book.pop(tag, None)

    def _reconcile_tasks(self, own_units, own_by_tag, own_by_type, enemy_units, game_loop, *, upgrades_supplied):
        visible_enemy_by_tag = {e['tag']: e for e in enemy_units}

        # Attribute newly spawned own units to active train tasks in priority/FIFO order.
        active_trains = [
            t for t in self._sorted_active_tasks()
            if t['order']['type'] == 'train' and t['dispatched_count'] > t['completed_count']
        ]
        for t in active_trains:
            spec = TRAIN_CATALOG[t['order']['item']]
            candidate_tags = set()
            for ut in spec['unit_types']:
                current = {u['tag'] for u in own_by_type[ut] if u['build'] >= 1.0}
                new_tags = sorted(current - self.known_own_tags_by_type[ut])
                candidate_tags.update(new_tags)
            for tag in sorted(candidate_tags):
                if t['completed_count'] >= t['dispatched_count']:
                    break
                for ut in spec['unit_types']:
                    self.known_own_tags_by_type[ut].add(tag)
                if own_by_tag[tag]['type'] in COMBAT_UNIT_TYPES:
                    self.unit_groups[tag] = t['order']['group']
                t['completed_count'] += 1

        claimed_foundations = {
            st['foundation_tag']
            for t in self.orders_by_id.values()
            if t['order']['type'] == 'build'
            for st in t.get('subtasks', [])
            if st.get('foundation_tag') is not None
        }

        for task in list(self._sorted_active_tasks()):
            kind = task['order']['type']
            order = task['order']

            if task.get('expires_loop') is not None and game_loop > task['expires_loop'] and task['status'] in ('accepted', 'waiting'):
                self._transition(task, 'failed', game_loop, 'expired')
                continue

            if kind == 'set_economy':
                scv_count = len(own_by_type[45])
                ready_refs = [r for r in own_by_type[20] + own_by_type[1943] if r['build'] >= 1.0]
                desired_gas = min(order['gas_workers'], 3 * len(ready_refs))
                actual_gas = sum(r.get('assigned', 0) for r in ready_refs)
                if scv_count >= order['target_scvs'] and actual_gas == desired_gas and task['status'] == 'dispatched':
                    self._transition(task, 'completed', game_loop, None)
                continue

            if kind == 'build':
                spec = BUILD_CATALOG[order['item']]
                failed_reason = None
                for st in task['subtasks']:
                    if st['state'] in ('pending', 'completed', 'exploring'):
                        if st['state'] == 'exploring' and st['builder_tag'] not in own_by_tag:
                            failed_reason = 'builder_killed'
                            break
                        continue

                    if spec['kind'] in ('structure', 'geyser'):
                        if st['foundation_tag'] is None:
                            # Match newly appeared foundation near target_point.
                            candidates = [
                                u for u in own_units
                                if u['type'] in spec['unit_types']
                                and u['tag'] not in task['preexisting_tags']
                                and u['tag'] not in claimed_foundations
                                and _dist(_pos(u), st['target_point']) <= 3.5
                            ]
                            if candidates:
                                found = min(candidates, key=lambda u: _dist(_pos(u), st['target_point']))
                                st['foundation_tag'] = found['tag']
                                claimed_foundations.add(found['tag'])
                        if st['foundation_tag'] is not None:
                            found = own_by_tag.get(st['foundation_tag'])
                            if found is None:
                                failed_reason = 'structure_destroyed'
                                break
                            if found['build'] >= 1.0:
                                st['state'] = 'completed'
                                continue
                            if st['builder_tag'] is not None and st['builder_tag'] not in own_by_tag:
                                failed_reason = 'builder_killed'
                                break
                        else:
                            builder = own_by_tag.get(st['builder_tag'])
                            if builder is None:
                                failed_reason = 'builder_killed'
                                break
                            if game_loop >= st['dispatched_loop'] + 24 and spec['ability'] not in builder.get('orders', []):
                                self.invalid_build_points[spec['ability']].add(
                                    (round(st['target_point'][0], 2), round(st['target_point'][1], 2))
                                )
                                st['retries'] += 1
                                if st['retries'] >= 16:
                                    failed_reason = 'placement_blocked'
                                    break
                                st['state'] = 'pending'
                                st['builder_tag'] = None

                    elif spec['kind'] == 'morph':
                        prod = own_by_tag.get(st['producer_tag'])
                        if prod is None:
                            failed_reason = 'structure_destroyed'
                            break
                        if prod['type'] in spec['unit_types'] and prod['build'] >= 1.0 and spec['ability'] not in prod.get('orders', []):
                            st['state'] = 'completed'

                    elif spec['kind'] == 'addon':
                        parent = own_by_tag.get(st['producer_tag'])
                        if parent is None:
                            failed_reason = 'structure_destroyed'
                            break
                        addon_tag = parent.get('addon', 0)
                        addon = own_by_tag.get(addon_tag) if addon_tag else None
                        if addon is not None and addon['type'] in spec['unit_types'] and addon['build'] >= 1.0:
                            st['state'] = 'completed'
                        elif game_loop >= st['dispatched_loop'] + 24 and addon is None and spec['ability'] not in parent.get('orders', []):
                            st['retries'] += 1
                            if st['retries'] >= 4:
                                failed_reason = 'addon_blocked'
                                break
                            st['state'] = 'pending'
                            st['producer_tag'] = None

                task['completed_count'] = sum(st['state'] == 'completed' for st in task['subtasks'])
                if failed_reason:
                    self._transition(task, 'failed', game_loop, failed_reason)
                elif task['completed_count'] >= order['count']:
                    self._transition(task, 'completed', game_loop, None)
                continue

            if kind == 'train':
                spec = TRAIN_CATALOG[order['item']]
                if task['completed_count'] >= order['count']:
                    self._transition(task, 'completed', game_loop, None)
                    continue
                if task['dispatched_count'] > task['completed_count']:
                    producers = [u for u in own_units if u['type'] in spec['producer_types'] and u['build'] >= 1.0]
                    if not producers:
                        self._transition(task, 'failed', game_loop, 'producer_destroyed')
                continue

            if kind == 'research':
                spec = RESEARCH_CATALOG[order['item']]
                if spec['upgrade_id'] in self.completed_upgrades:
                    self._transition(task, 'completed', game_loop, None)
                    continue
                if task['status'] == 'dispatched':
                    researcher = own_by_tag.get(task.get('producer_tag'))
                    if researcher is None:
                        self._transition(task, 'failed', game_loop, 'researcher_destroyed')
                    elif not upgrades_supplied and game_loop >= task['dispatched_loop'] + 16 and spec['ability'] not in researcher.get('orders', []):
                        self.completed_upgrades.add(spec['upgrade_id'])
                        self._transition(task, 'completed', game_loop, None)
                continue

            if kind == 'scout':
                if task['status'] == 'dispatched':
                    scout = own_by_tag.get(task.get('scout_tag'))
                    if scout is None:
                        self._transition(task, 'failed', game_loop, 'scout_killed')
                    elif _dist(_pos(scout), task['target_point']) <= 8.0:
                        self._transition(task, 'completed', game_loop, None)
                continue

            if kind in ('move', 'retreat'):
                if task['status'] == 'dispatched':
                    members = self._select_group_units(order['group'], own_units)
                    movable = [u for u in members if u['type'] != 32]
                    if not members:
                        self._transition(task, 'failed', game_loop, 'units_lost')
                    elif movable:
                        cx = sum(u['x'] for u in movable) / len(movable)
                        cy = sum(u['y'] for u in movable) / len(movable)
                        if _dist((cx, cy), task['target_point']) <= 6.0:
                            self._transition(task, 'completed', game_loop, None)
                continue

            if kind == 'attack':
                if task['status'] == 'dispatched':
                    members = self._select_group_units(order['group'], own_units, combat_default=True)
                    if not members:
                        self._transition(task, 'failed', game_loop, 'units_lost')
                        continue
                    if order['target_tag'] is not None:
                        enemy = visible_enemy_by_tag.get(order['target_tag'])
                        if enemy is not None:
                            task['last_target_pos'] = _pos(enemy)
                        else:
                            tpos = task.get('last_target_pos')
                            if tpos and any(_dist(_pos(u), tpos) <= 7.0 for u in own_units if u['build'] >= 1.0):
                                self._transition(task, 'completed', game_loop, 'target_eliminated')
                            else:
                                self._transition(task, 'failed', game_loop, 'target_in_fog')
                    else:
                        cx = sum(u['x'] for u in members) / len(members)
                        cy = sum(u['y'] for u in members) / len(members)
                        near_enemies = [e for e in enemy_units if _dist(_pos(e), task['target_point']) <= 10.0]
                        if _dist((cx, cy), task['target_point']) <= 6.0 and not near_enemies:
                            self._transition(task, 'completed', game_loop, None)
                continue

            if kind == 'siege':
                if task['status'] == 'dispatched':
                    wanted_type = 32 if order['mode'] == 'siege' else 33
                    tracked = [own_by_tag[tag] for tag in task.get('tank_tags', []) if tag in own_by_tag]
                    if not tracked:
                        self._transition(task, 'failed', game_loop, 'units_lost')
                    elif all(u['type'] == wanted_type for u in tracked):
                        self._transition(task, 'completed', game_loop, None)
                continue

            if kind == 'use_ability':
                if task['status'] == 'dispatched' and game_loop > task['dispatched_loop']:
                    self._transition(task, 'completed', game_loop, None)
                continue

    def _select_group_units(self, selector, own_units, *, combat_default=False):
        if selector == 'all_army':
            return [u for u in own_units if u['type'] in COMBAT_UNIT_TYPES and u['build'] >= 1.0]
        selected = [u for u in own_units if self.unit_groups.get(u['tag']) == selector and u['build'] >= 1.0]
        if combat_default and selector != 'scout':
            selected = [u for u in selected if u['type'] in COMBAT_UNIT_TYPES]
        return selected

    def _sorted_active_tasks(self):
        active = [
            t for t in self.orders_by_id.values()
            if t['status'] in ('accepted', 'waiting', 'dispatched')
        ]
        active.sort(key=lambda t: (-t['order']['priority'], t['seq']))
        return active

    def _reserved_in_flight_resources(self, own_by_tag):
        res_m, res_g = 0, 0
        for task in self._sorted_active_tasks():
            if task['order']['type'] != 'build':
                continue
            spec = BUILD_CATALOG[task['order']['item']]
            if spec['kind'] not in ('structure', 'geyser'):
                continue
            for st in task['subtasks']:
                if st['state'] in ('walking', 'exploring') and st['foundation_tag'] is None:
                    if st.get('builder_tag') in own_by_tag:
                        res_m += spec['minerals']
                        res_g += spec['vespene']
        return res_m, res_g

    def build_observation(self, shown, own_units, own_by_tag, own_by_type, enemy_units):
        game_loop = int(shown['game_loop'])
        bases = [u for u in own_units if u['type'] in TOWNHALL_TYPES]
        landmarks = self._landmarks(bases)
        res_m, res_g = self._reserved_in_flight_resources(own_by_tag)

        workers = own_by_type[45]
        ready_refs = [r for r in own_by_type[20] + own_by_type[1943] if r['build'] >= 1.0]
        gas_mining = sum(r.get('assigned', 0) for r in ready_refs)
        scv_idle = sum(not w.get('orders') for w in workers)
        scv_special = sum(
            bool(WORKER_BUILD_ABILITIES.intersection(w.get('orders', []))) or self.unit_groups.get(w['tag']) == 'scout'
            for w in workers
        )
        scv_minerals = max(0, len(workers) - scv_idle - gas_mining - scv_special)

        ready_structures = {}
        for name, type_ids in CANONICAL_EQUIVALENTS.items():
            if name in ('scv', 'marine', 'marauder', 'siege_tank', 'medivac'):
                continue
            count = sum(u['build'] >= 1.0 and u['type'] in type_ids for u in own_units)
            if count:
                ready_structures[name] = count

        builder_targets = set()
        for w in workers:
            if WORKER_BUILD_ABILITIES.intersection(w.get('orders', [])) or 1 in w.get('orders', []):
                builder_targets.add(_pos(w))
        in_progress_structures = []
        for u in own_units:
            if u['type'] in TERRAN_STRUCTURES and u['build'] < 1.0:
                has_builder = any(_dist(_pos(u), bp) <= 3.5 for bp in builder_targets)
                in_progress_structures.append({
                    'type': unit_name(u['type']),
                    'tag': u['tag'],
                    'x': round(float(u['x']), 1),
                    'y': round(float(u['y']), 1),
                    'build_progress': round(float(u['build']), 2),
                    'has_builder': has_builder,
                })

        orbitals = [
            {'tag': u['tag'], 'x': round(float(u['x']), 1), 'y': round(float(u['y']), 1), 'energy': round(float(u.get('energy', 0.0)), 1)}
            for u in own_by_type[132] if u['build'] >= 1.0
        ]
        refineries = [
            {
                'tag': r['tag'], 'x': round(float(r['x']), 1), 'y': round(float(r['y']), 1),
                'assigned': int(r.get('assigned', 0)), 'ideal': int(r.get('ideal', 3) or 3), 'ready': r['build'] >= 1.0,
            }
            for r in own_by_type[20] + own_by_type[1943]
        ]

        production = []
        for u in own_units:
            if u['build'] < 1.0 or u['type'] not in (18, 132, 130, 21, 27, 28, 22, 37, 39, 41):
                continue
            addon_unit = own_by_tag.get(u.get('addon', 0)) if u.get('addon') else None
            addon_name = unit_name(addon_unit['type']) if addon_unit and addon_unit['build'] >= 1.0 else None
            reactor = addon_unit is not None and addon_unit['build'] >= 1.0 and addon_unit['type'] in (38, 40, 42)
            production.append({
                'tag': u['tag'],
                'type': unit_name(u['type']),
                'addon': addon_name,
                'busy_slots': len(u.get('orders', [])),
                'max_slots': 2 if reactor else 1,
                'orders': list(u.get('orders', [])),
            })

        research_in_progress = []
        for name, spec in RESEARCH_CATALOG.items():
            if any(spec['ability'] in u.get('orders', []) for u in own_units):
                research_in_progress.append(name)

        own_counts = Counter(unit_name(u['type']) for u in own_units if u['type'] not in TERRAN_STRUCTURES and u['build'] >= 1.0)

        groups_summary = {}
        for g in GROUPS:
            members = self._select_group_units(g, own_units)
            if not members:
                continue
            cx = round(sum(u['x'] for u in members) / len(members), 1)
            cy = round(sum(u['y'] for u in members) / len(members), 1)
            groups_summary[g] = {
                'total': len(members),
                'counts': dict(sorted(Counter(unit_name(u['type']) for u in members).items())),
                'center': [cx, cy],
                'sieged_tanks': sum(u['type'] == 32 for u in members),
                'unsieged_tanks': sum(u['type'] == 33 for u in members),
            }

        sorted_enemies = sorted(
            enemy_units,
            key=lambda e: (e['type'] not in TERRAN_STRUCTURES, _dist(_pos(e), self.home), e['tag']),
        )
        visible_enemies = [
            {
                'tag': e['tag'],
                'unit_type': unit_name(e['type']),
                'type_id': e['type'],
                'is_structure': e['type'] in TERRAN_STRUCTURES,
                'x': round(float(e['x']), 1),
                'y': round(float(e['y']), 1),
                'health': round(float(e['health']), 1),
                'build_progress': round(float(e['build']), 2),
            }
            for e in sorted_enemies[:48]
        ]
        visible_tags = {e['tag'] for e in enemy_units}
        remembered_contacts = [
            {
                'tag': c['tag'],
                'unit_type': c['unit_type'],
                'type_id': c['type_id'],
                'is_structure': c['is_structure'],
                'last_seen_pos': list(c['last_seen_pos']),
                'last_seen_loop': c['last_seen_loop'],
                'age_loops': game_loop - c['last_seen_loop'],
            }
            for tag, c in sorted(self.contact_book.items(), key=lambda kv: (-kv[1]['last_seen_loop'], kv[0]))
            if tag not in visible_tags
        ][:48]

        active_orders = [
            {
                'order_id': t['order_id'],
                'type': t['order']['type'],
                'summary': t['summary'],
                'status': t['status'],
                'wait_reason': t.get('reason'),
                'progress': self._task_progress_str(t),
                'priority': t['order']['priority'],
                'accepted_loop': t['accepted_loop'],
                'expires_loop': t.get('expires_loop'),
            }
            for t in self._sorted_active_tasks()
        ]

        return {
            'game_loop': game_loop,
            'game_time_seconds': round(game_loop / 22.4, 1),
            'round_index': self.round_index,
            'economy': {
                'minerals': int(shown['minerals']),
                'vespene': int(shown['vespene']),
                'reserved_minerals': res_m,
                'reserved_vespene': res_g,
                'food_used': int(shown['food_used']),
                'food_cap': int(shown['food_cap']),
                'food_free': int(shown['food_cap'] - shown['food_used']),
                'food_workers': int(shown['food_workers']),
                'food_army': int(shown['food_army']),
                'scv_count': len(workers),
                'scv_idle': scv_idle,
                'scv_mining_minerals': scv_minerals,
                'scv_mining_gas': gas_mining,
                'scv_building_or_scouting': scv_special,
                'mule_count': len(own_by_type[268]),
                'target_scvs': self.target_scvs,
                'target_gas_workers': self.target_gas_workers,
            },
            'landmarks': landmarks,
            'structures': {
                'ready': ready_structures,
                'in_progress': in_progress_structures,
                'orbitals': orbitals,
                'refineries': refineries,
            },
            'unfinished_structures': in_progress_structures,
            'production': production,
            'upgrades': {
                'completed': sorted(UPGRADE_NAMES[u] for u in self.completed_upgrades if u in UPGRADE_NAMES),
                'in_progress': sorted(research_in_progress),
            },
            'own_units': dict(sorted(own_counts.items())),
            'groups': groups_summary,
            'total_visible_enemies': len(enemy_units),
            'visible_enemy_summary': dict(sorted(Counter(unit_name(e['type']) for e in enemy_units).items())),
            'visible_enemies': visible_enemies,
            'remembered_contacts': remembered_contacts,
            'active_orders': active_orders,
            'recent_outcomes': list(self.recent_outcomes[-16:]),
        }

    def _prerequisite_status(self, req_names, own_units, batch_building_items):
        """Return (all_ready, missing_unplanned_name, waiting_planned_name)."""
        active_build_items = {
            t['order']['item']
            for t in self._sorted_active_tasks()
            if t['order']['type'] == 'build'
        } | batch_building_items
        for req in req_names:
            type_ids = CANONICAL_EQUIVALENTS[req]
            if any(u['type'] in type_ids and u['build'] >= 1.0 for u in own_units):
                continue
            if any(u['type'] in type_ids and u['build'] < 1.0 for u in own_units) or req in active_build_items:
                return False, None, req
            return False, req, None
        return True, None, None

    def receive_external_decision(self, round_id, decision_game_loop, payload):
        """Explicit stale-order gate: reject any late response whose round_id or game_loop is no longer active."""
        if round_id != self.active_round_id or int(decision_game_loop) != self.last_game_loop:
            self._log(
                'stale_decision_ignored',
                self.last_game_loop,
                stale_round_id=round_id,
                stale_game_loop=decision_game_loop,
                active_round_id=self.active_round_id,
            )
            return False
        return True

    def _settle_previous_round_boundary(self, game_loop):
        if not self.round_records:
            return
        prev = self.round_records[-1]
        if prev['boundary_settled']:
            return
        prev['evaluated_through_game_loop'] = int(game_loop)
        for entry in prev['order_entries']:
            oid = entry['order_id']
            if entry['initial_status'] in ('rejected', 'deduplicated'):
                entry['status_at_next_boundary'] = entry['initial_status']
            elif oid in self.orders_by_id:
                entry['status_at_next_boundary'] = self.orders_by_id[oid]['status']
        prev['boundary_settled'] = True

    async def _run_decision_round(self, state_before, own_units, enemy_units):
        game_loop = state_before['game_loop']
        self._settle_previous_round_boundary(game_loop)

        round_index = self.round_index
        self.round_index += 1
        self.next_decision_loop = ((game_loop // self.decision_interval_loops) + 1) * self.decision_interval_loops
        round_id = f'{self.match_id}:p{self.player_id}:r{round_index}:l{game_loop}'
        self.active_round_id = round_id
        history_before = [dict(h) for h in self.history[-HISTORY_LIMIT:]]

        request = {
            'match_id': self.match_id,
            'player_id': self.player_id,
            'side': self.side,
            'round_index': round_index,
            'round_id': round_id,
            'game_loop': game_loop,
            'max_orders': MAX_ORDERS_PER_ROUND,
            'observation': state_before,
            'history': history_before,
        }

        round_status = 'ok'
        round_error = None
        parsed = None
        raw_payload = None
        provider_reasoning = None
        metrics = {'latency_ms': 0.0, 'prompt_tokens': None, 'completion_tokens': None, 'total_tokens': None, 'cost_usd': None}
        started = asyncio.get_running_loop().time()
        try:
            async with asyncio.timeout(self.decision_deadline_seconds):
                reply = await self.policy.decide(request)
            metrics['latency_ms'] = round((asyncio.get_running_loop().time() - started) * 1000.0, 2)
            if isinstance(reply, dict) and 'raw_payload' in reply:
                if reply.get('round_id', round_id) != round_id or int(reply.get('game_loop', game_loop)) != game_loop:
                    self._log(
                        'stale_decision_ignored',
                        game_loop,
                        stale_round_id=reply.get('round_id'),
                        stale_game_loop=reply.get('game_loop'),
                        active_round_id=round_id,
                    )
                    round_status = 'timeout'
                    round_error = 'stale_round_response'
                else:
                    for k in ('prompt_tokens', 'completion_tokens', 'total_tokens', 'cost_usd', 'latency_ms'):
                        if reply.get(k) is not None:
                            metrics[k] = reply[k]
                    raw_payload = reply['raw_payload']
                    provider_reasoning = reply.get('provider_reasoning')
                    parsed, parse_err = parse_decision_payload(reply.get('decision_payload', raw_payload))
                    if parse_err is not None:
                        round_status = 'invalid_response'
                        round_error = parse_err
            else:
                parsed, parse_err = parse_decision_payload(reply)
                if parse_err is not None:
                    round_status = 'invalid_response'
                    round_error = parse_err
        except TimeoutError:
            metrics['latency_ms'] = round((asyncio.get_running_loop().time() - started) * 1000.0, 2)
            round_status = 'timeout'
            round_error = f'exceeded_deadline_{self.decision_deadline_seconds}s'
        except Exception as exc:
            metrics['latency_ms'] = round((asyncio.get_running_loop().time() - started) * 1000.0, 2)
            round_status = 'transport_error'
            round_error = f'{type(exc).__name__}: {exc}'
        finally:
            # Close the decision window immediately so late completions cannot mutate state.
            self.active_round_id = None

        admitted_entries = []
        canonical_orders = []
        rationale = None
        if round_status != 'ok':
            self.consecutive_failures += 1
        else:
            self.consecutive_failures = 0
            rationale = parsed['rationale']
            raw_orders = parsed['orders']
            batch_building_items = set()
            for idx, raw_order in enumerate(raw_orders):
                if idx >= MAX_ORDERS_PER_ROUND:
                    oid = raw_order.get('order_id', f'extra-{round_index}-{idx}') if isinstance(raw_order, dict) else f'extra-{round_index}-{idx}'
                    admitted_entries.append({
                        'order_id': str(oid)[:64], 'type': raw_order.get('type', 'unknown') if isinstance(raw_order, dict) else 'unknown',
                        'initial_status': 'rejected', 'reason': 'order_limit_exceeded', 'order': None,
                    })
                    continue
                norm_order, err = validate_order(raw_order)
                if err is not None:
                    oid = raw_order.get('order_id', f'invalid-{round_index}-{idx}') if isinstance(raw_order, dict) else f'invalid-{round_index}-{idx}'
                    admitted_entries.append({
                        'order_id': str(oid)[:64], 'type': raw_order.get('type', 'unknown') if isinstance(raw_order, dict) else 'unknown',
                        'initial_status': 'rejected', 'reason': err, 'order': None,
                    })
                    continue

                oid = norm_order['order_id']
                canon = canonical_order_payload(norm_order)
                if oid in self.orders_by_id:
                    existing = self.orders_by_id[oid]
                    if existing['canonical'] == canon:
                        admitted_entries.append({
                            'order_id': oid, 'type': norm_order['type'],
                            'initial_status': 'deduplicated', 'reason': f"existing_status:{existing['status']}",
                            'order': norm_order,
                        })
                        canonical_orders.append(norm_order)
                    else:
                        admitted_entries.append({
                            'order_id': oid, 'type': norm_order['type'],
                            'initial_status': 'rejected', 'reason': 'order_id_conflict',
                            'order': norm_order,
                        })
                    continue

                active_count = len(self._sorted_active_tasks())
                if active_count >= QUEUE_LIMIT and norm_order['type'] in ('build', 'train', 'research'):
                    admitted_entries.append({
                        'order_id': oid, 'type': norm_order['type'],
                        'initial_status': 'rejected', 'reason': 'queue_full',
                        'order': norm_order,
                    })
                    continue

                reject_reason = self._check_immediate_rejection(norm_order, own_units, enemy_units, batch_building_items)
                if reject_reason is not None:
                    admitted_entries.append({
                        'order_id': oid, 'type': norm_order['type'],
                        'initial_status': 'rejected', 'reason': reject_reason,
                        'order': norm_order,
                    })
                    continue

                if norm_order['type'] == 'build':
                    batch_building_items.add(norm_order['item'])
                canonical_orders.append(norm_order)
                admitted_entries.append({
                    'order_id': oid, 'type': norm_order['type'],
                    'initial_status': 'accepted', 'reason': None,
                    'order': norm_order,
                })

        # Write decision BEFORE mutating active execution queue or sending actions to SC2!
        self._log(
            'decision_recorded',
            game_loop,
            round_index=round_index,
            round_id=round_id,
            policy=self.policy.manifest_info(),
            state_before=state_before,
            history_before=history_before,
            round_status=round_status,
            round_error=round_error,
            orders=canonical_orders,
            rationale=rationale,
            provider_reasoning=provider_reasoning,
            raw_payload=raw_payload,
            admissions=[
                {'order_id': e['order_id'], 'type': e['type'], 'status': e['initial_status'], 'reason': e['reason']}
                for e in admitted_entries
            ],
            consecutive_failures=self.consecutive_failures,
            metrics=metrics,
        )

        # Materialize admitted orders and log individual admission outcomes.
        for entry in admitted_entries:
            if entry['initial_status'] in ('rejected', 'deduplicated'):
                self.recent_outcomes.append({
                    'order_id': entry['order_id'],
                    'type': entry['type'],
                    'summary': order_summary(entry['order']) if entry['order'] else entry['type'],
                    'status': entry['initial_status'],
                    'reason': entry['reason'],
                    'resolved_loop': game_loop,
                })
                self.recent_outcomes = self.recent_outcomes[-32:]
                self._log(
                    'order_status',
                    game_loop,
                    order_id=entry['order_id'],
                    order_type=entry['type'],
                    summary=order_summary(entry['order']) if entry['order'] else entry['type'],
                    from_status=None,
                    status=entry['initial_status'],
                    reason=entry['reason'],
                    progress='0/1',
                )
            else:
                self._admit_task(entry['order'], own_units, game_loop)

        self.round_records.append({
            'round_index': round_index,
            'round_id': round_id,
            'game_loop': game_loop,
            'next_decision_game_loop': self.next_decision_loop,
            'state_before': state_before,
            'history_before': history_before,
            'round_status': round_status,
            'orders': canonical_orders,
            'rationale': rationale,
            'order_entries': admitted_entries,
            'evaluated_through_game_loop': game_loop,
            'boundary_settled': False,
        })
        self.history.append({
            'round_index': round_index,
            'game_loop': game_loop,
            'round_status': round_status,
            'orders': [order_summary(o) for o in canonical_orders],
            'rejected': [
                {'order_id': e['order_id'], 'reason': e['reason']}
                for e in admitted_entries if e['initial_status'] == 'rejected'
            ],
        })

        if self.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            raise ParticipantError(
                f'commander failed {self.consecutive_failures} consecutive decision rounds ({round_status}: {round_error})'
            )

    def _check_immediate_rejection(self, order, own_units, enemy_units, batch_building_items):
        kind = order['type']
        if kind == 'build':
            spec = BUILD_CATALOG[order['item']]
            _, missing, _ = self._prerequisite_status(spec['requires'], own_units, batch_building_items)
            if missing is not None:
                return f'missing_dependency:{missing}'
        elif kind == 'train':
            spec = TRAIN_CATALOG[order['item']]
            _, missing, _ = self._prerequisite_status(spec['requires'], own_units, batch_building_items)
            if missing is not None:
                return f'missing_dependency:{missing}'
        elif kind == 'research':
            spec = RESEARCH_CATALOG[order['item']]
            _, missing, _ = self._prerequisite_status(spec['requires'], own_units, batch_building_items)
            if missing is not None:
                return f'missing_dependency:{missing}'
        elif kind == 'attack' and order['target_tag'] is not None:
            if not any(e['tag'] == order['target_tag'] for e in enemy_units):
                return 'target_in_fog'
        elif kind == 'use_ability':
            ability = order['ability']
            if ability in ('scan', 'mule'):
                orbitals = [u for u in own_units if u['type'] == 132 and u['build'] >= 1.0]
                if not orbitals:
                    return 'missing_dependency:orbital_command'
                if max(float(u.get('energy', 0.0)) for u in orbitals) < 50.0:
                    return 'insufficient_energy'
            elif ability == 'stim' and 15 not in self.completed_upgrades:
                return 'missing_dependency:stimpack'
        return None

    def _admit_task(self, order, own_units, game_loop):
        kind = order['type']
        oid = order['order_id']
        self.order_seq += 1

        if kind == 'set_economy':
            if self.active_economy_order_id and self.active_economy_order_id in self.orders_by_id:
                prev = self.orders_by_id[self.active_economy_order_id]
                if prev['status'] in ('accepted', 'waiting', 'dispatched'):
                    self._transition(prev, 'completed', game_loop, 'superseded_by_newer_economy_order')
            self.target_scvs = order['target_scvs']
            self.target_gas_workers = order['gas_workers']
            self.active_economy_order_id = oid

        if kind in ('move', 'attack', 'retreat'):
            for prev in self._sorted_active_tasks():
                if prev['order']['type'] in ('move', 'attack', 'retreat') and prev['order']['group'] == order['group']:
                    end_state = 'completed' if prev['status'] == 'dispatched' else 'failed'
                    self._transition(prev, end_state, game_loop, 'superseded')

        task = {
            'order_id': oid,
            'seq': self.order_seq,
            'order': order,
            'canonical': canonical_order_payload(order),
            'summary': order_summary(order),
            'status': 'accepted',
            'reason': None,
            'accepted_loop': int(game_loop),
            'dispatched_loop': None,
            'resolved_loop': None,
            'expires_loop': int(game_loop + order['expires_in_loops']) if 'expires_in_loops' in order else None,
            'completed_count': 0,
            'dispatched_count': 0,
            'engine_results': [],
        }

        if kind == 'build':
            spec = BUILD_CATALOG[order['item']]
            task['preexisting_tags'] = {u['tag'] for u in own_units if u['type'] in spec['unit_types']}
            task['subtasks'] = [
                {
                    'state': 'pending', 'builder_tag': None, 'producer_tag': None,
                    'foundation_tag': None, 'target_point': None, 'dispatched_loop': None, 'retries': 0,
                }
                for _ in range(order['count'])
            ]

        self.orders_by_id[oid] = task
        self._log(
            'order_status',
            game_loop,
            order_id=oid,
            order_type=kind,
            summary=task['summary'],
            from_status=None,
            status='accepted',
            reason=None,
            progress=self._task_progress_str(task),
        )

    def _find_build_point(self, ability, size, needs_addon, anchor, own_units, enemy_units, neutral_units, bases):
        x1, y1, x2, y2 = self.bounds
        obstacles = []
        for u in own_units + enemy_units:
            if u['type'] in TERRAN_STRUCTURES:
                r = 2.6 if u['type'] in (18, 36, 130, 132, 134) else 1.6
                obstacles.append((_pos(u), r))
                if u['type'] in (21, 27, 28):
                    obstacles.append(((u['x'] + 2.5, u['y'] - 0.5), 1.1))
        for u in neutral_units:
            obstacles.append((_pos(u), 1.45))
        for mp in self.known_minerals.values():
            obstacles.append((mp, 1.45))
        for gp in self.known_geysers.values():
            obstacles.append((gp, 1.65))
        # Keep mineral harvest lanes clear around every own townhall.
        mineral_lanes = []
        for b in bases:
            bp = _pos(b)
            for mp in self.known_minerals.values():
                if _dist(bp, mp) <= 10.5:
                    mineral_lanes.append(((bp[0] + mp[0]) / 2.0, (bp[1] + mp[1]) / 2.0))

        # Also avoid in-flight target points of other active build subtasks.
        for t in self._sorted_active_tasks():
            if t['order']['type'] == 'build':
                other_size = BUILD_CATALOG[t['order']['item']].get('size', 1.5)
                for st in t.get('subtasks', []):
                    if st.get('target_point') is not None and st['state'] in ('walking', 'constructing'):
                        obstacles.append((st['target_point'], other_size))

        shift = 0.5 if size in (1.5, 2.5) else 0.0
        banned = self.invalid_build_points[ability]
        for _ in range(96):
            i = self.spiral_cursor[ability]
            self.spiral_cursor[ability] += 1
            angle = i * pi * (3.0 - 5.0 ** 0.5)
            radius = 5.0 + (i % 48) * 0.35
            px = round(anchor[0] + radius * cos(angle) - shift) + shift
            py = round(anchor[1] + radius * sin(angle) - shift) + shift
            if not (x1 + size + 1.0 <= px <= x2 - size - (3.5 if needs_addon else 1.0) and y1 + size + 1.0 <= py <= y2 - size - 1.0):
                continue
            if (round(px, 2), round(py, 2)) in banned:
                continue
            if any(abs(px - q[0]) < size + r + 0.25 and abs(py - q[1]) < size + r + 0.25 for q, r in obstacles):
                continue
            if any(_dist((px, py), lane) < size + 2.1 for lane in mineral_lanes):
                continue
            if needs_addon:
                ax, ay = px + 2.5, py - 0.5
                if any(abs(ax - q[0]) < 1.1 + r and abs(ay - q[1]) < 1.1 + r for q, r in obstacles):
                    continue
            return (px, py)
        return None

    def _execute_step(self, shown, own_units, own_by_tag, own_by_type, enemy_units, neutral_units):
        game_loop = int(shown['game_loop'])
        commands = []
        meta = []
        used_tags = set()

        res_m, res_g = self._reserved_in_flight_resources(own_by_tag)
        avail_m = max(0, int(shown['minerals']) - res_m)
        avail_g = max(0, int(shown['vespene']) - res_g)
        avail_supply = int(shown['food_cap'] - shown['food_used'])

        bases = [u for u in own_units if u['type'] in TOWNHALL_TYPES]
        ready_bases = [u for u in bases if u['build'] >= 1.0]
        landmarks = self._landmarks(bases)
        workers = own_by_type[45]
        patches = [u for u in neutral_units if u.get('mineral_contents', 0) > 0]
        geysers = [u for u in neutral_units if u.get('vespene_contents', 0) > 0]
        producer_slots_used = defaultdict(int)

        def emit(order_id, sub_kind, ability, unit_tags, *, point=None, target=None, queue=False, info=None):
            if len(commands) >= 64:
                return False
            tags = [int(t) for t in unit_tags if t in own_by_tag][:256]
            if not tags:
                return False
            cmd = {'ability': int(ability), 'units': tags}
            if queue:
                cmd['queue'] = True
            if point is not None:
                cmd['point'] = _clamp_point(point, self.bounds, margin=0.05)
            elif target is not None:
                cmd['target'] = int(target)
            commands.append(cmd)
            meta.append({
                'order_id': order_id,
                'sub_kind': sub_kind,
                'ability': int(ability),
                'unit_tags': tags,
                'point': cmd.get('point'),
                'target': cmd.get('target'),
                'info': info or {},
            })
            return True

        # Lower completed Supply Depots for base passability.
        for depot in own_by_type[19]:
            if depot['build'] >= 1.0 and not depot.get('orders'):
                emit(None, 'depot_lower', 556, [depot['tag']])
                used_tags.add(depot['tag'])

        # Process active Commander orders in strict (-priority, seq) order.
        active_tasks = self._sorted_active_tasks()
        for task in active_tasks:
            kind = task['order']['type']
            order = task['order']
            oid = task['order_id']

            if kind == 'assign_group':
                ut = order['unit_type']
                pool = self._select_group_units(order['from_group'], own_units)
                if ut != 'all_combat':
                    type_ids = CANONICAL_EQUIVALENTS[ut]
                    pool = [u for u in pool if u['type'] in type_ids]
                else:
                    pool = [u for u in pool if u['type'] in COMBAT_UNIT_TYPES]
                if not pool and ut == 'scv':
                    pool = [w for w in workers if self.unit_groups.get(w['tag']) != order['group'] and not WORKER_BUILD_ABILITIES.intersection(w.get('orders', []))]
                if not pool:
                    self._transition(task, 'failed', game_loop, 'no_units')
                else:
                    for u in pool[:order['count']]:
                        self.unit_groups[u['tag']] = order['group']
                    self._transition(task, 'completed', game_loop, None)
                continue

            if kind == 'set_economy':
                if task['status'] == 'accepted':
                    self._transition(task, 'dispatched', game_loop, None)
                if self.target_scvs is not None:
                    in_prog = sum(524 in b.get('orders', []) for b in ready_bases)
                    needed = self.target_scvs - (len(workers) + in_prog)
                    for b in ready_bases:
                        if needed <= 0 or avail_m < 50 or avail_supply < 1:
                            break
                        if b['tag'] in used_tags or b.get('orders') or producer_slots_used[b['tag']] >= 1:
                            continue
                        if emit(oid, 'economy_scv', 524, [b['tag']]):
                            used_tags.add(b['tag'])
                            producer_slots_used[b['tag']] += 1
                            avail_m -= 50
                            avail_supply -= 1
                            needed -= 1
                continue

            if kind == 'build':
                spec = BUILD_CATALOG[order['item']]
                prereq_ok, missing, waiting_dep = self._prerequisite_status(spec['requires'], own_units, set())
                if missing is not None:
                    self._transition(task, 'failed', game_loop, f'missing_dependency:{missing}')
                    continue
                if not prereq_ok:
                    if task['status'] == 'accepted':
                        self._transition(task, 'waiting', game_loop, f'waiting_dependency:{waiting_dep}')
                    continue

                for st_idx, st in enumerate(task['subtasks']):
                    if st['state'] not in ('pending', 'exploring'):
                        continue

                    # Resume orphaned unfinished structure of this exact type first if available.
                    if spec['kind'] == 'structure' and st['state'] == 'pending':
                        claimed = {
                            other_st['foundation_tag']
                            for other_t in active_tasks if other_t['order']['type'] == 'build'
                            for other_st in other_t.get('subtasks', [])
                            if other_st.get('foundation_tag') is not None
                        }
                        orphaned = [
                            u for u in own_units
                            if u['type'] in spec['unit_types'] and u['build'] < 1.0 and u['tag'] not in claimed
                            and not any(_dist(_pos(w), _pos(u)) <= 3.0 and (WORKER_BUILD_ABILITIES.intersection(w.get('orders', [])) or 1 in w.get('orders', [])) for w in workers)
                        ]
                        if orphaned:
                            free_workers = [
                                w for w in workers
                                if w['tag'] not in used_tags and self.unit_groups.get(w['tag']) != 'scout'
                                and not WORKER_BUILD_ABILITIES.intersection(w.get('orders', []))
                            ]
                            if free_workers:
                                target_struct = orphaned[0]
                                builder = min(free_workers, key=lambda w: (_dist(_pos(w), _pos(target_struct)), w['tag']))
                                if emit(oid, 'build_resume', 1, [builder['tag']], target=target_struct['tag'],
                                        info={'subtask_idx': st_idx, 'builder_tag': builder['tag'],
                                              'foundation_tag': target_struct['tag'], 'target_point': _pos(target_struct)}):
                                    used_tags.add(builder['tag'])
                                continue

                    if avail_m < spec['minerals'] or avail_g < spec['vespene']:
                        wait_why = 'minerals' if avail_m < spec['minerals'] else 'vespene'
                        if task['status'] in ('accepted', 'waiting'):
                            self._transition(task, 'waiting', game_loop, wait_why)
                        # Reserve resources for higher-priority ready build order!
                        avail_m = max(0, avail_m - spec['minerals'])
                        avail_g = max(0, avail_g - spec['vespene'])
                        break

                    if spec['kind'] == 'morph':
                        candidates = [
                            u for u in own_units
                            if u['type'] in spec['producer_types'] and u['build'] >= 1.0
                            and not u.get('orders') and u['tag'] not in used_tags
                        ]
                        if not candidates:
                            if task['status'] in ('accepted', 'waiting'):
                                self._transition(task, 'waiting', game_loop, 'producer_busy')
                            break
                        prod = candidates[0]
                        if emit(oid, 'build_morph', spec['ability'], [prod['tag']],
                                info={'subtask_idx': st_idx, 'producer_tag': prod['tag']}):
                            used_tags.add(prod['tag'])
                            avail_m -= spec['minerals']
                            avail_g -= spec['vespene']
                        continue

                    if spec['kind'] == 'addon':
                        candidates = [
                            u for u in own_units
                            if u['type'] in spec['producer_types'] and u['build'] >= 1.0
                            and not u.get('orders') and not u.get('addon') and u['tag'] not in used_tags
                        ]
                        if not candidates:
                            if task['status'] in ('accepted', 'waiting'):
                                self._transition(task, 'waiting', game_loop, 'producer_busy')
                            break
                        prod = candidates[0]
                        if emit(oid, 'build_addon', spec['ability'], [prod['tag']],
                                info={'subtask_idx': st_idx, 'producer_tag': prod['tag']}):
                            used_tags.add(prod['tag'])
                            avail_m -= spec['minerals']
                            avail_g -= spec['vespene']
                        continue

                    free_workers = [
                        w for w in workers
                        if w['tag'] not in used_tags and self.unit_groups.get(w['tag']) != 'scout'
                        and not WORKER_BUILD_ABILITIES.intersection(w.get('orders', []))
                    ]
                    if not free_workers:
                        if task['status'] in ('accepted', 'waiting'):
                            self._transition(task, 'waiting', game_loop, 'no_available_worker')
                        break

                    if spec['kind'] == 'geyser':
                        anchor = self._resolve_target_point(order['target'], landmarks)
                        ref_positions = [_pos(r) for r in own_by_type[20] + own_by_type[1943]]
                        avail_geysers = [
                            g for g in geysers
                            if min((_dist(_pos(g), _pos(b)) for b in bases), default=99.0) <= 12.5
                            and not any(_dist(_pos(g), rp) <= 2.5 for rp in ref_positions)
                        ]
                        if not avail_geysers:
                            self._transition(task, 'failed', game_loop, 'no_geyser_available')
                            break
                        target_geyser = min(avail_geysers, key=lambda g: _dist(_pos(g), anchor))
                        builder = min(free_workers, key=lambda w: (_dist(_pos(w), _pos(target_geyser)), w['tag']))
                        if emit(oid, 'build_geyser', spec['ability'], [builder['tag']], target=target_geyser['tag'],
                                info={'subtask_idx': st_idx, 'builder_tag': builder['tag'], 'target_point': _pos(target_geyser)}):
                            used_tags.add(builder['tag'])
                            avail_m -= spec['minerals']
                            avail_g -= spec['vespene']
                        continue

                    # Structure placement (including Command Center expansion discovery)
                    if order['item'] == 'command_center' and order['target'] in ('natural', 'third'):
                        clusters = self._mineral_clusters()
                        unclaimed = [
                            c for c in clusters
                            if min((_dist(c['center'], _pos(b)) for b in bases), default=99.0) > 12.0
                            and _dist(c['center'], tuple(landmarks['enemy_main'])) > 18.0
                        ]
                        unclaimed.sort(key=lambda c: _dist(c['center'], self.home))
                        if not unclaimed:
                            # Sweep an arc around home toward map center to reveal expansion mineral pockets in fog.
                            cx, cy = landmarks['center']
                            base_angle = math_atan2(cy - self.home[1], cx - self.home[0])
                            offsets = (0.0, 0.58, -0.58, 1.08, -1.08)
                            radii = (25.0, 34.0) if order['target'] == 'natural' else (36.0, 46.0)
                            waypoints = [
                                tuple(_clamp_point(
                                    [self.home[0] + rad * cos(base_angle + off), self.home[1] + rad * sin(base_angle + off)],
                                    self.bounds, margin=4.0,
                                ))
                                for rad in radii for off in offsets
                            ]
                            wp_idx = st.get('explore_idx', 0) % len(waypoints)
                            approach = waypoints[wp_idx]
                            builder = (
                                own_by_tag[st['builder_tag']]
                                if st.get('builder_tag') in own_by_tag
                                else min(free_workers, key=lambda w: (_dist(_pos(w), approach), w['tag']))
                            )
                            used_tags.add(builder['tag'])
                            avail_m -= spec['minerals']
                            if st['state'] == 'exploring' and (_dist(_pos(builder), approach) <= 4.5 or not builder.get('orders')):
                                wp_idx = (wp_idx + 1) % len(waypoints)
                                st['explore_idx'] = wp_idx
                                approach = waypoints[wp_idx]
                                emit(oid, 'build_explore', 3794, [builder['tag']], point=approach,
                                     info={'subtask_idx': st_idx, 'builder_tag': builder['tag'], 'target_point': approach})
                            elif st['state'] != 'exploring':
                                emit(oid, 'build_explore', 3794, [builder['tag']], point=approach,
                                     info={'subtask_idx': st_idx, 'builder_tag': builder['tag'], 'target_point': approach})
                            if task['status'] == 'accepted':
                                self._transition(task, 'waiting', game_loop, 'revealing_expansion_site')
                            continue
                        chosen_cluster = unclaimed[0] if order['target'] == 'natural' or len(unclaimed) == 1 else unclaimed[1]
                        point = chosen_cluster['candidates'][0] if chosen_cluster['candidates'] else None
                    else:
                        anchor = self._resolve_target_point(order['target'], landmarks)
                        point = self._find_build_point(
                            spec['ability'], spec['size'], spec['needs_addon_space'],
                            anchor, own_units, enemy_units, neutral_units, bases,
                        )

                    if point is None:
                        self._transition(task, 'failed', game_loop, 'no_valid_placement')
                        break

                    builder = (
                        own_by_tag[st['builder_tag']]
                        if st.get('builder_tag') in own_by_tag and st['builder_tag'] not in used_tags
                        else min(free_workers, key=lambda w: (_dist(_pos(w), point), w['tag']))
                    )
                    if emit(oid, 'build_structure', spec['ability'], [builder['tag']], point=point,
                            info={'subtask_idx': st_idx, 'builder_tag': builder['tag'], 'target_point': point}):
                        used_tags.add(builder['tag'])
                        avail_m -= spec['minerals']
                        avail_g -= spec['vespene']
                continue

            if kind == 'train':
                spec = TRAIN_CATALOG[order['item']]
                prereq_ok, missing, waiting_dep = self._prerequisite_status(spec['requires'], own_units, set())
                if missing is not None:
                    self._transition(task, 'failed', game_loop, f'missing_dependency:{missing}')
                    continue
                if not prereq_ok:
                    if task['status'] in ('accepted', 'waiting'):
                        self._transition(task, 'waiting', game_loop, f'waiting_dependency:{waiting_dep}')
                    continue

                to_queue = order['count'] - task['dispatched_count']
                if to_queue <= 0:
                    continue

                if avail_supply < spec['supply']:
                    if task['status'] in ('accepted', 'waiting'):
                        self._transition(task, 'waiting', game_loop, 'supply_blocked')
                    continue

                if avail_m < spec['minerals'] or avail_g < spec['vespene']:
                    wait_why = 'minerals' if avail_m < spec['minerals'] else 'vespene'
                    if task['status'] in ('accepted', 'waiting'):
                        self._transition(task, 'waiting', game_loop, wait_why)
                    avail_m = max(0, avail_m - spec['minerals'])
                    avail_g = max(0, avail_g - spec['vespene'])
                    continue

                producers = []
                for u in own_units:
                    if u['type'] not in spec['producer_types'] or u['build'] < 1.0:
                        continue
                    addon = own_by_tag.get(u.get('addon', 0)) if u.get('addon') else None
                    if spec['addon_required'] is not None:
                        if addon is None or addon['type'] != spec['addon_required'] or addon['build'] < 1.0:
                            continue
                    max_slots = 2 if (spec['reactor_type'] and addon and addon['type'] == spec['reactor_type'] and addon['build'] >= 1.0) else 1
                    # Do not train on a structure currently building an addon.
                    if any(a in u.get('orders', []) for a in (421, 422, 454, 455, 487, 488, 1516)):
                        continue
                    free_slots = max_slots - len(u.get('orders', [])) - producer_slots_used[u['tag']]
                    if free_slots > 0:
                        producers.append((u, free_slots))

                if not producers:
                    if task['status'] in ('accepted', 'waiting'):
                        self._transition(task, 'waiting', game_loop, 'producer_busy')
                    continue

                for prod, free_slots in producers:
                    for _ in range(free_slots):
                        if to_queue <= 0 or avail_m < spec['minerals'] or avail_g < spec['vespene'] or avail_supply < spec['supply']:
                            break
                        if emit(oid, 'train_unit', spec['ability'], [prod['tag']]):
                            producer_slots_used[prod['tag']] += 1
                            avail_m -= spec['minerals']
                            avail_g -= spec['vespene']
                            avail_supply -= spec['supply']
                            to_queue -= 1
                continue

            if kind == 'research':
                spec = RESEARCH_CATALOG[order['item']]
                if spec['upgrade_id'] in self.completed_upgrades:
                    self._transition(task, 'completed', game_loop, None)
                    continue
                if task['status'] == 'dispatched':
                    continue
                prereq_ok, missing, waiting_dep = self._prerequisite_status(spec['requires'], own_units, set())
                if missing is not None:
                    self._transition(task, 'failed', game_loop, f'missing_dependency:{missing}')
                    continue
                if not prereq_ok:
                    if task['status'] in ('accepted', 'waiting'):
                        self._transition(task, 'waiting', game_loop, f'waiting_dependency:{waiting_dep}')
                    continue
                if avail_m < spec['minerals'] or avail_g < spec['vespene']:
                    wait_why = 'minerals' if avail_m < spec['minerals'] else 'vespene'
                    if task['status'] in ('accepted', 'waiting'):
                        self._transition(task, 'waiting', game_loop, wait_why)
                    avail_m = max(0, avail_m - spec['minerals'])
                    avail_g = max(0, avail_g - spec['vespene'])
                    continue
                researchers = [
                    u for u in own_units
                    if u['type'] in spec['producer_types'] and u['build'] >= 1.0
                    and not u.get('orders') and u['tag'] not in used_tags
                ]
                if not researchers:
                    if task['status'] in ('accepted', 'waiting'):
                        self._transition(task, 'waiting', game_loop, 'producer_busy')
                    continue
                r = researchers[0]
                if emit(oid, 'research_upgrade', spec['ability'], [r['tag']], info={'producer_tag': r['tag']}):
                    used_tags.add(r['tag'])
                    avail_m -= spec['minerals']
                    avail_g -= spec['vespene']
                continue

            if kind == 'scout':
                if task['status'] == 'dispatched':
                    continue
                target_point = self._resolve_target_point(order['target'], landmarks)
                if order['unit_type'] == 'scv':
                    existing = [w for w in workers if self.unit_groups.get(w['tag']) == order['group'] and w['tag'] not in used_tags]
                    pool = existing or [
                        w for w in workers
                        if w['tag'] not in used_tags and not WORKER_BUILD_ABILITIES.intersection(w.get('orders', []))
                    ]
                else:
                    pool = [m for m in own_by_type[48] if m['build'] >= 1.0 and m['tag'] not in used_tags]
                if not pool:
                    self._transition(task, 'failed', game_loop, 'no_units')
                    continue
                unit = min(pool, key=lambda u: (_dist(_pos(u), target_point), u['tag']))
                self.unit_groups[unit['tag']] = order['group']
                if emit(oid, 'scout_move', 3794, [unit['tag']], point=target_point,
                        info={'scout_tag': unit['tag'], 'target_point': target_point}):
                    used_tags.add(unit['tag'])
                continue

            if kind in ('move', 'retreat'):
                target_point = self._resolve_target_point(order['target'], landmarks)
                members = [u for u in self._select_group_units(order['group'], own_units) if u['tag'] not in used_tags and u['type'] != 32]
                if not members:
                    if task['status'] != 'dispatched':
                        self._transition(task, 'failed', game_loop, 'no_units')
                    continue
                if task['status'] != 'dispatched' or any(not u.get('orders') and _dist(_pos(u), target_point) > 5.0 for u in members):
                    tags = [u['tag'] for u in members if task['status'] != 'dispatched' or not u.get('orders')]
                    if tags and emit(oid, f'{kind}_group', 3794, tags, point=target_point, info={'target_point': target_point}):
                        used_tags.update(tags)
                continue

            if kind == 'attack':
                members = [u for u in self._select_group_units(order['group'], own_units, combat_default=True) if u['tag'] not in used_tags]
                if not members:
                    if task['status'] != 'dispatched':
                        self._transition(task, 'failed', game_loop, 'no_units')
                    continue
                if order['target_tag'] is not None:
                    enemy = next((e for e in enemy_units if e['tag'] == order['target_tag']), None)
                    if enemy is None:
                        self._transition(task, 'failed', game_loop, 'target_in_fog')
                        continue
                    if task['status'] != 'dispatched':
                        tags = [u['tag'] for u in members]
                        if emit(oid, 'attack_target', 3674, tags, target=enemy['tag'],
                                info={'last_target_pos': _pos(enemy)}):
                            used_tags.update(tags)
                else:
                    target_point = self._resolve_target_point(order['target'], landmarks)
                    movable = [u for u in members if u['type'] != 32]
                    to_send = movable if task['status'] != 'dispatched' else [
                        u for u in movable if not u.get('orders') and _dist(_pos(u), target_point) > 5.5
                    ]
                    if to_send and emit(oid, 'attack_point', 3674, [u['tag'] for u in to_send], point=target_point,
                                        info={'target_point': target_point}):
                        used_tags.update(u['tag'] for u in to_send)
                continue

            if kind == 'siege':
                if task['status'] == 'dispatched':
                    continue
                members = self._select_group_units(order['group'], own_units, combat_default=True)
                src_type = 33 if order['mode'] == 'siege' else 32
                dst_type = 32 if order['mode'] == 'siege' else 33
                ability = 388 if order['mode'] == 'siege' else 390
                src_tanks = [u for u in members if u['type'] == src_type and u['tag'] not in used_tags]
                dst_tanks = [u for u in members if u['type'] == dst_type]
                if not src_tanks:
                    if dst_tanks:
                        self._transition(task, 'completed', game_loop, None)
                    else:
                        self._transition(task, 'failed', game_loop, 'no_units')
                    continue
                tags = [u['tag'] for u in src_tanks]
                if emit(oid, 'siege_morph', ability, tags, info={'tank_tags': tags}):
                    used_tags.update(tags)
                continue

            if kind == 'use_ability':
                if task['status'] == 'dispatched':
                    continue
                ab = order['ability']
                if ab == 'scan':
                    orbitals = [u for u in own_by_type[132] if u['build'] >= 1.0 and float(u.get('energy', 0.0)) >= 50.0 and u['tag'] not in used_tags]
                    if not orbitals:
                        self._transition(task, 'failed', game_loop, 'insufficient_energy')
                        continue
                    target_point = self._resolve_target_point(order['target'], landmarks)
                    oc = orbitals[0]
                    if emit(oid, 'ability_scan', 399, [oc['tag']], point=target_point):
                        used_tags.add(oc['tag'])
                elif ab == 'mule':
                    orbitals = [u for u in own_by_type[132] if u['build'] >= 1.0 and float(u.get('energy', 0.0)) >= 50.0 and u['tag'] not in used_tags]
                    if not orbitals:
                        self._transition(task, 'failed', game_loop, 'insufficient_energy')
                        continue
                    anchor = self._resolve_target_point(order['target'], landmarks)
                    if not patches:
                        self._transition(task, 'failed', game_loop, 'no_mineral_target')
                        continue
                    patch = min(patches, key=lambda p: _dist(_pos(p), anchor))
                    oc = min(orbitals, key=lambda o: _dist(_pos(o), _pos(patch)))
                    if emit(oid, 'ability_mule', 171, [oc['tag']], target=patch['tag']):
                        used_tags.add(oc['tag'])
                elif ab == 'stim':
                    if 15 not in self.completed_upgrades:
                        self._transition(task, 'failed', game_loop, 'missing_dependency:stimpack')
                        continue
                    members = [u for u in self._select_group_units(order['group'], own_units, combat_default=True) if u['tag'] not in used_tags]
                    marines = [u['tag'] for u in members if u['type'] == 48 and float(u['health']) > 15.0]
                    marauders = [u['tag'] for u in members if u['type'] == 51 and float(u['health']) > 25.0]
                    if not marines and not marauders:
                        self._transition(task, 'failed', game_loop, 'no_units')
                        continue
                    if marines:
                        emit(oid, 'ability_stim', 380, marines)
                        used_tags.update(marines)
                    if marauders:
                        emit(oid, 'ability_stim', 253, marauders)
                        used_tags.update(marauders)
                continue

        # Worker mineral return for idle non-scout SCVs and MULEs, plus gas worker balancing.
        if patches:
            for unit in workers + own_by_type[268]:
                if unit['tag'] in used_tags or unit.get('orders') or self.unit_groups.get(unit['tag']) == 'scout':
                    continue
                patch = min(
                    patches,
                    key=lambda p: _dist(_pos(unit), _pos(p)) + 1.8 * min((_dist(_pos(p), _pos(b)) for b in ready_bases), default=0.0),
                )
                ability = 295 if unit['type'] == 45 else 166
                if emit(None, 'worker_gather', ability, [unit['tag']], target=patch['tag']):
                    used_tags.add(unit['tag'])

        if game_loop >= self.last_gas_balance_loop + 32:
            ready_refs = [r for r in own_by_type[20] + own_by_type[1943] if r['build'] >= 1.0]
            desired_total_gas = min(self.target_gas_workers, 3 * len(ready_refs))
            current_total_gas = sum(int(r.get('assigned', 0)) for r in ready_refs)
            if current_total_gas < desired_total_gas:
                for ref in ready_refs:
                    if int(ref.get('assigned', 0)) >= min(3, int(ref.get('ideal', 3) or 3)):
                        continue
                    pool = [
                        w for w in workers
                        if w['tag'] not in used_tags and self.unit_groups.get(w['tag']) != 'scout'
                        and not WORKER_BUILD_ABILITIES.intersection(w.get('orders', []))
                        and set(w.get('orders', [])).issubset({1, 295, 296, 3666, 3667})
                        and _dist(_pos(w), _pos(ref)) <= 18.0
                    ]
                    if pool and emit(self.active_economy_order_id, 'worker_gas', 295,
                                     [min(pool, key=lambda w: _dist(_pos(w), _pos(ref)))['tag']], target=ref['tag']):
                        self.last_gas_balance_loop = game_loop
                        break
            elif current_total_gas > desired_total_gas and patches:
                for ref in ready_refs:
                    if int(ref.get('assigned', 0)) <= 0:
                        continue
                    near_gas = [
                        w for w in workers
                        if w['tag'] not in used_tags and self.unit_groups.get(w['tag']) != 'scout'
                        and not WORKER_BUILD_ABILITIES.intersection(w.get('orders', []))
                        and _dist(_pos(w), _pos(ref)) <= 6.5
                    ]
                    if near_gas:
                        w = min(near_gas, key=lambda u: _dist(_pos(u), _pos(ref)))
                        patch = min(patches, key=lambda p: _dist(_pos(w), _pos(p)))
                        if emit(self.active_economy_order_id, 'worker_gas', 295, [w['tag']], target=patch['tag']):
                            self.last_gas_balance_loop = game_loop
                            break

        self._pending_action_meta = meta
        return commands

    async def step(self, shown, upgrades=None):
        """Process one 8-loop arena observation; pause for Commander decision only at 336-loop boundaries."""
        own_units, own_by_tag, own_by_type, enemy_units, neutral_units = self._sync_world(shown, upgrades)
        game_loop = int(shown['game_loop'])
        if game_loop >= self.next_decision_loop:
            state_before = self.build_observation(shown, own_units, own_by_tag, own_by_type, enemy_units)
            await self._run_decision_round(state_before, own_units, enemy_units)
        return self._execute_step(shown, own_units, own_by_tag, own_by_type, enemy_units, neutral_units)

    def on_action_results(self, game_loop, results):
        """Record actual SC2 engine ActionResult facts AFTER RequestAction completes."""
        meta = self._pending_action_meta
        self._pending_action_meta = []
        if not meta:
            return

        logged_cmds = []
        for entry, code in zip(meta, results):
            res_name = _action_result_name(code)
            oid = entry['order_id']
            sub_kind = entry['sub_kind']
            info = entry['info']
            logged_cmds.append({
                'order_id': oid,
                'sub_kind': sub_kind,
                'ability': entry['ability'],
                'unit_tags': entry['unit_tags'],
                'point': entry['point'],
                'target': entry['target'],
                'result_code': int(code),
                'result': res_name,
            })

            if oid is None or oid not in self.orders_by_id:
                continue
            task = self.orders_by_id[oid]
            if res_name not in task['engine_results']:
                task['engine_results'].append(res_name)

            if int(code) == 1:  # ActionResult.Success
                if sub_kind == 'build_explore':
                    st = task['subtasks'][info['subtask_idx']]
                    st['state'] = 'exploring'
                    st['builder_tag'] = info['builder_tag']
                    st['target_point'] = info['target_point']
                    st['dispatched_loop'] = int(game_loop)
                elif sub_kind in ('build_structure', 'build_geyser', 'build_resume'):
                    st = task['subtasks'][info['subtask_idx']]
                    st['state'] = 'walking'
                    st['builder_tag'] = info['builder_tag']
                    st['foundation_tag'] = info.get('foundation_tag')
                    st['target_point'] = info['target_point']
                    st['dispatched_loop'] = int(game_loop)
                    self._transition(task, 'dispatched', game_loop, None)
                elif sub_kind in ('build_morph', 'build_addon'):
                    st = task['subtasks'][info['subtask_idx']]
                    st['state'] = 'constructing'
                    st['producer_tag'] = info['producer_tag']
                    st['dispatched_loop'] = int(game_loop)
                    self._transition(task, 'dispatched', game_loop, None)
                elif sub_kind == 'train_unit':
                    task['dispatched_count'] += 1
                    self._transition(task, 'dispatched', game_loop, None)
                elif sub_kind == 'research_upgrade':
                    task['producer_tag'] = info['producer_tag']
                    self._transition(task, 'dispatched', game_loop, None)
                elif sub_kind == 'scout_move':
                    task['scout_tag'] = info['scout_tag']
                    task['target_point'] = info['target_point']
                    self._transition(task, 'dispatched', game_loop, None)
                elif sub_kind in ('move_group', 'retreat_group', 'attack_point'):
                    task['target_point'] = info['target_point']
                    self._transition(task, 'dispatched', game_loop, None)
                elif sub_kind == 'attack_target':
                    task['last_target_pos'] = info['last_target_pos']
                    self._transition(task, 'dispatched', game_loop, None)
                elif sub_kind == 'siege_morph':
                    task['tank_tags'] = info['tank_tags']
                    self._transition(task, 'dispatched', game_loop, None)
                elif sub_kind in ('ability_scan', 'ability_mule', 'ability_stim'):
                    self._transition(task, 'dispatched', game_loop, None)
            else:
                if sub_kind == 'build_structure' and entry['point'] is not None:
                    st = task['subtasks'][info['subtask_idx']]
                    self.invalid_build_points[entry['ability']].add(
                        (round(entry['point'][0], 2), round(entry['point'][1], 2))
                    )
                    st['retries'] += 1
                    if st['retries'] >= 24:
                        self._transition(task, 'failed', game_loop, f'engine_rejected:{res_name}')
                    else:
                        self._transition(task, 'waiting', game_loop, f'placement_retry:{res_name}')
                elif sub_kind not in ('economy_scv', 'worker_gas'):
                    task['retries'] = task.get('retries', 0) + 1
                    if task['retries'] >= 3:
                        self._transition(task, 'failed', game_loop, f'engine_rejected:{res_name}')

        self._log('action_dispatched', game_loop, commands=logged_cmds)

    def finalize(self, *, game_loop, status, outcome, reason, shown=None, upgrades=None):
        """Reconcile final game state and materialize validated dataset JSONL rows."""
        if self._finalized:
            return
        self._finalized = True
        if shown is not None:
            self._sync_world(shown, upgrades)
        final_loop = int(game_loop if game_loop is not None else self.last_game_loop)
        self._settle_previous_round_boundary(final_loop)

        match_outcome_base = {
            'status': status,
            'outcome': outcome,
            'reason': reason,
            'final_game_loop': final_loop,
        }
        self._log('match_finalized', final_loop, **match_outcome_base)

        if self.dataset_path is None:
            return

        policy_meta = self.policy.manifest_info()
        tmp = self.dataset_path.with_name(self.dataset_path.name + '.tmp')
        with tmp.open('w', encoding='utf-8') as out:
            for rec in self.round_records:
                order_rows = []
                counts = Counter()
                for entry in rec['order_entries']:
                    oid = entry['order_id']
                    init_st = entry['initial_status']
                    if init_st in ('rejected', 'deduplicated'):
                        counts[init_st] += 1
                        order_rows.append({
                            'order_id': oid,
                            'type': entry['type'],
                            'status_at_next_boundary': init_st,
                            'final_status': init_st,
                            'reason': entry['reason'],
                            'dispatched_loop': None,
                            'resolved_loop': rec['game_loop'],
                            'engine_results': [],
                        })
                    else:
                        counts['accepted'] += 1
                        t = self.orders_by_id[oid]
                        counts[t['status']] += 1
                        order_rows.append({
                            'order_id': oid,
                            'type': entry['type'],
                            'status_at_next_boundary': entry.get('status_at_next_boundary', t['status']),
                            'final_status': t['status'],
                            'reason': t.get('reason'),
                            'dispatched_loop': t.get('dispatched_loop'),
                            'resolved_loop': t.get('resolved_loop'),
                            'engine_results': list(t.get('engine_results', [])),
                        })

                eligible = (
                    bool(rec['state_before'])
                    and rec['round_status'] == 'ok'
                    and status == 'completed'
                    and outcome in ('win', 'loss', 'draw')
                )
                row = {
                    'schema_version': DATASET_ROW_SCHEMA,
                    'controller_version': CONTROLLER_VERSION,
                    'catalog_version': CATALOG_VERSION,
                    'match_id': self.match_id,
                    'side': self.side,
                    'player_id': self.player_id,
                    'round_index': rec['round_index'],
                    'round_id': rec['round_id'],
                    'game_loop': rec['game_loop'],
                    'next_decision_game_loop': rec['next_decision_game_loop'],
                    'policy': {
                        'kind': policy_meta['kind'],
                        'model': policy_meta['model'],
                        'prompt_sha256': policy_meta.get('prompt_sha256'),
                    },
                    'state_before': rec['state_before'],
                    'history_before': rec['history_before'],
                    'commander_decision': {
                        'round_status': rec['round_status'],
                        'orders': rec['orders'],
                        'rationale': rec['rationale'],
                    },
                    'execution': {
                        'evaluated_through_game_loop': rec['evaluated_through_game_loop'],
                        'admitted_count': counts['accepted'],
                        'deduplicated_count': counts['deduplicated'],
                        'rejected_count': counts['rejected'],
                        'completed_count': counts['completed'],
                        'dispatched_count': counts['dispatched'],
                        'waiting_count': counts['waiting'],
                        'failed_count': counts['failed'],
                        'orders': order_rows,
                    },
                    'match_outcome': {
                        **match_outcome_base,
                        'dataset_eligible': eligible,
                    },
                }
                validate_dataset_row(row)
                out.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(self.dataset_path)
