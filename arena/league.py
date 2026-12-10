"""Round robin and fixed selection-panel scoring on frozen bots."""
from hashlib import sha256
from itertools import combinations
import json
import re

OUTCOMES = {'win': 2, 'draw': 1, 'loss': 0}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def schedule(roster, scenarios):
    """Return both starting orders for every pair on every scenario."""
    if len(roster) < 2:
        raise ValueError('need at least two qualified entrants')
    for name, digest in roster.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('expected a named entrant and lowercase SHA-256')
    if not scenarios or len(set(scenarios)) != len(scenarios) or any(not isinstance(s, str) or not s.strip() for s in scenarios):
        raise ValueError('need distinct named scenarios')
    games = []
    for scenario in scenarios:
        for left, right in combinations(sorted(roster), 2):
            for a, b in ((left, right), (right, left)):
                key = json.dumps([scenario, a, roster[a], b, roster[b]], separators=(',', ':')).encode()
                games.append(dict(id=sha256(key).hexdigest(), scenario=scenario, a=a, b=b,
                                  hash_a=roster[a], hash_b=roster[b]))
    return games


def standings(schedule, results):
    """Unplayed/infra-failed fixtures are absent, not draws. No tiers until complete."""
    ids = {g['id'] for g in schedule}
    if len(ids) != len(schedule) or results.keys() - ids:
        raise ValueError('duplicate fixture or outcome outside this schedule')
    rows = {}
    for game in schedule:
        a, b = (rows.setdefault(game[side], dict(wins=0, draws=0, losses=0)) for side in ('a', 'b'))
        if game['id'] not in results:
            continue
        outcome = results[game['id']]
        if outcome == 'draw':
            a['draws'] += 1
            b['draws'] += 1
        elif outcome in ('a', 'b'):
            winner, loser = (a, b) if outcome == 'a' else (b, a)
            winner['wins'] += 1
            loser['losses'] += 1
        else:
            raise ValueError(f'invalid sporting outcome: {outcome!r}')
    for row in rows.values():
        played = row['wins'] + row['draws'] + row['losses']
        points = row['wins'] + row['draws'] / 2
        fraction = points / played if played else None
        row.update(played=played, points=points, score_fraction=fraction, tier=None)
        if len(results) == len(ids):
            row['tier'] = next(label for minimum, label in ((.75, 'S'), (.6, 'A'), (.4, 'B'), (.25, 'C'), (0, 'D')) if fraction >= minimum)
    return dict(sorted(rows.items(), key=lambda item: (-item[1]['points'], item[0])))


def panel_fixtures(panel):
    """Build deterministic paired panel fixtures: opponents x seeds x both confirmed starts."""
    starts = panel.get('starts')
    if not isinstance(starts, list) or len(starts) != 2 or starts[0] == starts[1]:
        raise ValueError('panel needs two distinct confirmed start positions')
    seeds = panel.get('seeds')
    if (not isinstance(seeds, list) or len(seeds) < 2 or len(set(seeds)) != len(seeds)
            or any(type(s) is not int or not 0 <= s < 2**32 for s in seeds)):
        raise ValueError('panel needs at least two distinct uint32 seeds')
    opponents = panel.get('opponents')
    if not isinstance(opponents, list) or len(opponents) < 2:
        raise ValueError('panel needs at least two fixed opponents')
    seen = set()
    for opp in opponents:
        oid, osha = opp.get('id'), opp.get('sha256')
        if (not isinstance(oid, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,47}', oid)
                or oid in seen or not isinstance(osha, str) or not re.fullmatch('[0-9a-f]{64}', osha)):
            raise ValueError(f'invalid or duplicate panel opponent: {opp!r}')
        seen.add(oid)
    if not isinstance(panel.get('map_sha256'), str) or not re.fullmatch('[0-9a-f]{64}', panel['map_sha256']):
        raise ValueError('panel requires lowercase map SHA-256')
    fixtures = []
    for opp in opponents:
        for seed in seeds:
            for start_index in (0, 1):
                candidate_start = starts[start_index]
                opponent_start = starts[1 - start_index]
                spec = dict(
                    panel_id=panel['id'],
                    opponent_id=opp['id'],
                    opponent_style=opp.get('style'),
                    opponent_sha256=opp['sha256'],
                    map=panel['map'],
                    map_sha256=panel['map_sha256'],
                    seed=seed,
                    start_index=start_index,
                    candidate_start=candidate_start,
                    opponent_start=opponent_start,
                    race=panel['race'],
                    step_loops=panel['step_loops'],
                    max_game_loop=panel['max_game_loop'],
                    setup_timeout_seconds=panel['setup_timeout_seconds'],
                    match_timeout_seconds=panel['match_timeout_seconds'],
                    worker_reply_seconds=panel['worker_reply_seconds'],
                )
                fid = f"{opp['id']}-s{seed}-p{start_index}"
                fixtures.append(dict(id=fid, condition_sha256=sha256(canonical(spec)).hexdigest(), **spec))
    return fixtures


def panel_cache_key(candidate_sha256, fixture, environment):
    """Cache key binding candidate hash, opponent hash, map, seed, starts, rules, and runtime lock."""
    if not isinstance(candidate_sha256, str) or not re.fullmatch('[0-9a-f]{64}', candidate_sha256):
        raise ValueError('expected lowercase SHA-256 candidate hash')
    bound = dict(
        candidate_sha256=candidate_sha256,
        opponent_id=fixture['opponent_id'],
        opponent_sha256=fixture['opponent_sha256'],
        map_sha256=fixture['map_sha256'],
        seed=fixture['seed'],
        start_index=fixture['start_index'],
        candidate_start=fixture['candidate_start'],
        opponent_start=fixture['opponent_start'],
        race=fixture['race'],
        step_loops=fixture['step_loops'],
        max_game_loop=fixture['max_game_loop'],
        worker_reply_seconds=fixture['worker_reply_seconds'],
        client=environment['client'],
        python=environment['python'],
        burnysc2=environment['burnysc2'],
        pys2clientprotocol=environment['pys2clientprotocol'],
        worker_image=environment['worker_image'],
    )
    return sha256(canonical(bound)).hexdigest()


def series_summary(fixtures, results):
    """Summarize verified sporting outcomes on a declared panel. Infra failures must be omitted."""
    if not fixtures:
        raise ValueError('panel fixtures cannot be empty')
    ids = [f['id'] for f in fixtures]
    if len(set(ids)) != len(ids) or results.keys() - set(ids):
        raise ValueError('duplicate panel fixture or result outside declared panel')
    wins = draws = losses = technical_losses = half_points = 0
    by_pair = {}
    for f in fixtures:
        pair_key = (f['opponent_id'], f['seed'])
        pair = by_pair.setdefault(pair_key, dict(opponent_id=f['opponent_id'], seed=f['seed'], games=[], half_points=0, complete=True))
        entry = results.get(f['id'])
        if entry is None:
            pair['complete'] = False
            pair['games'].append(dict(fixture_id=f['id'], start_index=f['start_index'], outcome=None, technical_loss=False))
            continue
        outcome = entry['outcome'] if isinstance(entry, dict) else entry
        technical = bool(entry.get('technical_loss')) if isinstance(entry, dict) else False
        if outcome not in OUTCOMES:
            raise ValueError(f'non-sporting or invalid panel outcome: {outcome!r}')
        if technical and outcome != 'loss':
            raise ValueError('technical_loss requires loss outcome')
        pts = OUTCOMES[outcome]
        half_points += pts
        pair['half_points'] += pts
        wins += outcome == 'win'
        draws += outcome == 'draw'
        losses += outcome == 'loss'
        technical_losses += technical
        pair['games'].append(dict(fixture_id=f['id'], start_index=f['start_index'], outcome=outcome,
                                  technical_loss=technical, artifact=entry.get('artifact') if isinstance(entry, dict) else None))
    played = wins + draws + losses
    total = len(fixtures)
    pairs = [dict(opponent_id=p['opponent_id'], seed=p['seed'], points=p['half_points'] / 2,
                  complete=p['complete'], games=p['games']) for p in by_pair.values()]
    return dict(wins=wins, draws=draws, losses=losses, technical_losses=technical_losses,
                played=played, total=total, complete=played == total,
                half_points=half_points, points=half_points / 2,
                score_fraction=(half_points / (2 * total)) if played == total else None,
                pairs=pairs)


def select_champion(champion, challenger, fixtures, series_by_hash):
    """Update champion only on a complete equal series; tie or incomplete series keeps incumbent."""
    if not isinstance(challenger, str) or not re.fullmatch('[0-9a-f]{64}', challenger):
        raise ValueError('expected lowercase SHA-256 challenger hash')
    if champion is not None and (not isinstance(champion, str) or not re.fullmatch('[0-9a-f]{64}', champion)):
        raise ValueError('expected lowercase SHA-256 champion hash or None')
    challenger_summary = series_summary(fixtures, series_by_hash.get(challenger, {}))
    champion_summary = series_summary(fixtures, series_by_hash.get(champion, {})) if champion is not None else None
    if not challenger_summary['complete']:
        return dict(champion=champion, promoted=False, reason='incomplete_series',
                    challenger_summary=challenger_summary, champion_summary=champion_summary)
    if champion is None:
        return dict(champion=challenger, promoted=True, reason='initial_champion',
                    challenger_summary=challenger_summary, champion_summary=None)
    if champion == challenger:
        return dict(champion=champion, promoted=False, reason='already_champion',
                    challenger_summary=challenger_summary, champion_summary=champion_summary)
    if not champion_summary['complete']:
        raise ValueError('incumbent champion lacks a complete comparable series on this panel')
    fixture_keys = [f['condition_sha256'] for f in fixtures]
    if len(fixture_keys) != len(fixtures):
        raise ValueError('invalid fixture condition keys')
    if challenger_summary['half_points'] > champion_summary['half_points']:
        return dict(champion=challenger, promoted=True, reason='higher_panel_score',
                    challenger_summary=challenger_summary, champion_summary=champion_summary)
    reason = 'tie_keeps_champion' if challenger_summary['half_points'] == champion_summary['half_points'] else 'lower_panel_score'
    return dict(champion=champion, promoted=False, reason=reason,
                challenger_summary=challenger_summary, champion_summary=champion_summary)
