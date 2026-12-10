"""Operator commands for a Developer v2 repeat, optionally with a blinded control series."""
import argparse
import asyncio
import json
import math
import re
import uuid
import sys
from pathlib import Path

from arena.league import canonical, schedule, series_summary, standings
from arena.runner import ROOT, digest, log, match, save, settings, utc
from .ledger import LIMITS, PROTOCOL_VERSION, Ledger, exclusive
from .panel import load_panel, nominated_hashes, scan_candidate_series, scenario_identity
from .pi_session import PI_VERSION, PiModel, check
from .pilot import check_dry_run, develop, load, select
from .training_opponents import catalog as training_catalog, validate_pool

REGISTRY = ROOT / 'configs/developer-league.json'
CALIBRATION = ROOT / 'runs/developer-pilot-403997ebef51'
TIERS = {'S': .75, 'A': .6, 'B': .4, 'C': .25, 'D': 0}


def _reference_source(reference):
    rel = Path(reference['path'])
    path = (ROOT / rel).resolve()
    if rel.is_absolute() or not path.is_relative_to(ROOT):
        raise ValueError('reference_opponent path must be relative to the repository')
    source = path.read_bytes()
    if digest(source) != reference['sha256']:
        raise RuntimeError(f'reference_opponent SHA-256 mismatch: {rel}')
    return source


def registry(path=REGISTRY, setup=None):
    data = load(path)
    if setup is not None:
        if not isinstance(setup, dict) or 'entrants' not in setup or set(setup) - {'entrants', 'training_opponents', 'iteration_limit'}:
            raise ValueError('Настройки повтора: допустимы entrants, training_opponents и iteration_limit')
        slots = [e['name'] for e in data['entrants']]
        if (not isinstance(setup['entrants'], list)
                or [e.get('name') for e in setup['entrants'] if isinstance(e, dict)] != slots
                or len(setup['entrants']) != len(slots)):
            raise ValueError('Состав и порядок слотов должны совпадать с реестром турнира')
        data.update(setup)
    if data.get('protocol_version') != PROTOCOL_VERSION:
        raise ValueError(f'registry must declare protocol_version {PROTOCOL_VERSION}')
    if data['pi_version'] != PI_VERSION or data['tiers'] != TIERS:
        raise ValueError('registry must use the pinned Pi and official tier thresholds')
    entrants = {}
    for e in data['entrants']:
        if (not isinstance(e, dict) or set(e) != {'name', 'model', 'thinking'}
                or not all(isinstance(v, str) for v in e.values())
                or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,47}', e['name'])
                or not re.fullmatch(r'[a-zA-Z0-9_.-]+/[a-zA-Z0-9][a-zA-Z0-9_./:-]*', e['model'])
                or e['thinking'] not in ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max') or e['name'] in entrants):
            raise ValueError(f'invalid or duplicate entrant: {e!r}')
        entrants[e['name']] = e
    base, lock, _, _ = settings()
    panel_rel = data.get('panel')
    if not isinstance(panel_rel, str) or not panel_rel.strip():
        raise ValueError('registry must reference a frozen selection panel config')
    panel_bundle = load_panel(ROOT / panel_rel)
    panel_seeds = set(panel_bundle['config']['seeds'])
    if base['seed'] in panel_seeds:
        raise ValueError('selection panel seeds must be disjoint from training seed')
    scenarios = {}
    for s in data['scenarios']:
        if (set(s) - {'id', 'seed', 'map', 'map_source', 'map_sha256', 'starts'}
                or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', s['id']) or s['id'] == base['id'] or s['id'] in scenarios
                or type(s['seed']) is not int or not 0 <= s['seed'] < 2**32):
            raise ValueError(f'invalid or duplicate league scenario: {s!r}')
        if s['seed'] in panel_seeds or s['seed'] == base['seed']:
            raise ValueError('held-out league scenario seed must be disjoint from training and selection panel seeds')
        if set(s) & {'map', 'map_source', 'map_sha256', 'starts'} and not {'map', 'map_source', 'map_sha256', 'starts'} <= set(s):
            raise ValueError('custom league map needs path, URL, hash, and both starts')
        scenario = base | s | {'participant_start': 0, 'opponent': 'frozen_league_bot'}
        if len(scenario['starts']) != 2 or scenario['starts'][0] == scenario['starts'][1]:
            raise ValueError('league needs two distinct positions')
        settings(scenario)
        scenarios[s['id']] = scenario
    budget = data['development_budget_usd_per_entrant']
    if budget is not None and (type(budget) not in (float, int) or not math.isfinite(budget) or budget <= 0):
        raise ValueError('development budget must be positive or null')
    if len(entrants) < 2 or not scenarios or type(data['training_cycles']) is not int or not 1 <= data['training_cycles'] <= LIMITS['changes']:
        raise ValueError(f"need two registry entries, at least one league scenario and 1–{LIMITS['changes']} development cycles")
    limit = data.get('iteration_limit', data['training_cycles'])
    if type(limit) is not int or not 0 <= limit <= LIMITS['changes']:
        raise ValueError(f"Лимит итераций должен быть целым числом от 0 до {LIMITS['changes']}")
    if 'training_opponents' in data:
        pool = data['training_opponents']
        if not isinstance(pool, list) or not 1 <= len(pool) <= limit + 1:
            raise ValueError(f"Выберите от 1 до {limit + 1} тренировочных соперников")
        if not all(isinstance(key, str) for key in pool) or len(set(pool)) != len(pool):
            raise ValueError('Список тренировочных соперников должен содержать уникальные ID')
        validate_pool(pool)
    if 'reference_opponent' in data:
        reference = data['reference_opponent']
        if (not isinstance(reference, dict) or set(reference) != {'id', 'path', 'sha256'}
                or any(not isinstance(value, str) or not value.strip() for value in reference.values())
                or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', reference['id'])
                or reference['id'] in entrants or not re.fullmatch('[0-9a-f]{64}', reference['sha256'])):
            raise ValueError('reference_opponent must declare a distinct id, repository path, and SHA-256')
        _reference_source(reference)
        if len(entrants) != 2 or len(scenarios) != 2 or len({s['seed'] for s in scenarios.values()}) != 2:
            raise ValueError('the blinded final requires two entrants and two distinct held-out seeds')
    panel_lock = dict(
        id=panel_bundle['config']['id'],
        path=panel_rel,
        signature=panel_bundle['signature'],
        nomination=panel_bundle['config'].get('nomination', 'all_admitted'),
        seeds=panel_bundle['config']['seeds'],
        starts=panel_bundle['config']['starts'],
        opponents=panel_bundle['config']['opponents'],
    )
    return dict(
        protocol_version=PROTOCOL_VERSION,
        registry=data,
        entrants=entrants,
        panel=panel_lock,
        scenarios=scenarios,
        environment=lock,
        limits=LIMITS,
        training=base,
        harness='Pi',
        rules={p.name: digest(p.read_bytes()) for p in (Path(__file__).with_name('protocol.md'), Path(__file__).with_name('bot.py'))},
    )


def repeat(root, config):
    p = root / 'league-lock.json'
    if p.exists():
        locked = load(p)
        if locked.get('experiment', {}).get('protocol_version') != PROTOCOL_VERSION:
            raise RuntimeError('refusing to mix protocol v1 repeat directory with Developer v2; use a new repeat directory')
        if locked['experiment'] != config:
            raise RuntimeError('experiment differs from repeat lock; use a new repeat directory')
    else:
        if any(root.glob('entrant-*')) or (root / 'developer-state.json').exists():
            raise RuntimeError('repeat requires a new directory, not an existing development')
        root.mkdir(parents=True, exist_ok=True)
        save(p, dict(protocol_version=PROTOCOL_VERSION, repeat_id=root.name, created_at=utc(), experiment=config))


def roster_for(root, config, panel_bundle=None):
    panel_bundle = panel_bundle or load_panel(ROOT / config['panel']['path'])
    if panel_bundle['signature'] != config['panel']['signature']:
        raise RuntimeError('panel configuration changed from repeat lock')
    roster, provenance, did_not_qualify = {}, {}, {}
    for name, entry in config['entrants'].items():
        path = root / f'entrant-{name}'
        if not (path / 'developer-state.json').is_file():
            raise RuntimeError(f'entrant {name} has no start; finish each planned development before freeze')
        ledger = Ledger(path)
        if ledger.protocol_version != PROTOCOL_VERSION:
            raise RuntimeError(f'entrant {name} uses protocol v{ledger.protocol_version}; refusing to assign champion retroactively')
        if ledger.state.get('mode') == 'offline_snapshot_audit' or ledger.state.get('non_rating'):
            raise RuntimeError(f'entrant {name} is an offline audit workspace, not a clean Pi entrant')
        sessions = [e for e in ledger.state['events'] if e['event'] == 'session_created']
        if len(sessions) != 1 or sessions[0]['model'] != entry or sessions[0].get('harness_version') != PI_VERSION:
            raise RuntimeError(f'entrant {name} is not a matching clean Pi development')
        if ledger.state['stop'] is None or ledger.state['pending']:
            raise RuntimeError(f'entrant {name} is unfinished; finish or stop development before freezing the roster')

        nom_hashes, scope = nominated_hashes(ledger.state, panel_bundle['config'].get('nomination', 'all_admitted'))
        if nom_hashes:
            bound = ledger.state.get('panel')
            if not bound or bound.get('panel_signature') != panel_bundle['signature']:
                raise RuntimeError(f'entrant {name} selection panel not bound to repeat panel; run select before freeze')
            for h in nom_hashes:
                s_sum = series_summary(panel_bundle['fixtures'], scan_candidate_series(path, h, panel_bundle))
                if not s_sum['complete']:
                    raise RuntimeError(f'entrant {name} snapshot {h} has incomplete selection series ({s_sum["played"]}/{s_sum["total"]})')
            sha = ledger.champion
            if not sha:
                raise RuntimeError(f'entrant {name} has admitted snapshots but no panel-selected champion; run select before freeze')
            ledger.read(sha)
            if ledger.state['snapshots'][sha].get('admitted') is not True:
                raise RuntimeError(f'entrant {name} champion {sha} was not admitted')
            win_record = next((r for r in reversed(ledger.state.get('champion_history', []))
                               if r.get('promoted') and r.get('champion') == sha and r.get('challenger_complete')), None)
            if not win_record:
                raise RuntimeError(f'entrant {name} champion {sha} lacks verified promotion provenance')
            roster[name] = sha
            provenance[name] = dict(
                v0=ledger.v0,
                working_candidate=ledger.working_candidate,
                champion=sha,
                selection_scope=scope,
                promoted_at=win_record['at'],
                promotion_reason=win_record['reason'],
                panel_id=win_record['panel_id'],
                panel_points=win_record['challenger_points'],
                previous_champion=win_record['previous_champion'],
                previous_points=win_record['incumbent_points'],
                panel_artifact=f'entrant-{name}/panel.json',
                state_artifact=f'entrant-{name}/developer-state.json',
            )
        else:
            if ledger.champion is not None:
                raise RuntimeError(f'entrant {name} has champion without admitted snapshots')
            did_not_qualify[name] = ledger.state['stop']
    return roster, provenance, did_not_qualify


def _entrant_player_names(entries):
    names = {slot: entry['model'].rsplit('/', 1)[-1] for slot, entry in entries.items()}
    repeated = {name for name in names.values() if list(names.values()).count(name) > 1}
    for slot, entry in entries.items():
        if names[slot] in repeated:
            names[slot] += f" ({entry['thinking']})"
    repeated = {name for name in names.values() if list(names.values()).count(name) > 1}
    return {slot: f'{name} [{slot}]' if name in repeated else name for slot, name in names.items()}


def _final_schedule(roster, config):
    scenarios = config['scenarios']
    games = schedule(roster, list(scenarios)) if len(roster) >= 2 else []
    player_names = _entrant_player_names({name: config['entrants'][name] for name in roster})
    if 'reference_opponent' not in config['registry']:
        return dict(games=games, player_names=player_names)
    reference = config['registry']['reference_opponent']
    ref_id, ref_sha = reference['id'], reference['sha256']
    player_names[ref_id] = reference.get('label') or ref_id
    controls = []
    for scenario in scenarios.values():
        for name, sha in sorted(roster.items()):
            for start, sides in enumerate(((name, sha, ref_id, ref_sha), (ref_id, ref_sha, name, sha))):
                a, hash_a, b, hash_b = sides
                key = [reference, scenario_identity(scenario), *sides]
                controls.append(dict(id=digest(canonical(key)), scenario=scenario['id'],
                                     a=a, hash_a=hash_a, b=b, hash_b=hash_b, start_index=start))
    return dict(games=games, reference_opponent=reference, reference_games=controls, player_names=player_names)


def _check_final_schedule(frozen, config):
    if 'reference_games' in frozen or 'reference_opponent' in frozen or 'reference_opponent' in config['registry']:
        expected = _final_schedule(frozen['roster'], config)
        if any(frozen.get(key) != expected.get(key) for key in ('games', 'reference_opponent', 'reference_games')):
            raise RuntimeError('blinded final schedule differs from the locked conditions')


def freeze(root, config, panel_bundle=None):
    path = root / 'schedule.json'
    if path.exists():
        existing = load(path)
        if existing.get('protocol_version') != PROTOCOL_VERSION:
            raise RuntimeError('existing schedule.json is not Developer v2')
        _check_final_schedule(existing, config)
        return existing
    roster, provenance, nq = roster_for(root, config, panel_bundle=panel_bundle)
    frozen = dict(
        protocol_version=PROTOCOL_VERSION,
        frozen_at=utc(),
        panel_id=config['panel']['id'],
        panel_signature=config['panel']['signature'],
        roster=roster,
        champion_provenance=provenance,
        did_not_qualify=nq,
        **_final_schedule(roster, config),
        tiers=TIERS,
    )
    save(path, frozen)
    return frozen


def verified(directory, fixture, scenario, *, reference_id=None, recover=False):
    result = load(directory / 'result.json')
    if result['status'] == 'arena_error':
        return None, None
    manifest = load(directory / 'manifest.json')
    if (manifest['development'] != fixture or result['match_id'] != directory.name or manifest['match_id'] != directory.name
            or manifest['source_sha256'] != fixture['hash_a'] or manifest['opponent_source_sha256'] != fixture['hash_b']
            or scenario_identity(manifest['scenario']) != scenario_identity(scenario)
            or manifest['trusted_opponent_sha256'] is not None
            or manifest['position_player_ids'] != [manifest['player_ids'][manifest['starts'].index(x)] for x in scenario['starts']]):
        raise RuntimeError(f'fixture hash or position mismatch: {directory}')
    events = tuple(map(json.loads, (directory / 'events.jsonl').read_text(encoding='utf-8').splitlines()))
    workers = {r['side']: r for r in events if r['event'] == 'worker_loaded'}
    technical = result.get('technical_side')
    for i, side in enumerate('ab'):
        if technical and side not in workers:
            if result['game_loop'] is not None or i < 'ab'.index(technical):
                raise RuntimeError(f'missing live worker evidence: {directory}, side {side}')
            continue
        row = workers[side]
        if (row['sha256'], row['start'], row['player_id']) != (fixture[f'hash_{side}'], scenario['starts'][i], manifest['position_player_ids'][i]):
            raise RuntimeError(f'worker assignment mismatch: {directory}, side {side}')
    replay = result['replay']
    if replay and digest((directory / replay).read_bytes()) != result['replay_sha256']:
        raise RuntimeError(f'fixture replay corrupt: {directory}')
    if result['status'] == 'completed':
        if not replay and not result.get('replay_error'):
            if recover and not any(e['event'] == 'match_finished' for e in events):
                return None, None
            raise RuntimeError(f'fixture replay missing: {directory}')
    elif result['status'] != 'participant_error' or (technical, result['outcome']) not in (('a', 'loss'), ('b', 'win')):
        raise RuntimeError(f'bad sporting result: {directory}')
    if reference_id is not None and technical and fixture[technical] == reference_id:
        return None, technical
    return {'win': 'a', 'loss': 'b', 'draw': 'draw'}[result['outcome']], technical


def _scored(games, results):
    scores, technical = {}, {}
    for game_id, result in results.items():
        if result['outcome']:
            scores[game_id] = result['outcome']
            if side := result['technical_side']:
                name = result['fixture'][side]
                technical[name] = technical.get(name, 0) + 1
    ranking = standings(games, scores)
    for name, row in ranking.items():
        row['technical_losses'] = technical.get(name, 0)
    return ranking, bool(games) and len(scores) == len(games)


def _write_standing(root, frozen, results, references):
    ranking, complete = _scored(frozen['games'], results)
    report = dict(
        protocol_version=frozen.get('protocol_version', PROTOCOL_VERSION),
        standings=ranking,
        champion_provenance=frozen.get('champion_provenance', {}),
        fixtures=results,
        complete=complete,
        did_not_qualify=frozen['did_not_qualify'],
    )
    non_rating = bool(frozen.get('non_rating'))
    if 'reference_opponent' in frozen:
        control, control_complete = _scored(frozen['reference_games'], references)
        control.pop(frozen['reference_opponent']['id'], None)
        for row in control.values():
            row['tier'] = None
        complete = complete and control_complete
        non_rating |= not complete
        report.update(
            complete=complete,
            head_to_head_complete=report['complete'],
            reference_complete=control_complete,
            reference_opponent=frozen['reference_opponent'],
            reference_standings=control,
            reference_fixtures=references,
        )
    if frozen['games'] or 'reference_opponent' in frozen:
        report['non_rating'] = non_rating
    if non_rating:
        for row in ranking.values():
            row['tier'] = None
    save(root / 'standing.json', report)


def play_schedule(root, frozen, scenarios, read_source):
    results, references = {}, {}
    reference = frozen.get('reference_opponent')
    reference_source = None
    player_names = frozen.get('player_names')
    if player_names is None:
        lock_path = root / 'league-lock.json'
        entries = load(lock_path).get('experiment', {}).get('entrants', {}) if lock_path.is_file() else {}
        player_names = _entrant_player_names(entries)
        if reference:
            player_names[reference['id']] = reference.get('label') or reference['id']
    for games, records, opponent in ((frozen['games'], results, None),
                                     (frozen.get('reference_games', []), references, reference)):
        reference_id = opponent['id'] if opponent else None
        for g in games:
            out = root / 'fixtures' / g['id']
            out.mkdir(parents=True, exist_ok=True)
            scenario = scenarios[g['scenario']]
            if opponent:
                scenario = scenario | {'opponent': reference_id}
            previous = sorted(out.glob('*/result.json'), key=lambda p: load(p)['finished_at'])
            for path in previous:
                score, side = verified(path.parent, g, scenario, reference_id=reference_id, recover=reference is not None)
                if score:
                    directory = path.parent
                    break
            else:
                directory = out / ('match-' + uuid.uuid4().hex[:12])
                if opponent and reference_source is None:
                    reference_source = _reference_source(opponent)
                a, b = (reference_source if g[side] == reference_id else read_source(g[side], g[f'hash_{side}'])
                        for side in 'ab')
                if [digest(a), digest(b)] != [g['hash_a'], g['hash_b']]:
                    raise RuntimeError('snapshot changed after freeze')
                log(out / 'attempts.jsonl', 'fixture_reserved', fixture=g, attempt=directory.name)
                asyncio.run(match(directory, source=a, opponent_source=b, scenario=scenario, metadata=g,
                                  player_names=tuple(player_names.get(g[side]) or f'Bot-{g[f"hash_{side}"][:12]}'
                                                     for side in 'ab')))
                score, side = verified(directory, g, scenario, reference_id=reference_id)
            res_json = load(directory / 'result.json')
            records[g['id']] = dict(
                fixture=g,
                artifact=directory.relative_to(root).as_posix(),
                outcome=score,
                status=res_json['status'],
                technical_side=side,
                replay=res_json.get('replay'),
                replay_error=res_json.get('replay_error'),
            )
            _write_standing(root, frozen, results, references)
    if not results and not references:
        _write_standing(root, frozen, results, references)


def smoke(root):
    # Trusted directional probes, not participant submissions or league results.
    s, _, _, _ = settings()
    s = s | {'id': 'trusted-league-smoke', 'opponent': 'frozen_league_bot'}
    root.mkdir(parents=True)
    sources = {
        'calibration-a': b'class BotAI:\n def on_step(self,o):\n  return []\n',
        'calibration-b': b'''class BotAI:
 def on_step(self,o):
  tags = [u['tag'] for u in o['units'] if u['alliance']=='Self' and u['type']==45]
  enemies = [u for u in o['units'] if u['alliance']=='Enemy']
  if not tags: return []
  if enemies:
   enemy = min(enemies, key=lambda u: (u['type'] != 45, u['health'], u['tag']))
   return [dict(ability=3674, units=tags, target=enemy['tag'])]
  if o['game_loop']==0:
   return [dict(ability=3674, units=tags, point=next(p for p in o['starts'] if p != o['start']))]
  return []
''',
    }
    roster = {n: digest(v) for n, v in sources.items()}
    for name, body in sources.items():
        (root / f'{name}.py').write_bytes(body)
    frozen = dict(protocol_version=PROTOCOL_VERSION, frozen_at=utc(), roster=roster,
                  champion_provenance={}, did_not_qualify={}, games=schedule(roster, [s['id']]),
                  tiers=TIERS, non_rating=True)
    save(root / 'schedule.json', frozen)
    play_schedule(root, frozen, {s['id']: s}, lambda name, _: sources[name])
    if not load(root / 'standing.json')['complete']:
        raise RuntimeError('trusted two-bot smoke failed')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('command', choices=['check', 'develop', 'select', 'freeze', 'play', 'smoke'])
    p.add_argument('repeat', type=Path, nargs='?')
    p.add_argument('--registry', type=Path, default=REGISTRY)
    p.add_argument('--setup-json', type=json.loads, help='per-repeat author models, efforts and training opponents')
    p.add_argument('--entrant')
    p.add_argument('--calibration', type=Path, default=CALIBRATION)
    p.add_argument('--authorize-spend', action='store_true')
    p.add_argument('--skip-panel', action='store_true', help='defer panel evaluation during develop; run select before freeze')
    p.add_argument('--reason', help='explicit operator reason for stopping one entrant development')
    args = p.parse_args()
    if args.command == 'check':
        config = registry(args.registry, args.setup_json)
        results = [check(e) for e in config['entrants'].values() if not args.entrant or e['name'] == args.entrant]
        print(json.dumps(dict(protocol_version=PROTOCOL_VERSION, pi_version=PI_VERSION,
                              panel_id=config['panel']['id'],
                              budget=config['registry']['development_budget_usd_per_entrant'], results=results)))
        return int(not results or not all(e['ready'] for e in results))
    if args.repeat is None:
        p.error('repeat directory required')
    if args.command == 'smoke':
        smoke(args.repeat)
        return 0
    config = registry(args.registry, args.setup_json)
    panel_bundle = load_panel(ROOT / config['panel']['path'])
    if args.command == 'develop':
        if args.entrant not in config['entrants']:
            p.error('develop requires --entrant from registry')
        budget = config['registry']['development_budget_usd_per_entrant']
        if not args.authorize_spend:
            p.error('development needs explicit --authorize-spend')
        try:
            check_dry_run(args.calibration)
        except (OSError, ValueError, RuntimeError) as exc:
            raise ValueError(f'Не пройдена калибровка арены в {args.calibration}: {exc}. '
                             'Это существующая калибровка, не папка нового повтора.') from exc
        if 'training_opponents' in config['registry']:
            opponents = {o['id']: o for o in training_catalog()}
            for key in config['registry']['training_opponents']:
                if key not in opponents or not opponents[key]['ready']:
                    reason = opponents.get(key, {}).get('reason', 'нет в каталоге')
                    raise ValueError(f'Соперник {key} недоступен: {reason}')
    with exclusive(args.repeat):
        repeat(args.repeat, config)
        if args.command == 'develop':
            if (args.repeat / 'schedule.json').exists():
                raise RuntimeError('development closed: league schedule already frozen')
            path = args.repeat / f'entrant-{args.entrant}'
            with exclusive(path):
                ledger = Ledger(path)
                develop(ledger, config['registry']['training_cycles'],
                        model_factory=lambda store: PiModel(store, config['entrants'][args.entrant], budget),
                        calibration=args.calibration, training_scenario=config['training'],
                        training_opponents=config['registry'].get('training_opponents'),
                        iteration_limit=config['registry'].get('iteration_limit'),
                        panel=panel_bundle, run_panel=not args.skip_panel)
        elif args.command == 'select':
            if (args.repeat / 'schedule.json').exists():
                raise RuntimeError('selection closed: league schedule already frozen')
            targets = [args.entrant] if args.entrant else [n for n in config['entrants']
                                                           if (args.repeat / f'entrant-{n}/developer-state.json').is_file()]
            if not targets or any(t not in config['entrants'] for t in targets):
                p.error('select requires started registered entrant(s)')
            out = {}
            for name in targets:
                path = args.repeat / f'entrant-{name}'
                with exclusive(path):
                    ledger = Ledger(path)
                    summary = select(ledger, panel_bundle=panel_bundle)
                    out[name] = dict(v0=ledger.v0, working_candidate=ledger.working_candidate,
                                     champion=ledger.champion, selection_scope=summary['selection_scope'])
            print(json.dumps(out))
        elif args.command == 'freeze':
            if args.entrant:
                if args.entrant not in config['entrants'] or not args.reason or (args.repeat / 'schedule.json').exists():
                    p.error('per-entrant freeze needs a registered entrant, --reason, and an unfrozen roster')
                path = args.repeat / f'entrant-{args.entrant}'
                if not (path / 'developer-state.json').is_file():
                    raise RuntimeError('cannot stop a development that did not start')
                with exclusive(path):
                    ledger = Ledger(path)
                    if not any(e['event'] == 'session_created' for e in ledger.state['events']):
                        raise RuntimeError('cannot stop a nonexistent Pi session')
                    if ledger.state['stop'] is None:
                        ledger.stop_run(args.reason)
                    print(json.dumps(dict(entrant=args.entrant, v0=ledger.v0,
                                          working_candidate=ledger.working_candidate,
                                          champion=ledger.champion, stop=ledger.state['stop'])))
            else:
                print(json.dumps(freeze(args.repeat, config, panel_bundle=panel_bundle)))
        else:
            frozen = load(args.repeat / 'schedule.json')
            if frozen.get('non_rating'):
                raise RuntimeError('calibration games are not a ranked league')
            if frozen.get('protocol_version') != PROTOCOL_VERSION:
                raise RuntimeError('refusing to play non-v2 league schedule')
            _check_final_schedule(frozen, config)
            play_schedule(args.repeat, frozen, config['scenarios'],
                          lambda name, sha: Ledger(args.repeat / f'entrant-{name}').read(sha))
            return int(not load(args.repeat / 'standing.json')['complete'])
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
