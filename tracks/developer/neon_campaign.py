"""Resume additive Neon High training and finals without changing the six-author run.

Run ``python -u -X utf8 -m tracks.developer.neon_campaign``. The first model
turn may run immediately; every SC2 game and replay capture waits for the original
campaign's OS lock. Resume this same root to reuse recorded model decisions.
"""
import argparse
from contextlib import contextmanager, ExitStack
import errno
from pathlib import Path
import time

from arena.runner import ROOT, save, settings, utc
from arena.oss_roster import qualification
from .campaign import ROOT_RUN as BASE_ROOT, load, run_author, training_rules
from .ledger import exclusive
from .league_run import CALIBRATION
from .pilot import check_dry_run
from .training_opponents import catalog

AUTHOR = dict(name='gemini-4-neon-high', model='antigravity/gemini-4-neon-high', thinking='high', key_alias=None)
ROOT_RUN = ROOT / 'runs/developer-neon-high'


def check_stopped(base_root, root):
    for folder in (base_root, root):
        if (folder/'STOPPED').exists():
            raise RuntimeError(f'STOPPED: {folder}; no further model or SC2 call made')


@contextmanager
def shared_lane(base_root, root):
    # Acquire only the existing base lock; never create or rewrite base artifacts.
    if not (base_root/'.developer.lock').is_file() or not (base_root/'.developer.lock').stat().st_size:
        raise RuntimeError('base campaign lock is missing; refusing an uncoordinated SC2 lane')
    waiting = False
    with ExitStack() as stack:
        while True:
            check_stopped(base_root, root)
            try:
                stack.enter_context(exclusive(base_root))
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if not waiting:
                    save(root/'supervisor-state.json', dict(at=utc(), status='waiting_for_base_lane', base_root=str(base_root)))
                    print('WAITING: original campaign owns SC2/replay lane; reserved decision retained', flush=True)
                    waiting = True
                time.sleep(7)
            else:
                break
        check_stopped(base_root, root)
        save(root/'supervisor-state.json', dict(at=utc(), status='training_lane', base_root=str(base_root)))
        yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hydrogen', action='store_true', help='train Hydrogen High and add seven BO3 series')
    parser.add_argument('--root', type=Path)
    parser.add_argument('--base-root', type=Path, default=BASE_ROOT)
    args = parser.parse_args()
    from .neon_model import AntigravityModel, HYDROGEN, QuotaExhausted
    author = dict(AUTHOR, name=HYDROGEN, model='antigravity/' + HYDROGEN) if args.hydrogen else AUTHOR
    default = ROOT/'runs/developer-hydrogen-high' if args.hydrogen else ROOT_RUN
    root, base_root = (args.root or default).resolve(), args.base_root.resolve()
    if root.is_relative_to(base_root) or base_root.is_relative_to(root):
        raise RuntimeError('supplement and base roots must be separate, non-nested directories')
    check_stopped(base_root, root)
    spec = dict(load(base_root/'campaign.json'), authors=[author])
    with exclusive(root):
        check_stopped(base_root, root)
        path = root/'campaign.json'
        if path.exists():
            if load(path) != spec:
                raise RuntimeError('refusing to change a frozen supplemental campaign')
        else:
            save(path, spec)
        scenario, env, _, _ = settings()
        pins = qualification()
        if scenario != spec['scenario'] or env != spec['environment']:
            raise RuntimeError('supplement requires the original frozen map, scenario and environment')
        if pins['qualified'] != spec['opponent_sha256'] or pins['map_sha256'] != spec['scenario']['map_sha256']:
            raise RuntimeError('supplement requires the original frozen qualified opponent hashes')
        check_dry_run(CALIBRATION)
        ready = {row['id'] for row in catalog() if row['ready']}
        if missing := set(spec['opponents']) - ready:
            raise RuntimeError(f'unavailable opponents: {missing}')
        save(root/'supervisor-state.json', dict(at=utc(), status='training', base_root=str(base_root)))
        print(f'SUPPLEMENT READY: {author["name"]}, original training fixtures, shared SC2/replay lane', flush=True)
        try:
            while True:
                check_stopped(base_root, root)
                try:
                    run_author(root, author, None, spec, training_rules(), model_factory=AntigravityModel,
                               lane=lambda: shared_lane(base_root, root))
                    break
                except QuotaExhausted as exc:
                    if exc.reset is None or exc.reset.timestamp() <= time.time():
                        raise
                    save(root/'supervisor-state.json', dict(at=utc(), status='waiting_for_quota', reset=exc.reset.isoformat()))
                    print(f'WAITING: {exc}; no match scheduled', flush=True)
                    while (delay := exc.reset.timestamp() - time.time()) > 0:
                        check_stopped(base_root, root)
                        time.sleep(min(15, delay))
            check_stopped(base_root, root)
            if args.hydrogen:
                from .hydrogen_bo3 import finish
            else:
                from .neon_finals import finish
                save(root/'supervisor-state.json', dict(at=utc(), status='waiting_for_base_finals', base_root=str(base_root)))
            finish(base_root, root)
        except Exception as exc:
            save(root/'supervisor-errors.json', dict(at=utc(), authors={author['name']: f'{type(exc).__name__}: {exc}'}))
            save(root/'supervisor-state.json', dict(at=utc(), status='paused', error=f'{type(exc).__name__}: {exc}'))
            raise
        error_path = root/'supervisor-errors.json'
        if error_path.exists():
            error_path.rename(root/('supervisor-errors-' + utc().replace(':', '-') + '.json'))
        save(root/'supervisor-state.json', dict(at=utc(), status='complete', base_root=str(base_root)))
        print(f'COMPLETE: {author["name"]} training and finals', flush=True)


if __name__ == '__main__':
    main()
