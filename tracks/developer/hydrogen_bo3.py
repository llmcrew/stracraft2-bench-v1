"""Extend the finished seven-bot BO3 with only Hydrogen's seven series."""
from itertools import combinations

from arena.league import canonical
from arena.runner import digest, save, utc
from .bo3 import NEON, TOUR, ENTRANT, PHASE, check_stop, load, nominee, series
from .neon_campaign import shared_lane
from .neon_model import HYDROGEN
from .version_git import write_immutable


def finish(base, root):
    seed = load(TOUR/'roster.json')
    original = load(TOUR/'standings.json')
    spec = load(base/'campaign.json')
    names = [a['name'] for a in spec['authors']] + [ENTRANT]
    board = dict(original['series'])
    if (len(set(names)) != 7 or seed['authors'] != names or seed['campaign'] != spec
            or seed['phase'] != PHASE or seed['wins_required'] != 2 or original['completed'] != 21
            or {frozenset(r['players']) for r in board.values()} != {frozenset(pair) for pair in combinations(names, 2)}
            or len(board) != 21 or any(r['winner'] not in r['players'] for r in board.values())):
        raise RuntimeError('expected the complete frozen seven-author BO3')
    folders = {n: (NEON if n == ENTRANT else base) for n in names}
    folders[HYDROGEN] = root
    sources = {n: nominee(p/f'entrant-{n}', n)[0] for n,p in folders.items()}
    hashes = {n:digest(src) for n,src in sources.items()}
    if seed['hashes'] != {n:hashes[n] for n in names}:
        raise RuntimeError('original BO3 finalists changed')
    folder = root/'bo3'
    folder.mkdir(exist_ok=True)
    write_immutable(folder/'roster.json', canonical(dict(hashes=hashes, base_tour=str(TOUR),
                    base_standings_sha256=digest(canonical(original)), wins_required=2, phase=PHASE)))
    def check():
        check_stop(root, base, folder)
    def publish(row):
        board['-vs-'.join(row['players'])] = row
        save(folder/'standings.json', dict(expected=28, completed=sum(bool(r['winner']) for r in board.values()),
             base_tour=str(TOUR), series_wins={n:sum(r['winner']==n for r in board.values()) for n in folders}, series=board))
    with shared_lane(base, root):
        save(root/'supervisor-state.json', dict(at=utc(), status='playing_bo3', opponents=names))
        for i, n in enumerate(names):
            a,b = (n,HYDROGEN) if i%2 else (HYDROGEN,n)
            publish(series(folder/f'{a}-vs-{b}', a, b, spec, sources, hashes, check, publish))
    if any(not r['winner'] for r in board.values()):
        raise RuntimeError('BO3 has unresolved series; resume this campaign to retry without replaying wins')
