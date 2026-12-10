"""Neutral Commander protocol: Terran pilot catalog, observation/order schemas, and dataset row contract."""
import hashlib
import json
import math
import re

CONTROLLER_VERSION = 'commander-controller.v1'
CATALOG_VERSION = 'terran-pilot.v1'
DATASET_ROW_SCHEMA = 'commander_decision_row.v2'

STEP_LOOPS = 8
DECISION_INTERVAL_LOOPS = 336
MAX_GAME_LOOP = 40320
DEFAULT_DECISION_DEADLINE_SECONDS = 120.0
MAX_ORDERS_PER_ROUND = 8
MAX_RATIONALE_LENGTH = 1200
MAX_CONSECUTIVE_FAILURES = 3
HISTORY_LIMIT = 8
QUEUE_LIMIT = 24

ORDER_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')
HIDDEN_REASONING_KEYS = frozenset({
    'reasoning', 'reasoning_content', 'reasoning_details', 'thinking', 'thought', 'thoughts', 'chain_of_thought',
})
GROUPS = ('main_army', 'group_1', 'group_2', 'scout')
GROUP_SELECTORS = ('all_army', 'main_army', 'group_1', 'group_2', 'scout')
LANDMARKS = ('main', 'natural', 'third', 'center', 'enemy_main', 'enemy_natural')

UNIT_TYPE_NAMES = {
    18: 'command_center',
    36: 'command_center_flying',
    132: 'orbital_command',
    134: 'orbital_command_flying',
    130: 'planetary_fortress',
    19: 'supply_depot',
    47: 'supply_depot_lowered',
    20: 'refinery',
    1943: 'refinery',
    21: 'barracks',
    46: 'barracks_flying',
    22: 'engineering_bay',
    27: 'factory',
    43: 'factory_flying',
    28: 'starport',
    44: 'starport_flying',
    37: 'barracks_tech_lab',
    38: 'barracks_reactor',
    39: 'factory_tech_lab',
    40: 'factory_reactor',
    41: 'starport_tech_lab',
    42: 'starport_reactor',
    5: 'tech_lab',
    6: 'reactor',
    45: 'scv',
    268: 'mule',
    48: 'marine',
    51: 'marauder',
    33: 'siege_tank',
    32: 'siege_tank_sieged',
    54: 'medivac',
}

CANONICAL_EQUIVALENTS = {
    'command_center': {18, 36, 132, 134, 130},
    'orbital_command': {132, 134},
    'supply_depot': {19, 47},
    'refinery': {20, 1943},
    'barracks': {21, 46},
    'engineering_bay': {22},
    'factory': {27, 43},
    'starport': {28, 44},
    'barracks_tech_lab': {37},
    'barracks_reactor': {38},
    'factory_tech_lab': {39},
    'factory_reactor': {40},
    'starport_tech_lab': {41},
    'starport_reactor': {42},
    'scv': {45},
    'marine': {48},
    'marauder': {51},
    'siege_tank': {33, 32},
    'medivac': {54},
}

TERRAN_STRUCTURES = frozenset({
    18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30,
    36, 37, 38, 39, 40, 41, 42, 43, 44, 46, 47, 130, 132, 134, 1943,
})
TOWNHALL_TYPES = frozenset({18, 132, 130})
COMBAT_UNIT_TYPES = frozenset({48, 51, 33, 32, 54})
BIO_UNIT_TYPES = frozenset({48, 51})
WORKER_BUILD_ABILITIES = frozenset({318, 319, 320, 321, 322, 328, 329})

BUILD_CATALOG = {
    'command_center': {
        'kind': 'structure', 'ability': 318, 'unit_types': (18,), 'minerals': 400, 'vespene': 0,
        'size': 2.5, 'needs_addon_space': False, 'requires': (),
    },
    'orbital_command': {
        'kind': 'morph', 'ability': 1516, 'producer_types': (18,), 'unit_types': (132,), 'minerals': 150, 'vespene': 0,
        'requires': ('barracks',),
    },
    'supply_depot': {
        'kind': 'structure', 'ability': 319, 'unit_types': (19, 47), 'minerals': 100, 'vespene': 0,
        'size': 1.0, 'needs_addon_space': False, 'requires': (),
    },
    'refinery': {
        'kind': 'geyser', 'ability': 320, 'unit_types': (20, 1943), 'minerals': 75, 'vespene': 0,
        'size': 1.5, 'needs_addon_space': False, 'requires': (),
    },
    'barracks': {
        'kind': 'structure', 'ability': 321, 'unit_types': (21,), 'minerals': 150, 'vespene': 0,
        'size': 1.5, 'needs_addon_space': True, 'requires': ('supply_depot',),
    },
    'engineering_bay': {
        'kind': 'structure', 'ability': 322, 'unit_types': (22,), 'minerals': 125, 'vespene': 0,
        'size': 1.5, 'needs_addon_space': False, 'requires': ('command_center',),
    },
    'factory': {
        'kind': 'structure', 'ability': 328, 'unit_types': (27,), 'minerals': 150, 'vespene': 100,
        'size': 1.5, 'needs_addon_space': True, 'requires': ('barracks',),
    },
    'starport': {
        'kind': 'structure', 'ability': 329, 'unit_types': (28,), 'minerals': 150, 'vespene': 100,
        'size': 1.5, 'needs_addon_space': True, 'requires': ('factory',),
    },
    'barracks_tech_lab': {
        'kind': 'addon', 'ability': 421, 'producer_types': (21,), 'unit_types': (37,), 'minerals': 50, 'vespene': 25,
        'requires': ('barracks',),
    },
    'barracks_reactor': {
        'kind': 'addon', 'ability': 422, 'producer_types': (21,), 'unit_types': (38,), 'minerals': 50, 'vespene': 50,
        'requires': ('barracks',),
    },
    'factory_tech_lab': {
        'kind': 'addon', 'ability': 454, 'producer_types': (27,), 'unit_types': (39,), 'minerals': 50, 'vespene': 25,
        'requires': ('factory',),
    },
    'factory_reactor': {
        'kind': 'addon', 'ability': 455, 'producer_types': (27,), 'unit_types': (40,), 'minerals': 50, 'vespene': 50,
        'requires': ('factory',),
    },
    'starport_tech_lab': {
        'kind': 'addon', 'ability': 487, 'producer_types': (28,), 'unit_types': (41,), 'minerals': 50, 'vespene': 25,
        'requires': ('starport',),
    },
    'starport_reactor': {
        'kind': 'addon', 'ability': 488, 'producer_types': (28,), 'unit_types': (42,), 'minerals': 50, 'vespene': 50,
        'requires': ('starport',),
    },
}

TRAIN_CATALOG = {
    'scv': {
        'ability': 524, 'producer_types': (18, 132, 130), 'unit_types': (45,),
        'minerals': 50, 'vespene': 0, 'supply': 1, 'requires': ('command_center',),
        'addon_required': None, 'reactor_type': None,
    },
    'marine': {
        'ability': 560, 'producer_types': (21,), 'unit_types': (48,),
        'minerals': 50, 'vespene': 0, 'supply': 1, 'requires': ('barracks',),
        'addon_required': None, 'reactor_type': 38,
    },
    'marauder': {
        'ability': 563, 'producer_types': (21,), 'unit_types': (51,),
        'minerals': 100, 'vespene': 25, 'supply': 2, 'requires': ('barracks', 'barracks_tech_lab'),
        'addon_required': 37, 'reactor_type': None,
    },
    'siege_tank': {
        'ability': 591, 'producer_types': (27,), 'unit_types': (33, 32),
        'minerals': 150, 'vespene': 125, 'supply': 3, 'requires': ('factory', 'factory_tech_lab'),
        'addon_required': 39, 'reactor_type': None,
    },
    'medivac': {
        'ability': 620, 'producer_types': (28,), 'unit_types': (54,),
        'minerals': 100, 'vespene': 100, 'supply': 2, 'requires': ('starport',),
        'addon_required': None, 'reactor_type': 42,
    },
}

RESEARCH_CATALOG = {
    'stimpack': {
        'ability': 730, 'upgrade_id': 15, 'producer_types': (37,),
        'minerals': 100, 'vespene': 100, 'requires': ('barracks_tech_lab',),
    },
    'infantry_weapons_1': {
        'ability': 652, 'upgrade_id': 7, 'producer_types': (22,),
        'minerals': 100, 'vespene': 100, 'requires': ('engineering_bay',),
    },
}

ABILITY_CATALOG = {
    'scan': {'ability': 399, 'energy': 50, 'requires': ('orbital_command',)},
    'mule': {'ability': 171, 'energy': 50, 'requires': ('orbital_command',)},
    'stim': {'marine_ability': 380, 'marauder_ability': 253, 'requires_upgrade': 'stimpack'},
}

UPGRADE_NAMES = {spec['upgrade_id']: name for name, spec in RESEARCH_CATALOG.items()}
ORDER_STATUSES = frozenset({'accepted', 'waiting', 'dispatched', 'completed', 'failed', 'rejected', 'deduplicated'})


def unit_name(type_id):
    return UNIT_TYPE_NAMES.get(type_id, f'unit_{type_id}')


def sha256_text(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _valid_point(value):
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and all(type(v) in (int, float) and math.isfinite(v) and -10000 < v < 10000 for v in value)
    )


def _valid_target_location(value):
    if isinstance(value, str) and value in LANDMARKS:
        return True, value
    if _valid_point(value):
        return True, [round(float(value[0]), 2), round(float(value[1]), 2)]
    return False, None


def strip_hidden_reasoning(obj):
    if not isinstance(obj, dict):
        return obj
    return {k: v for k, v in obj.items() if k not in HIDDEN_REASONING_KEYS}


def parse_decision_payload(raw_payload):
    """Parse and sanitize a Commander response payload without requiring or preserving hidden reasoning."""
    if isinstance(raw_payload, str):
        text = raw_payload.strip()
        if text.startswith('```'):
            lines = text.splitlines()
            if len(lines) >= 2 and lines[-1].strip() == '```':
                text = '\n'.join(lines[1:-1]).strip()
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            return None, f'invalid_json: {exc.msg}'
    elif isinstance(raw_payload, dict):
        payload = raw_payload
    else:
        return None, 'response_must_be_json_object'

    if not isinstance(payload, dict):
        return None, 'response_must_be_json_object'

    cleaned = strip_hidden_reasoning(payload)
    extra = set(cleaned) - {'orders', 'rationale'}
    if extra:
        return None, f'unexpected_top_level_fields: {sorted(extra)}'
    orders = cleaned.get('orders')
    if not isinstance(orders, list):
        return None, 'orders_must_be_list'
    rationale = cleaned.get('rationale')
    if rationale is not None:
        if not isinstance(rationale, str):
            return None, 'rationale_must_be_string_or_null'
        rationale = rationale.strip()[:MAX_RATIONALE_LENGTH] or None
    return {'orders': [strip_hidden_reasoning(o) for o in orders], 'rationale': rationale}, None


def validate_order(raw_order):
    """Validate a single Commander order and return (normalized_order, error_reason)."""
    if not isinstance(raw_order, dict):
        return None, 'invalid_order_format'
    order = strip_hidden_reasoning(raw_order)
    order_id = order.get('order_id')
    if not isinstance(order_id, str) or not ORDER_ID_RE.match(order_id):
        return None, 'invalid_order_id'
    kind = order.get('type')
    if not isinstance(kind, str):
        return None, 'unknown_order_type'

    priority = order.get('priority', 50)
    if type(priority) is not int or not 1 <= priority <= 100:
        return None, 'invalid_priority'
    expires = order.get('expires_in_loops', 2688)
    if type(expires) is not int or not 8 <= expires <= MAX_GAME_LOOP:
        return None, 'invalid_expires_in_loops'

    if kind == 'set_economy':
        allowed = {'order_id', 'type', 'target_scvs', 'gas_workers', 'priority'}
        if set(order) - allowed:
            return None, 'unexpected_order_fields'
        target_scvs = order.get('target_scvs')
        gas_workers = order.get('gas_workers', 0)
        if type(target_scvs) is not int or not 0 <= target_scvs <= 100:
            return None, 'invalid_target_scvs'
        if type(gas_workers) is not int or not 0 <= gas_workers <= 12:
            return None, 'invalid_gas_workers'
        return {
            'order_id': order_id, 'type': kind, 'target_scvs': target_scvs,
            'gas_workers': gas_workers, 'priority': order.get('priority', 60),
        }, None

    if kind == 'build':
        allowed = {'order_id', 'type', 'item', 'count', 'target', 'priority', 'expires_in_loops'}
        if set(order) - allowed:
            return None, 'unexpected_order_fields'
        item = order.get('item')
        if item not in BUILD_CATALOG:
            return None, 'unknown_catalog_item'
        count = order.get('count', 1)
        if type(count) is not int or not 1 <= count <= 4:
            return None, 'invalid_count'
        target = order.get('target', 'natural' if item == 'command_center' else 'main')
        ok, norm_target = _valid_target_location(target)
        if not ok:
            return None, 'invalid_target'
        return {
            'order_id': order_id, 'type': kind, 'item': item, 'count': count, 'target': norm_target,
            'priority': order.get('priority', 70), 'expires_in_loops': expires,
        }, None

    if kind == 'train':
        allowed = {'order_id', 'type', 'item', 'count', 'group', 'priority', 'expires_in_loops'}
        if set(order) - allowed:
            return None, 'unexpected_order_fields'
        item = order.get('item')
        if item not in TRAIN_CATALOG:
            return None, 'unknown_catalog_item'
        count = order.get('count', 1)
        if type(count) is not int or not 1 <= count <= 20:
            return None, 'invalid_count'
        group = order.get('group', 'main_army')
        if group not in GROUPS:
            return None, 'invalid_group'
        return {
            'order_id': order_id, 'type': kind, 'item': item, 'count': count, 'group': group,
            'priority': priority, 'expires_in_loops': expires,
        }, None

    if kind == 'research':
        allowed = {'order_id', 'type', 'item', 'priority', 'expires_in_loops'}
        if set(order) - allowed:
            return None, 'unexpected_order_fields'
        item = order.get('item')
        if item not in RESEARCH_CATALOG:
            return None, 'unknown_catalog_item'
        return {
            'order_id': order_id, 'type': kind, 'item': item,
            'priority': order.get('priority', 65), 'expires_in_loops': order.get('expires_in_loops', 4032),
        }, None

    if kind == 'assign_group':
        allowed = {'order_id', 'type', 'group', 'unit_type', 'count', 'from_group', 'priority'}
        if set(order) - allowed:
            return None, 'unexpected_order_fields'
        group = order.get('group')
        unit_type = order.get('unit_type', 'all_combat')
        count = order.get('count', 1)
        from_group = order.get('from_group', 'main_army')
        if group not in GROUPS or from_group not in GROUPS:
            return None, 'invalid_group'
        if unit_type not in ('scv', 'marine', 'marauder', 'siege_tank', 'medivac', 'all_combat'):
            return None, 'unknown_catalog_item'
        if type(count) is not int or not 1 <= count <= 100:
            return None, 'invalid_count'
        return {
            'order_id': order_id, 'type': kind, 'group': group, 'unit_type': unit_type,
            'count': count, 'from_group': from_group, 'priority': priority,
        }, None

    if kind == 'scout':
        allowed = {'order_id', 'type', 'target', 'unit_type', 'group', 'priority'}
        if set(order) - allowed:
            return None, 'unexpected_order_fields'
        ok, norm_target = _valid_target_location(order.get('target'))
        if not ok:
            return None, 'invalid_target'
        unit_type = order.get('unit_type', 'scv')
        group = order.get('group', 'scout')
        if unit_type not in ('scv', 'marine'):
            return None, 'invalid_scout_unit_type'
        if group not in GROUPS:
            return None, 'invalid_group'
        return {
            'order_id': order_id, 'type': kind, 'target': norm_target,
            'unit_type': unit_type, 'group': group, 'priority': priority,
        }, None

    if kind in ('move', 'retreat'):
        allowed = {'order_id', 'type', 'group', 'target', 'priority'}
        if set(order) - allowed:
            return None, 'unexpected_order_fields'
        group = order.get('group', 'main_army')
        if group not in GROUP_SELECTORS:
            return None, 'invalid_group'
        raw_target = order.get('target', 'main' if kind == 'retreat' else None)
        ok, norm_target = _valid_target_location(raw_target)
        if not ok:
            return None, 'invalid_target'
        return {
            'order_id': order_id, 'type': kind, 'group': group, 'target': norm_target, 'priority': priority,
        }, None

    if kind == 'attack':
        allowed = {'order_id', 'type', 'group', 'target', 'target_tag', 'priority'}
        if set(order) - allowed:
            return None, 'unexpected_order_fields'
        group = order.get('group', 'main_army')
        if group not in GROUP_SELECTORS:
            return None, 'invalid_group'
        has_target = 'target' in order and order['target'] is not None
        has_tag = 'target_tag' in order and order['target_tag'] is not None
        if has_target == has_tag:
            return None, 'invalid_target'
        if has_tag:
            tag = order['target_tag']
            if type(tag) is not int or tag <= 0:
                return None, 'invalid_target_tag'
            return {
                'order_id': order_id, 'type': kind, 'group': group, 'target': None, 'target_tag': tag,
                'priority': priority,
            }, None
        ok, norm_target = _valid_target_location(order['target'])
        if not ok:
            return None, 'invalid_target'
        return {
            'order_id': order_id, 'type': kind, 'group': group, 'target': norm_target, 'target_tag': None,
            'priority': priority,
        }, None

    if kind == 'siege':
        allowed = {'order_id', 'type', 'group', 'mode', 'priority'}
        if set(order) - allowed:
            return None, 'unexpected_order_fields'
        group = order.get('group', 'all_army')
        mode = order.get('mode')
        if group not in GROUP_SELECTORS:
            return None, 'invalid_group'
        if mode not in ('siege', 'unsiege'):
            return None, 'invalid_siege_mode'
        return {
            'order_id': order_id, 'type': kind, 'group': group, 'mode': mode, 'priority': priority,
        }, None

    if kind == 'use_ability':
        allowed = {'order_id', 'type', 'ability', 'target', 'group', 'priority'}
        if set(order) - allowed:
            return None, 'unexpected_order_fields'
        ability = order.get('ability')
        if ability not in ABILITY_CATALOG:
            return None, 'unknown_catalog_item'
        if ability == 'scan':
            ok, norm_target = _valid_target_location(order.get('target'))
            if not ok:
                return None, 'invalid_target'
            return {
                'order_id': order_id, 'type': kind, 'ability': ability,
                'target': norm_target, 'group': None, 'priority': priority,
            }, None
        if ability == 'mule':
            ok, norm_target = _valid_target_location(order.get('target', 'main'))
            if not ok:
                return None, 'invalid_target'
            return {
                'order_id': order_id, 'type': kind, 'ability': ability,
                'target': norm_target, 'group': None, 'priority': priority,
            }, None
        group = order.get('group', 'main_army')
        if group not in GROUP_SELECTORS:
            return None, 'invalid_group'
        return {
            'order_id': order_id, 'type': kind, 'ability': ability,
            'target': None, 'group': group, 'priority': priority,
        }, None

    return None, 'unknown_order_type'


def canonical_order_payload(order):
    """Canonical representation of an order excluding order_id for conflict/dedup comparison."""
    payload = {k: v for k, v in order.items() if k != 'order_id'}
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def order_summary(order):
    kind = order['type']
    if kind == 'set_economy':
        return f"set_economy(scvs={order['target_scvs']}, gas={order['gas_workers']})"
    if kind in ('build', 'train'):
        return f"{kind}({order['item']} x{order['count']})"
    if kind == 'research':
        return f"research({order['item']})"
    if kind == 'assign_group':
        return f"assign_group({order['unit_type']} x{order['count']} -> {order['group']})"
    if kind == 'scout':
        return f"scout({order['unit_type']} -> {order['target']})"
    if kind in ('move', 'retreat'):
        return f"{kind}({order['group']} -> {order['target']})"
    if kind == 'attack':
        dest = f"tag:{order['target_tag']}" if order['target_tag'] is not None else order['target']
        return f"attack({order['group']} -> {dest})"
    if kind == 'siege':
        return f"siege({order['group']} -> {order['mode']})"
    if kind == 'use_ability':
        return f"use_ability({order['ability']})"
    return kind


def validate_dataset_row(row):
    """Verify that a dataset JSONL row satisfies the v2 decision contract."""
    required = {
        'schema_version', 'controller_version', 'catalog_version', 'match_id', 'side', 'player_id',
        'round_index', 'round_id', 'game_loop', 'next_decision_game_loop', 'policy',
        'state_before', 'history_before', 'commander_decision', 'execution', 'match_outcome',
    }
    if not isinstance(row, dict) or set(row) != required:
        raise ValueError(f'dataset row keys mismatch: {set(row) ^ required if isinstance(row, dict) else type(row)}')
    if row['schema_version'] != DATASET_ROW_SCHEMA:
        raise ValueError(f"unexpected schema_version: {row['schema_version']}")
    if row['controller_version'] != CONTROLLER_VERSION or row['catalog_version'] != CATALOG_VERSION:
        raise ValueError('controller or catalog version mismatch')
    decision = row['commander_decision']
    if not isinstance(decision, dict) or set(decision) != {'round_status', 'orders', 'rationale'}:
        raise ValueError('dataset commander_decision must contain only round_status, orders, and rationale')
    rationale = decision['rationale']
    if rationale is not None and (not isinstance(rationale, str) or len(rationale) > MAX_RATIONALE_LENGTH):
        raise ValueError('dataset rationale must be null or a bounded string')
    for contact in row['state_before'].get('remembered_contacts', []):
        if 'health' in contact:
            raise ValueError('remembered_contacts must not expose current health')
    eligible = (
        bool(row['state_before'])
        and decision.get('round_status') == 'ok'
        and bool(row['controller_version'])
        and isinstance(row['execution'], dict)
        and row['match_outcome'].get('status') == 'completed'
        and row['match_outcome'].get('outcome') in ('win', 'loss', 'draw')
    )
    if row['match_outcome'].get('dataset_eligible') != eligible:
        raise ValueError(f"dataset_eligible={row['match_outcome'].get('dataset_eligible')} != expected {eligible}")
    return True
