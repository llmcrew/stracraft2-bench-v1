"""Unify the two frozen leagues and play only the missing cross-league BO3s."""
from itertools import combinations, product

from arena.league import canonical
from arena.runner import ROOT, digest, save, utc
from .anymodel_campaign import RUN as TRIO, GIGA_RUN
from .bo3 import BASE, NEON, TOUR, PHASE, check_stop, load, nominee, series, verified
from .ledger import exclusive
from .neon_campaign import shared_lane
from .version_git import write_immutable

HYDROGEN = ROOT/'runs/developer-hydrogen-high'
OUT = ROOT/'runs/developer-all-bo3'


def check_series(folder, row, hashes, spec):
    a,b = row['players']
    score = {a:0,b:0}
    leg = attempt = 0
    for game in row['games']:
        if max(score.values()) == 2:
            raise ValueError(f'extra games after winner: {folder}')
        first,second = (b,a) if leg % 2 else (a,b)
        seed = spec['seeds'][leg % len(spec['seeds'])]
        dest = folder/f'game-{leg+1:02}-try-{attempt+1:02}'
        result = load(dest/'result.json')
        winner = None
        if result['status'] == 'arena_error':
            attempt += 1
        else:
            result = verified(dest,first,second,hashes,dict(spec,seeds=[seed]),PHASE)
            if result['status']=='completed' and result['outcome']!='draw':
                winner = first if result['outcome']=='win' else second
                score[winner] += 1
            leg += 1
            attempt = 0
        expected = dict(artifact=dest.name,first=first,second=second,seed=seed,status=result['status'],
                        outcome=result['outcome'],winner=winner,reason=result.get('reason'),replay_sha256=result.get('replay_sha256'))
        if result['match_id'] != dest.name or expected != game:
            raise ValueError(f'standings conflict with game evidence: {dest}')
    if row['wins'] != score or score.get(row['winner']) != 2:
        raise ValueError(f'invalid final series score: {folder}')


def run():
    spec = load(BASE/'campaign.json')
    sources = {}
    for root in (BASE, NEON, HYDROGEN, TRIO, GIGA_RUN):
        campaign = load(root/'campaign.json')
        if any(campaign[k] != spec[k] for k in ('scenario','environment','seeds')):
            raise ValueError(f'incompatible BO3 conditions: {root}')
        for author in campaign['authors']:
            n = author['name']
            if n in sources:
                raise ValueError(f'duplicate nominee {n}')
            sources[n] = nominee(root/f'entrant-{n}',n)[0]
    hashes = {n:digest(s) for n,s in sources.items()}
    roots = (TOUR, HYDROGEN/'bo3', TRIO/'bo3', GIGA_RUN/'bo3')
    old_group = list(load(roots[1]/'roster.json')['hashes'])
    new_group = list(load(roots[3]/'roster.json')['hashes'])
    if len(old_group)!=8 or len(new_group)!=4 or set(old_group+new_group)!=set(hashes) or len(hashes)!=12:
        raise ValueError('expected disjoint eight- and four-author leagues')
    pairs = {frozenset(pair) for group in (old_group,new_group) for pair in combinations(group,2)}
    board = {}
    origins = {}
    for root in roots:
        roster = load(root/'roster.json')
        if roster['wins_required']!=2 or any(hashes.get(n)!=sha for n,sha in roster['hashes'].items()):
            raise ValueError(f'changed historical roster: {root}')
        for key,row in load(root/'standings.json')['series'].items():
            if key in board:
                if row != board[key]:
                    raise ValueError(f'conflicting historical result: {key}')
                continue
            if key != '-vs-'.join(row['players']) or frozenset(row['players']) not in pairs:
                raise ValueError(f'unexpected historical pairing: {key}')
            pairs.remove(frozenset(row['players']))
            check_series(root/key,row,hashes,spec)
            board[key] = row
            origins[key] = (root/key).relative_to(ROOT).as_posix()
    if pairs:
        raise ValueError('missing historical series')
    def check():
        check_stop(BASE, OUT)
    def publish(row=None):
        if row:
            key = '-vs-'.join(row['players'])
            board[key] = row
            origins[key] = (OUT/key).relative_to(ROOT).as_posix()
        save(OUT/'standings.json',dict(expected=66,completed=sum(bool(s['winner']) for s in board.values()),
             series_wins={n:sum(s['winner']==n for s in board.values()) for n in hashes},series=board,series_directories=origins))
    with exclusive(OUT):
        check()
        write_immutable(OUT/'roster.json',canonical(dict(hashes=hashes,seeds=spec['seeds'],scenario=spec['scenario'],
                        environment=spec['environment'],phase=PHASE,wins_required=2)))
        publish()
        with shared_lane(BASE,OUT):
            unresolved = [(a,b) if (i+j)%2==0 else (b,a) for (i,a),(j,b) in product(enumerate(old_group),enumerate(new_group))]
            while unresolved:
                remaining = []
                for a,b in unresolved:
                    check()
                    folder = OUT/f'{a}-vs-{b}'
                    row = series(folder,a,b,spec,sources,hashes,check,publish)
                    publish(row)
                    print(a,b,row['wins'],row['winner'],flush=True)
                    if not row['winner']:
                        remaining.append((a,b))
                if remaining == unresolved and all(board[f'{a}-vs-{b}']['games'][-1]['status'] != 'arena_error' for a,b in remaining):
                    raise RuntimeError(f'no sporting winner after another pass: {remaining}')
                unresolved = remaining
        if len(board)!=66 or not all(row['winner'] for row in board.values()):
            raise RuntimeError('incomplete round robin')
        save(OUT/'supervisor-state.json',dict(at=utc(),status='complete'))


if __name__=='__main__':
    run()
