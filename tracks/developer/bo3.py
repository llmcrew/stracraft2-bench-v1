"""Queue the seven-author BO3 round robin; resume with python -m tracks.developer.bo3."""
import asyncio
from itertools import combinations
from pathlib import Path
import time

from arena.league import canonical
from arena.runner import ROOT, digest, match, save, utc
from .campaign import ROOT_RUN as BASE
from .ledger import exclusive
from .neon_campaign import shared_lane
from .neon_finals import ENTRANT, fixture_scenario, load, nominee, verified
from .version_git import write_immutable

NEON = ROOT / 'runs/developer-neon-high-03'
TOUR = ROOT / 'runs/developer-seven-bo3'
PHASE = 'developer_bo3'


def check_stop(*roots):
    if any((root/'STOPPED').exists() for root in roots):
        raise RuntimeError('STOPPED: no further BO3 games')


def series(folder, a, b, spec, sources, hashes, check, publish):
    wins = {a: 0, b: 0}
    rows = []
    summary = dict(players=[a, b], wins=wins, games=rows, winner=None)
    leg = retries = stalls = 0
    while max(wins.values()) < 2:
        check()
        first, second = (a, b) if leg % 2 == 0 else (b, a)
        seed = spec['seeds'][leg % len(spec['seeds'])]
        conditions = dict(spec, seeds=[seed])
        dest = folder / f'game-{leg+1:02}-try-{retries+1:02}'
        is_new = not dest.exists()
        if is_new:
            folder.mkdir(parents=True, exist_ok=True)
            asyncio.run(match(dest, source=sources[first], opponent_source=sources[second],
                              player_names=(first, second), scenario=fixture_scenario(conditions, second),
                              metadata=dict(phase=PHASE, a_sha256=hashes[first], b_sha256=hashes[second])))
        if not (dest/'result.json').is_file():
            raise RuntimeError(f'interrupted game requires inspection: {dest}')
        result = load(dest/'result.json')
        if result.get('match_id') != dest.name:
            raise RuntimeError(f'mismatched result: {dest}')
        status = result['status']
        winner = None
        if status == 'arena_error':
            retries += 1   # Same seed and sides on infrastructure retry.
        else:
            result = verified(dest, first, second, hashes, conditions, PHASE)
            if status == 'completed' and result['outcome'] != 'draw':
                winner = first if result['outcome'] == 'win' else second
                wins[winner] += 1
            leg += 1
            retries = 0
        rows.append(dict(artifact=dest.name, first=first, second=second, seed=seed, status=status,
                         outcome=result['outcome'], winner=winner, reason=result.get('reason'),
                         replay_sha256=result.get('replay_sha256')))
        if winner and wins[winner] == 2:
            summary['winner'] = winner
        if is_new:
            stalls = 0 if winner else stalls + 1
            publish(summary)
            if stalls >= 6 or (status == 'arena_error' and retries >= 2):
                break  # Leave this pair unresolved rather than block the other pairs indefinitely.
    return summary


def run(base=BASE, neon=NEON, tour=TOUR):
    def state(status, **details):
        save(tour/'supervisor-state.json', dict(status=status, at=utc(), **details))
    def check():
        check_stop(base, neon, tour)
    with exclusive(tour):
        try:
            check()
            spec = load(base/'campaign.json')
            supplement = load(neon/'campaign.json')
            if dict(spec, authors=supplement['authors']) != supplement or [a['name'] for a in supplement['authors']] != [ENTRANT]:
                raise RuntimeError('Neon campaign does not match frozen base schedule')
            names = [a['name'] for a in spec['authors']] + [ENTRANT]
            if len(names) != 7 or len(set(names)) != 7 or any(Path(n).name != n or n in ('', '.', '..') for n in names):
                raise RuntimeError('expected seven distinct entrant names')
            folders = {n: (neon if n == ENTRANT else base)/f'entrant-{n}' for n in names}
            waiting = None
            while missing := [n for n in names if not (folders[n]/'final.json').is_file()]:
                if missing != waiting:
                    state('waiting_for_nominees', missing=missing, expected_series=21)
                    print('Waiting for final snapshots:', ', '.join(missing), flush=True)
                    waiting = missing
                time.sleep(10)
                check()
            sources = {n: nominee(folders[n], n)[0] for n in names}
            hashes = {n: digest(sources[n]) for n in names}
            write_immutable(tour/'roster.json', canonical(dict(authors=names, hashes=hashes, campaign=spec,
                            neon_root=str(neon), wins_required=2, phase=PHASE)))
            with shared_lane(base, tour):
                check()
                state('playing', expected_series=21)
                board = {}
                def publish(row):
                    board['-vs-'.join(row['players'])] = row
                    save(tour/'standings.json', dict(expected=21, completed=sum(bool(x['winner']) for x in board.values()),
                         series_wins={n: sum(x['winner'] == n for x in board.values()) for n in names}, series=board))
                for i, j in combinations(range(7), 2):
                    # Three opening spawns on each side per entrant across six series.
                    a, b = (names[i], names[j]) if j-i <= 3 else (names[j], names[i])
                    publish(series(tour/f'{a}-vs-{b}', a, b, spec, sources, hashes, check, publish))
                unresolved = [key for key, row in board.items() if not row['winner']]
                state('paused' if unresolved else 'complete', unresolved=unresolved)
        except Exception as exc:
            state('paused', reason=f'{type(exc).__name__}: {exc}')
            raise


if __name__ == '__main__':
    run()
