"""Follow the live six-author run and refresh the scoreboard and video notes."""
import argparse
from pathlib import Path
import subprocess
import sys
import time

from arena.runner import save, utc
from .campaign import ROOT_RUN, load
from .campaign_video import refresh, record_pending
from .ledger import exclusive


def scoreboard(root, states):
    lines = ['# Тренировочная серия · ' + utc(), '', '| Автор | Соперник | Игры | W | D | L | Тех. W | Тех. L | Сбои арены |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|']
    config = load(root / 'campaign.json')
    opponents = config['opponents']
    total = len(opponents) * len(config['authors']) * config['games_per_opponent']
    played = 0
    for path in states:
        matches = load(path)['matches']
        for opponent in opponents:
            group = [m for m in matches if m.get('training_opponent', {}).get('id') == opponent]
            sporting = [m['outcome'] for m in group if m['status'] == 'completed']
            technical = [m['outcome'] for m in group if m['status'] == 'participant_error']
            count = len(sporting) + len(technical)
            played += count
            values = (path.parent.name.removeprefix('entrant-'), opponent, count, sporting.count('win'),
                      sporting.count('draw'), sporting.count('loss'), technical.count('win'),
                      technical.count('loss'), len(group)-count)
            lines.append('| ' + ' | '.join(map(str, values)) + ' |')
    lines.insert(2, f'Завершено слотов: **{played}/{total}**. Технические результаты не входят в W/D/L.\n')
    tmp = root / 'live.md.tmp'
    tmp.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    tmp.replace(root / 'live.md')


def watch(root):
    scoreboard_state = None
    last = None
    while True:
        if (root/'STOPPED').exists():
            return
        states = sorted(root.glob('entrant-*/developer-state.json'))
        case_file = root / 'video/cases.json'
        # Ignore report timestamps: only game-state writes or actual recording transitions trigger refresh.
        cases = load(case_file) if case_file.is_file() else []
        signature = ([s.stat().st_mtime_ns for s in states], [(c['id'], c['recording_status']) for c in cases])
        if signature[0] != scoreboard_state:
            scoreboard(root, states)
            scoreboard_state = signature[0]
        if signature != last:
            report = refresh(root)
            if 'authors' in report:
                last = signature
                print(f"WATCH {len(report['matches'])}/{report['expected_games']} records; {report['sporting_games']} sporting; "
                      f"{sum(c['recording_status']=='rendered' for c in report['cases'])} clips", flush=True)
        try:
            with exclusive(root):
                errors = root / 'supervisor-errors.json'
                retry = False
                if errors.is_file() and not (root / 'finals/standings.json').is_file():
                    failures = load(errors)['authors']
                    recoverable = ('two arena failures at slot', 'Pi request incomplete or unexpected', 'Pi request timed out')
                    if failures and all(any(reason in e for reason in recoverable) for e in failures.values()) and not (root / 'setup-recovery.json').exists():
                        retry = True
                        save(root / 'setup-recovery.json', dict(at=utc(), errors=failures))
            if retry:
                # Reuse reserved decisions/snapshots; the extra time is for lobby setup only.
                with (root / 'supervisor-recovery.log').open('ab', buffering=0) as out:
                    child = subprocess.Popen([sys.executable, '-u', '-X', 'utf8', '-m',
                        'tracks.developer.campaign', '--root', str(root)], stdout=out, stderr=subprocess.STDOUT)
                    while child.poll() is None:
                        scoreboard(root, sorted(root.glob('entrant-*/developer-state.json')))
                        time.sleep(7)
            break
        except OSError:
            time.sleep(7)
    with exclusive(root):
        refresh(root)
        while record_pending(root).get('recording_status') in ('failed','rendered'):
            pass
        refresh(root)


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=ROOT_RUN)
    watch(p.parse_args().root.resolve())
