"""Judge-owned diagnostics, parent-child comparison, and paired selection panel."""
import asyncio
from collections import OrderedDict
import difflib
import json
import re
import uuid
from pathlib import Path

from sc2.ids.ability_id import AbilityId

from arena.league import canonical, panel_cache_key, panel_fixtures, select_champion, series_summary
from arena.runner import LOCK, ROOT, digest, log, match, save, settings

PANEL_CONFIG = ROOT / 'configs/developer-panel.json'
QUARANTINED_RAIDER = '4bf0b18543deb8104e0bc02f91045903a6265fb51c27474551cee83939f3b978'
ABILITY_NAMES = {a.value: a.name for a in AbilityId if a.value}
SCENARIO_TECH_KEYS = ('id', 'race', 'map', 'map_sha256', 'seed', 'starts', 'participant_start',
                      'opponent', 'step_loops', 'max_game_loop', 'worker_reply_seconds')


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def scenario_identity(s):
    return {k: s.get(k) for k in SCENARIO_TECH_KEYS}


def diff_stats(old_bytes, new_bytes, parent=None):
    old_lines = old_bytes.decode('utf-8').splitlines(True) if old_bytes else []
    new_lines = new_bytes.decode('utf-8').splitlines(True)
    text = ''.join(difflib.unified_diff(old_lines, new_lines, fromfile=parent or '(empty)', tofile='candidate'))
    added = sum(1 for line in text.splitlines() if line.startswith('+') and not line.startswith('+++'))
    removed = sum(1 for line in text.splitlines() if line.startswith('-') and not line.startswith('---'))
    if not parent:
        scope = 'initial'
        ratio = 1.0
    else:
        matcher = difflib.SequenceMatcher(None, old_lines, new_lines)
        unchanged = sum(block.size for block in matcher.get_matching_blocks())
        denom = max(len(old_lines), len(new_lines), 1)
        ratio = round(1.0 - (unchanged / denom), 4)
        scope = 'full_rewrite' if (ratio >= 0.5 or (added + removed >= 80 and ratio >= 0.35)) else 'patch'
    return text, dict(added_lines=added, removed_lines=removed, old_line_count=len(old_lines),
                      new_line_count=len(new_lines), changed_ratio=ratio, scope=scope)


def analyze_match(match_dir, result):
    """Compute whole-match mechanics and intrinsic milestones without external version data."""
    match_dir = Path(match_dir) if match_dir else None
    samples = result.get('samples') or []
    action_batches = []
    if match_dir and (match_dir / 'manifest.json').is_file():
        player = load_json(match_dir / 'manifest.json').get('participant_id')
        player_log = match_dir / f'player-{player}.jsonl'
        if player_log.is_file():
            action_batches = [json.loads(line) for line in player_log.read_text(encoding='utf-8').splitlines()
                              if line.strip() and json.loads(line).get('event') == 'actions']

    by_ability = OrderedDict()
    total_cmds = accepted_cmds = rejected_cmds = 0
    highlight_indices = set()
    seen_abilities = set()
    seen_rejections = set()

    for idx, batch in enumerate(action_batches):
        loop = batch['game_loop']
        cmds = batch.get('commands', [])
        codes = batch.get('results', [])
        for i, cmd in enumerate(cmds):
            aid = cmd['ability']
            ok = (codes[i] == 1) if i < len(codes) else False
            total_cmds += 1
            if ok:
                accepted_cmds += 1
            else:
                rejected_cmds += 1
            rec = by_ability.setdefault(aid, dict(
                ability=aid,
                name=ABILITY_NAMES.get(aid, f'ABILITY_{aid}'),
                total=0,
                accepted=0,
                rejected=0,
                first_loop=loop,
                last_loop=loop,
                first_accepted_loop=None,
            ))
            rec['total'] += 1
            rec['last_loop'] = loop
            if ok:
                rec['accepted'] += 1
                if rec['first_accepted_loop'] is None:
                    rec['first_accepted_loop'] = loop
            else:
                rec['rejected'] += 1
            if aid not in seen_abilities:
                seen_abilities.add(aid)
                highlight_indices.add(idx)
            if not ok and aid not in seen_rejections:
                seen_rejections.add(aid)
                highlight_indices.add(idx)

    total_batches = len(action_batches)
    for idx in range(min(20, total_batches)):
        highlight_indices.add(idx)
    for idx in range(max(0, total_batches - 20), total_batches):
        highlight_indices.add(idx)
    excerpt = [action_batches[i] for i in sorted(highlight_indices)]

    init_cap = samples[0]['food_cap'] if samples else 15
    init_structures = samples[0]['structures'] if samples else 1
    init_workers = samples[0]['food_workers'] if samples else None
    first_supply_loop = next((s['game_loop'] for s in samples if s['food_cap'] > init_cap), None)
    first_structure_loop = next((s['game_loop'] for s in samples if s['structures'] > init_structures), None)
    first_army_loop = next((s['game_loop'] for s in samples if s['food_army'] > 0), None)
    sample_2m = next((s for s in samples if s['game_loop'] >= 2688), None)
    idle_samples = 0
    for cur, nxt in zip(samples, samples[1:]):
        if cur['minerals'] >= 200 and cur['food_used'] < cur['food_cap'] and nxt['food_army'] <= cur['food_army']:
            idle_samples += 1
    supply_blocked = sum(1 for s in samples if s['food_used'] >= s['food_cap'] and s['food_cap'] < 200)

    milestones = dict(
        first_supply_expansion_loop=first_supply_loop,
        first_new_structure_loop=first_structure_loop,
        first_army_loop=first_army_loop,
        peak_food_army=max((s['food_army'] for s in samples), default=0),
        initial_workers=init_workers,
        peak_workers=max((s['food_workers'] for s in samples), default=None),
        min_workers=min((s['food_workers'] for s in samples), default=None),
        workers_at_2688=sample_2m['food_workers'] if sample_2m else None,
        workers_at_2688_loop=sample_2m['game_loop'] if sample_2m else None,
        final_workers=samples[-1]['food_workers'] if samples else None,
        production_idle_samples=idle_samples,
        supply_blocked_samples=supply_blocked,
        max_unspent_minerals=max((s['minerals'] for s in samples), default=None),
    )

    depot_rec = by_ability.get(319)
    rax_rec = by_ability.get(321)
    unit_abilities = [by_ability[a] for a in sorted(by_ability) if a in (560, 561, 562, 563, 591, 593, 620, 622)]
    mechanics = dict(
        admitted=result['status'] == 'completed',
        program_fault=result['status'] == 'participant_error',
        arena_fault=result['status'] == 'arena_error',
        supply_chain=dict(
            depot_ordered=depot_rec is not None,
            depot_accepted=bool(depot_rec and depot_rec['accepted'] > 0),
            supply_expanded_at_loop=first_supply_loop,
        ),
        army_chain=dict(
            barracks_ordered=rax_rec is not None,
            barracks_accepted=bool(rax_rec and rax_rec['accepted'] > 0),
            unit_train_ordered=bool(unit_abilities),
            unit_train_accepted=any(r['accepted'] > 0 for r in unit_abilities),
            first_army_at_loop=first_army_loop,
        ),
    )
    commands = dict(
        total_action_batches=total_batches,
        total_commands=total_cmds,
        accepted_commands=accepted_cmds,
        rejected_commands=rejected_cmds,
        commands_omitted_from_totals=0,
        by_ability=[by_ability[k] for k in sorted(by_ability)],
    )
    return dict(mechanics=mechanics, commands=commands, milestones=milestones, action_log_excerpt=excerpt)


def same_match_conditions(manifest_a, manifest_b):
    if not manifest_a or not manifest_b:
        return False
    return (scenario_identity(manifest_a.get('scenario', {})) == scenario_identity(manifest_b.get('scenario', {}))
            and manifest_a.get('participant_start') == manifest_b.get('participant_start')
            and manifest_a.get('trusted_opponent_sha256') == manifest_b.get('trusted_opponent_sha256')
            and manifest_a.get('opponent_source_sha256') == manifest_b.get('opponent_source_sha256'))


def compare_parent_child(parent_row, child_row, parent_manifest=None, child_manifest=None, snap_stats=None):
    """Compare strictly parent vs child on identical match conditions."""
    scope = (snap_stats or {}).get('scope', 'patch')
    attribution = 'whole_version' if scope == 'full_rewrite' else 'patch_delta'
    if not parent_row or parent_row.get('status') == 'arena_error' or child_row.get('status') == 'arena_error':
        return dict(comparable=False, reason='missing_completed_parent_or_child_match',
                    scope=scope, attribution=attribution, observable_effect=False, changes={})
    if parent_manifest is not None or child_manifest is not None:
        if not same_match_conditions(parent_manifest, child_manifest):
            return dict(comparable=False, reason='different_match_conditions',
                        scope=scope, attribution=attribution, observable_effect=False, changes={})
    pm = (parent_row.get('diagnostics') or {}).get('milestones') or {}
    cm = (child_row.get('diagnostics') or {}).get('milestones') or {}
    tracked = ('first_army_loop', 'production_idle_samples', 'workers_at_2688',
               'final_workers', 'peak_food_army', 'supply_blocked_samples')
    changes = {}
    for key in tracked:
        before, after = pm.get(key), cm.get(key)
        if before != after:
            changes[key] = dict(parent=before, child=after)
    if parent_row.get('outcome') != child_row.get('outcome'):
        changes['outcome'] = dict(parent=parent_row.get('outcome'), child=child_row.get('outcome'))
    if parent_row.get('status') != child_row.get('status'):
        changes['status'] = dict(parent=parent_row.get('status'), child=child_row.get('status'))
    return dict(
        comparable=True,
        parent_hash=parent_row['hash'],
        parent_match_id=parent_row['match_id'],
        child_hash=child_row['hash'],
        child_match_id=child_row['match_id'],
        scope=scope,
        attribution=attribution,
        observable_effect=bool(changes),
        changes=changes,
    )


def load_panel(path=PANEL_CONFIG):
    data = load_json(path)
    if data.get('protocol_version') != 2:
        raise ValueError('selection panel config requires protocol_version 2')
    nomination = data.get('nomination', 'all_admitted')
    if nomination not in ('all_admitted', 'v0_and_final_working') and not (
        isinstance(nomination, list) and nomination and all(type(i) is int and 0 <= i <= 10 for i in nomination)
    ):
        raise ValueError(f'unsupported nomination policy: {nomination!r}')
    _, lock, _, _ = settings(dict(
        map=data['map'],
        map_sha256=data['map_sha256'],
    ))
    opponent_sources = {}
    for opp in data['opponents']:
        raw = (ROOT / opp['path']).read_bytes()
        if digest(raw) != opp['sha256']:
            raise RuntimeError(f"panel opponent SHA-256 mismatch for {opp['id']}: {opp['path']}")
        opponent_sources[opp['id']] = raw
    fixtures = panel_fixtures(data)
    signature = digest(canonical(dict(config={k: v for k, v in data.items() if k != 'declared_at_utc'},
                                      fixtures=[f['condition_sha256'] for f in fixtures])))
    return dict(config=data, signature=signature, fixtures=fixtures,
                opponent_sources=opponent_sources, environment=lock)


def nominated_hashes(state, nomination='all_admitted'):
    """Return admitted snapshot hashes eligible for panel evaluation in chronological admission order."""
    ordered = []
    seen = set()
    for m in state.get('matches', []):
        if m.get('phase') == 'training' and m.get('status') == 'completed':
            sha = m['hash']
            snap = state['snapshots'].get(sha, {})
            if snap.get('admitted') is not False and sha not in seen:
                seen.add(sha)
                ordered.append(sha)
    for sha, snap in state.get('snapshots', {}).items():
        if snap.get('admitted') is True and sha not in seen:
            seen.add(sha)
            ordered.append(sha)
    if nomination == 'all_admitted':
        return ordered, 'all_admitted'
    if nomination == 'v0_and_final_working':
        chosen = []
        if state.get('v0') in seen:
            chosen.append(state['v0'])
        wc = state.get('working_candidate')
        if wc in seen and wc not in chosen:
            chosen.append(wc)
        elif ordered and ordered[-1] not in chosen:
            chosen.append(ordered[-1])
        return chosen, 'nominated_subset'
    slots = set(nomination)
    chosen = []
    for sha in ordered:
        attempt = state['snapshots'][sha].get('attempt') or 0
        if attempt in slots:
            chosen.append(sha)
    return chosen, 'nominated_subset'


def fixture_scenario(fixture):
    return dict(
        id=f"{fixture['panel_id']}--{fixture['id']}",
        race=fixture['race'],
        map=fixture['map'],
        map_sha256=fixture['map_sha256'],
        seed=fixture['seed'],
        starts=[fixture['candidate_start'], fixture['opponent_start']],
        participant_start=0,
        opponent=f"panel:{fixture['opponent_id']}",
        step_loops=fixture['step_loops'],
        max_game_loop=fixture['max_game_loop'],
        setup_timeout_seconds=fixture['setup_timeout_seconds'],
        match_timeout_seconds=fixture['match_timeout_seconds'],
        worker_reply_seconds=fixture['worker_reply_seconds'],
    )


def verify_panel_match(directory, candidate_sha, fixture, environment):
    """Verify a panel match artifact against all conditions; return None on infra error or condition mismatch."""
    directory = Path(directory)
    result_path = directory / 'result.json'
    manifest_path = directory / 'manifest.json'
    events_path = directory / 'events.jsonl'
    if not result_path.is_file() or not manifest_path.is_file() or not events_path.is_file():
        return None
    result = load_json(result_path)
    if result.get('status') == 'arena_error':
        return None
    manifest = load_json(manifest_path)
    want_scenario = fixture_scenario(fixture)
    env = manifest.get('environment') or {}
    if (result.get('match_id') != directory.name or manifest.get('match_id') != directory.name
            or manifest.get('source_sha256') != candidate_sha
            or manifest.get('opponent_source_sha256') != fixture['opponent_sha256']
            or manifest.get('trusted_opponent_sha256') is not None
            or scenario_identity(manifest.get('scenario', {})) != scenario_identity(want_scenario)
            or env.get('client') != environment['client']
            or env.get('python') != environment['python']
            or env.get('burnysc2') != environment['burnysc2']
            or env.get('pys2clientprotocol') != environment['pys2clientprotocol']
            or env.get('worker_image') != environment['worker_image']):
        return None
    if ('position_player_ids' not in manifest or 'player_ids' not in manifest or 'starts' not in manifest
            or manifest['position_player_ids'] != [manifest['player_ids'][manifest['starts'].index(x)] for x in want_scenario['starts']]):
        return None
    workers = {r['side']: r for r in map(json.loads, events_path.read_text(encoding='utf-8').splitlines())
               if r.get('event') == 'worker_loaded'}
    technical = result.get('technical_side')
    if result['status'] == 'participant_error' and technical == 'b':
        raise RuntimeError(f'frozen panel opponent failed during match: {directory}')
    for idx, (side, expected_sha, expected_start) in enumerate((
        ('a', candidate_sha, fixture['candidate_start']),
        ('b', fixture['opponent_sha256'], fixture['opponent_start']),
    )):
        if technical == 'a' and side not in workers and result.get('game_loop') is None:
            continue
        if side not in workers:
            raise RuntimeError(f'missing live worker evidence in panel match: {directory}, side {side}')
        row = workers[side]
        if (row['sha256'], row['start'], row['player_id']) != (expected_sha, expected_start, manifest['position_player_ids'][idx]):
            return None
    replay = result.get('replay')
    if replay:
        replay_file = directory / replay
        if not replay_file.is_file() or digest(replay_file.read_bytes()) != result.get('replay_sha256'):
            raise RuntimeError(f'panel replay corrupt: {directory}')
    elif result['status'] == 'completed' and not result.get('replay_error'):
        raise RuntimeError(f'panel replay missing without replay_error: {directory}')
    if result['status'] == 'completed':
        if result.get('outcome') not in ('win', 'loss', 'draw'):
            raise RuntimeError(f'invalid completed panel outcome: {directory}')
        technical_loss = False
    elif result['status'] == 'participant_error' and technical == 'a' and result.get('outcome') == 'loss':
        technical_loss = True
    else:
        raise RuntimeError(f'invalid sporting status in panel match: {directory}')
    key = panel_cache_key(candidate_sha, fixture, environment)
    return dict(
        fixture_id=fixture['id'],
        cache_key=key,
        match_id=directory.name,
        status=result['status'],
        outcome=result['outcome'],
        technical_loss=technical_loss,
        game_loop=result.get('game_loop'),
        replay=replay,
        replay_sha256=result.get('replay_sha256'),
        replay_error=result.get('replay_error'),
        finished_at=result.get('finished_at'),
    )


def developer_player_name(ledger, source_sha):
    model = next((e['model'] for e in reversed(getattr(ledger, 'state', {}).get('events', []))
                  if e.get('event') == 'session_created'), {})
    selector = model.get('model') or model.get('selector')
    return selector.split('/', 1)[-1] if selector else f'Bot-{source_sha[:12]}'


def default_panel_runner(directory, candidate_bytes, opponent_bytes, scenario, metadata):
    if metadata['opponent_sha256'] == QUARANTINED_RAIDER:
        raise RuntimeError('raider_pressure в карантине: новая панель требует проверенной замены')
    return asyncio.run(match(directory, source=candidate_bytes, opponent_source=opponent_bytes,
                             scenario=scenario, metadata=metadata, player_names=metadata['player_names']))


def scan_candidate_series(root, candidate_sha, panel_bundle):
    """Scan verified cached panel fixtures on disk for a single candidate hash."""
    root = Path(root)
    verified = OrderedDict()
    for f in panel_bundle['fixtures']:
        slot = root / 'panel' / candidate_sha / f['id']
        if not slot.is_dir():
            continue
        candidates = sorted(slot.glob('*/result.json'), key=lambda p: (load_json(p).get('finished_at') or '', p.parent.name))
        for res_path in candidates:
            rec = verify_panel_match(res_path.parent, candidate_sha, f, panel_bundle['environment'])
            if rec is not None:
                rec['artifact'] = res_path.parent.relative_to(root).as_posix()
                verified[f['id']] = rec
                break
    return verified


def write_panel_summary(ledger, panel_bundle, selection_scope='all_admitted'):
    series_by_hash = {}
    candidates_out = []
    nominated, derived_scope = nominated_hashes(ledger.state, panel_bundle['config'].get('nomination', 'all_admitted'))
    scope = selection_scope if selection_scope != 'all_admitted' else derived_scope
    tracked = list(OrderedDict.fromkeys([*nominated, *(h['candidate'] for h in ledger.state.get('champion_history', []))]))
    for sha in tracked:
        verified = scan_candidate_series(ledger.root, sha, panel_bundle)
        series_by_hash[sha] = verified
        summary = series_summary(panel_bundle['fixtures'], verified)
        candidates_out.append(dict(
            hash=sha,
            attempt=ledger.state['snapshots'].get(sha, {}).get('attempt'),
            kind=ledger.state['snapshots'].get(sha, {}).get('kind'),
            **summary,
            fixtures=verified,
        ))
    payload = dict(
        protocol_version=2,
        panel_id=panel_bundle['config']['id'],
        panel_signature=panel_bundle['signature'],
        selection_scope=scope,
        selection_label='лучший среди допущенных снимков' if scope == 'all_admitted' else 'лучший среди номинированных',
        v0=ledger.state.get('v0'),
        working_candidate=ledger.state.get('working_candidate'),
        champion=ledger.state.get('champion'),
        champion_history=ledger.state.get('champion_history', []),
        fixtures=panel_bundle['fixtures'],
        candidates=candidates_out,
    )
    save(ledger.root / 'panel.json', payload)
    return payload, series_by_hash


def evaluate_candidate(ledger, candidate_sha, panel_bundle=None, runner_fn=None, max_fixtures=None, selection_scope='all_admitted'):
    """Evaluate one admitted snapshot on the paired panel, reusing cached matches across all conditions."""
    if ledger.protocol_version != 2:
        raise ValueError('historical protocol v1 run cannot be evaluated for v2 championship retroactively')
    if candidate_sha not in ledger.state['snapshots']:
        raise ValueError(f'unknown snapshot hash: {candidate_sha}')
    snap = ledger.state['snapshots'][candidate_sha]
    if snap.get('admitted') is not True:
        raise ValueError('only snapshots admitted after a completed training match can be qualified for champion')
    panel_bundle = panel_bundle or load_panel()
    runner_fn = runner_fn or default_panel_runner
    ledger.bind_panel(panel_bundle, selection_scope=selection_scope)
    candidate_bytes = ledger.read(candidate_sha)

    fixtures = panel_bundle['fixtures']
    limit = len(fixtures) if max_fixtures is None else min(max_fixtures, len(fixtures))
    cache_hits = played_new = unresolved_infra = 0

    for f in fixtures[:limit]:
        slot = ledger.root / 'panel' / candidate_sha / f['id']
        slot.mkdir(parents=True, exist_ok=True)
        existing = scan_candidate_series(ledger.root, candidate_sha, dict(panel_bundle, fixtures=[f]))
        if f['id'] in existing:
            cache_hits += 1
            continue
        opp_bytes = panel_bundle['opponent_sources'][f['opponent_id']]
        if digest(opp_bytes) != f['opponent_sha256']:
            raise RuntimeError(f"panel opponent changed after lock: {f['opponent_id']}")
        scenario = fixture_scenario(f)
        key = panel_cache_key(candidate_sha, f, panel_bundle['environment'])
        verified = None
        for retry_idx in range(2):
            attempt_dir = slot / f'match-{uuid.uuid4().hex[:12]}'
            meta = dict(phase='panel', panel_id=f['panel_id'], fixture_id=f['id'], cache_key=key,
                        candidate_sha256=candidate_sha, opponent_id=f['opponent_id'],
                        opponent_sha256=f['opponent_sha256'], seed=f['seed'], start_index=f['start_index'],
                        attempt=retry_idx + 1,
                        player_names=[developer_player_name(ledger, candidate_sha), f['opponent_id']])
            log(slot / 'attempts.jsonl', 'panel_fixture_reserved', **meta, match_id=attempt_dir.name)
            played_new += 1
            runner_fn(attempt_dir, candidate_bytes, opp_bytes, scenario, meta)
            verified = verify_panel_match(attempt_dir, candidate_sha, f, panel_bundle['environment'])
            if verified is not None:
                break
        if verified is None:
            unresolved_infra += 1
            break

    series_by_hash = {}
    if ledger.champion and ledger.champion != candidate_sha:
        series_by_hash[ledger.champion] = scan_candidate_series(ledger.root, ledger.champion, panel_bundle)
    series_by_hash[candidate_sha] = scan_candidate_series(ledger.root, candidate_sha, panel_bundle)
    decision = ledger.record_panel_evaluation(candidate_sha, panel_bundle, series_by_hash,
                                              cache_hits=cache_hits, played_new=played_new)
    write_panel_summary(ledger, panel_bundle, selection_scope=selection_scope)
    if unresolved_infra:
        raise RuntimeError(f'arena error during selection panel for {candidate_sha}; series incomplete, champion unchanged')
    return decision


def evaluate_nominated(ledger, panel_bundle=None, runner_fn=None):
    """Evaluate all nominated admitted snapshots in chronological admission order without LLM calls."""
    if ledger.protocol_version != 2:
        raise ValueError('historical protocol v1 run cannot be evaluated for v2 championship retroactively')
    panel_bundle = panel_bundle or load_panel()
    hashes, scope = nominated_hashes(ledger.state, panel_bundle['config'].get('nomination', 'all_admitted'))
    ledger.bind_panel(panel_bundle, selection_scope=scope)
    decisions = []
    for sha in hashes:
        decisions.append(evaluate_candidate(ledger, sha, panel_bundle=panel_bundle,
                                            runner_fn=runner_fn, selection_scope=scope))
    summary, _ = write_panel_summary(ledger, panel_bundle, selection_scope=scope)
    return summary, decisions
