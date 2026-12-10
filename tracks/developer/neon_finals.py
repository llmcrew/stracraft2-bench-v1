"""Add Neon's frozen mirrored finals without replaying or writing the six-author campaign."""
import asyncio
from itertools import combinations
import json
from pathlib import Path
import time

from arena.league import canonical
from arena.runner import digest, match, save, utc
from .version_git import HASH, write_immutable

ENTRANT = 'gemini-4-neon-high'


def load(path):
    return json.loads(path.read_bytes())


def stopped(base_root, root):
    if any((folder / 'STOPPED').exists() for folder in (base_root, root)):
        raise RuntimeError('STOPPED: no supplemental final launched')


def nominee(folder, name):
    final = load(folder / 'final.json')
    sha = final.get('hash')
    if final.get('author') != name or not isinstance(sha, str) or not HASH.fullmatch(sha):
        raise RuntimeError(f'invalid final nominee: {folder}')
    if final.get('source') != f'snapshots/{sha}/bot.py':
        raise RuntimeError(f'invalid nominee snapshot path: {folder}')
    path = folder / final['source']
    if not path.resolve().is_relative_to(folder.resolve()):
        raise RuntimeError(f'nominee snapshot escapes entrant: {folder}')
    source = path.read_bytes()
    if digest(source) != sha:
        raise RuntimeError(f'final nominee hash mismatch: {folder}')
    return source, final


def ready(base_root):
    path = base_root / 'campaign.json'
    if not path.is_file():
        return None
    spec = load(path)
    names = [author['name'] for author in spec['authors']]
    if (len(names) != 6 or len(set(names)) != 6 or ENTRANT in names
            or any(Path(name).name != name or '/' in name or '\\' in name for name in names)):
        raise RuntimeError('expected six distinct original authors')
    standings = base_root / 'finals/standings.json'
    if not standings.is_file() or any(not (base_root / f'entrant-{n}/final.json').is_file() for n in names):
        return None
    board = load(standings)
    if not board.get('complete'):
        return None
    if board.get('played') != 30 or board.get('expected') != 30 or len(board.get('matches', [])) != 30:
        raise RuntimeError('invalid complete original standings')
    return spec, board


def fixture_scenario(spec, second):
    return dict(spec['scenario'], participant_start=0, seed=spec['seeds'][0],
                opponent=second, race='Terran vs Terran')


def verified(directory, first, second, hashes, spec, phase):
    """Only persisted results bound to live workers and replay evidence can be attributed."""
    result = load(directory / 'result.json')
    if result.get('match_id') != directory.name:
        raise RuntimeError(f'result match ID mismatch: {directory}')
    status = result.get('status')
    if status == 'arena_error' or result.get('finalization_error') or result.get('replay_error'):
        raise RuntimeError(f'infrastructure failure: {directory}: {result.get("reason")}')
    if status not in ('completed', 'participant_error') or result.get('outcome') not in ('win', 'draw', 'loss'):
        raise RuntimeError(f'invalid final result: {directory}')
    manifest = load(directory / 'manifest.json')
    metadata = dict(phase=phase, a_sha256=hashes[first], b_sha256=hashes[second])
    if (manifest.get('match_id') != directory.name or manifest.get('source_sha256') != hashes[first]
            or manifest.get('opponent_source_sha256') != hashes[second]
            or manifest.get('development') != metadata
            or manifest.get('scenario') != fixture_scenario(spec, second)
            or manifest.get('environment') != spec['environment']
            or manifest.get('player_names') != [first, second]):
        raise RuntimeError(f'unverified final sources/conditions: {directory}')
    if status == 'participant_error':
        side = result.get('technical_side')
        if side not in ('a', 'b') or result['outcome'] != ('loss' if side == 'a' else 'win'):
            raise RuntimeError(f'invalid technical result: {directory}')
    replay = result.get('replay')
    if replay:
        path = directory / replay
        if not path.resolve().is_relative_to(directory.resolve()) or not path.is_file():
            raise RuntimeError(f'missing/corrupt final replay: {directory}')
        data = path.read_bytes()
        if not data.startswith(b'MPQ') or digest(data) != result.get('replay_sha256'):
            raise RuntimeError(f'missing/corrupt final replay: {directory}')
    elif status == 'completed' or result.get('game_loop') is not None:
        raise RuntimeError(f'missing final replay: {directory}')
    if status == 'completed':
        if type(result.get('game_loop')) is not int or result['game_loop'] <= 0 or result.get('technical_side'):
            raise RuntimeError(f'invalid sporting final result: {directory}')
        ids, starts = manifest.get('player_ids', []), manifest.get('starts', [])
        positions = manifest.get('position_player_ids')
        expected_starts = spec['scenario']['starts']
        if (len(ids) != 2 or sorted(ids) != [1, 2] or sorted(starts) != sorted(expected_starts)
                or positions != [ids[starts.index(start)] for start in expected_starts]
                or manifest.get('participant_start') != 0):
            raise RuntimeError(f'unverified final spawns: {directory}')
        expected_players = [dict(side=side, player_id=pid, player_name=name)
                            for side, pid, name in zip('ab', positions, (first, second))]
        if (manifest.get('named_players') != expected_players or result.get('replay_names_verified') is not True
                or result.get('replay_players') != expected_players):
            raise RuntimeError(f'unverified final player names: {directory}')
        events = [json.loads(line) for line in (directory / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
        terminal = [row for row in events if row.get('event') == 'match_finished']
        fields = ('match_id', 'status', 'outcome', 'game_loop', 'replay', 'replay_sha256')
        if len(terminal) != 1 or any(terminal[0].get(key) != result.get(key) for key in fields):
            raise RuntimeError(f'unverified terminal final result: {directory}')
        workers = {row['side']: row for row in events if row.get('event') == 'worker_loaded'}
        for side, name, pid, start in zip('ab', (first, second), positions, expected_starts):
            worker = workers.get(side, {})
            if (worker.get('sha256'), worker.get('player_id'), worker.get('start')) != (hashes[name], pid, start):
                raise RuntimeError(f'unverified live final worker: {directory}, {side}')
    return result


def row_for(a, b, side, fixture, result):
    outcome = result['outcome'] if not side else {'win': 'loss', 'loss': 'win', 'draw': 'draw'}[result['outcome']]
    return dict(a=a, b=b, fixture=fixture, status=result['status'], outcome_a=outcome, replay=result.get('replay'))


def score(points, row):
    if row['status'] == 'completed':
        points[row['a']] += {'win': 1, 'draw': 0.5, 'loss': 0}[row['outcome_a']]
        points[row['b']] += {'win': 0, 'draw': 0.5, 'loss': 1}[row['outcome_a']]


def finish(base_root: Path, root: Path):
    """Caller holds exclusive(root); wait unlocked, then own the base SC2 lane for all 12 fixtures.

    Infrastructure failures pause this call. Resume reuses verified successes and allocates a
    fresh attempt only for an explicitly persisted arena_error; incomplete artifacts need inspection.
    """
    from .neon_campaign import shared_lane

    base_root, root = Path(base_root).resolve(), Path(root).resolve()
    if root.is_relative_to(base_root) or base_root.is_relative_to(root):
        raise ValueError('supplemental and base campaigns must have separate roots')
    directory = root / 'finals'
    directory.mkdir(parents=True, exist_ok=True)
    try:
        while True:
            stopped(base_root, root)
            if ready(base_root) is not None:
                break
            time.sleep(5)
        with shared_lane(base_root, root):
            base = ready(base_root)
            if base is None:
                raise RuntimeError('original finals changed while waiting for the lane')
            spec, board = base
            supplemental = load(root / 'campaign.json')
            if {k: v for k, v in supplemental.items() if k != 'authors'} != {k: v for k, v in spec.items() if k != 'authors'}:
                raise RuntimeError('supplemental conditions differ from frozen base campaign')
            if [a['name'] for a in supplemental['authors']] != [ENTRANT]:
                raise RuntimeError('supplemental finals require only the Neon entrant')
            names = [a['name'] for a in spec['authors']]
            sources, nominees = {}, {}
            for name in names + [ENTRANT]:
                folder = (root if name == ENTRANT else base_root) / f'entrant-{name}'
                sources[name], nominees[name] = nominee(folder, name)
            hashes = {name: digest(source) for name, source in sources.items()}
            original_rows, original_points, evidence = [], dict.fromkeys(names, 0), {}
            for a, b in combinations(names, 2):
                for side in range(2):
                    fixture = f'{a}-vs-{b}-{side}'
                    first, second = (a, b) if not side else (b, a)
                    artifact = base_root / 'finals' / fixture
                    result = verified(artifact, first, second, hashes, spec, 'campaign_final')
                    row = row_for(a, b, side, fixture, result)
                    original_rows.append(row)
                    score(original_points, row)
                    evidence[fixture] = dict(result_sha256=digest((artifact / 'result.json').read_bytes()),
                                             manifest_sha256=digest((artifact / 'manifest.json').read_bytes()),
                                             replay_sha256=result.get('replay_sha256'))
            if board['matches'] != original_rows or board['points'] != original_points:
                raise RuntimeError('original standings disagree with verified sporting results')
            frozen = dict(base_root=str(base_root), campaign=spec, base_standings=board, base_evidence=evidence,
                          nominees=nominees, hashes=hashes)
            write_immutable(directory / 'frozen.json', canonical(frozen))
            points = dict(original_points, **{ENTRANT: 0})
            rows = []

            def publish():
                save(directory / 'standings.json', dict(played=30 + len(rows), expected=42, points=points,
                     matches=original_rows + rows, base_points=original_points, base_matches=original_rows,
                     additional_played=len(rows), additional_expected=12,
                     leaders=[n for n in points if points[n] == max(points.values())], complete=len(rows) == 12))

            publish()
            for name in names:
                for side in range(2):
                    stopped(base_root, root)
                    fixture = f'{ENTRANT}-vs-{name}-{side}'
                    folder = directory / fixture
                    folder.mkdir(exist_ok=True)
                    first, second = (ENTRANT, name) if not side else (name, ENTRANT)
                    attempts = sorted(path for path in folder.iterdir() if path.name != 'verified.json')
                    result, dest = None, None
                    for index, attempt in enumerate(attempts, 1):
                        if attempt.name != f'attempt-{index:03d}' or not (attempt / 'result.json').is_file():
                            raise RuntimeError(f'interrupted final attempt needs inspection: {attempt}')
                        previous = load(attempt / 'result.json')
                        if previous.get('match_id') != attempt.name:
                            raise RuntimeError(f'result match ID mismatch: {attempt}')
                        if previous.get('status') == 'arena_error':
                            if result is not None:
                                raise RuntimeError(f'attempt after resolved fixture: {attempt}')
                            continue
                        if result is not None:
                            raise RuntimeError(f'multiple resolved attempts: {folder}')
                        result = verified(attempt, first, second, hashes, spec, 'neon_supplement_final')
                        dest = attempt
                    if result is None:
                        stopped(base_root, root)
                        dest = folder / f'attempt-{len(attempts) + 1:03d}'
                        asyncio.run(match(dest, source=sources[first], opponent_source=sources[second],
                            scenario=fixture_scenario(spec, second), player_names=(first, second),
                            metadata=dict(phase='neon_supplement_final', a_sha256=hashes[first], b_sha256=hashes[second])))
                        result = verified(dest, first, second, hashes, spec, 'neon_supplement_final')
                    assert dest is not None
                    row = row_for(ENTRANT, name, side, fixture, result)
                    row.update(artifact=str(dest.relative_to(directory)).replace('\\', '/'),
                               source_sha256=hashes[first], opponent_source_sha256=hashes[second],
                               result_sha256=digest((dest / 'result.json').read_bytes()),
                               manifest_sha256=digest((dest / 'manifest.json').read_bytes()),
                               replay_sha256=result.get('replay_sha256'))
                    write_immutable(folder / 'verified.json', canonical(row))
                    rows.append(row)
                    score(points, row)
                    publish()
            stopped(base_root, root)
            (directory / 'paused.json').unlink(missing_ok=True)
    except Exception as exc:
        save(directory / 'paused.json', dict(at=utc(), reason=f'{type(exc).__name__}: {exc}'))
        raise
