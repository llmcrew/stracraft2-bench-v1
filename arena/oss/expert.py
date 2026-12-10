"""Local BelShir qualification: one sporting win against each Blizzard VeryHard race."""
import argparse
import asyncio
from pathlib import Path

from arena.oss.gateway import Opponent
from arena.oss.install import inspect_image, roster
from arena.oss.recheck import inspect_game, load
from arena.runner import COMPUTER_RACES, match, save, settings
from tracks.commander.runner import _ensure_windows_sc2_dll_path


def qualified(rows):
    return (len(rows) == len(COMPUTER_RACES) and {r['race'] for r in rows} == set(COMPUTER_RACES)
            and all(r['difficulty'] == 'VeryHard' and r['verdict'] == 'game_result'
                    and r['outcome'] == 'win' and r.get('replay_sha256') for r in rows))


async def run(root, spec):
    scenario, *_ = settings()
    _ensure_windows_sc2_dll_path()
    image = inspect_image(spec)
    directory = root / spec['id']
    directory.mkdir(parents=True, exist_ok=False)
    rows = []
    for race in COMPUTER_RACES:
        bot = Opponent(spec, image, scenario['worker_reply_seconds'])
        folder = directory / race
        computer = dict(race=race, difficulty='VeryHard', ai_build='Timing')
        try:
            result = await match(folder, controllers=(bot, None), participant_race=spec['race'], computer_opponent=computer,
                                 scenario=dict(scenario, race=f"{spec['race']} vs {race}", opponent=f'Blizzard {race} VeryHard'),
                                 metadata={'phase':'offline_roster_recheck'}, player_names=(spec['label'], f'{race} VeryHard'))
        finally:
            await bot.close()
        row = inspect_game(folder, result) | {'race':race, 'difficulty':'VeryHard'}
        rows.append(row)
        save(directory/'qualification.json', dict(id=spec['id'], sha256=spec['sha256'], image=image,
             map_sha256=scenario['map_sha256'], games=rows, qualified=qualified(rows)))
        print(spec['id'], race, row['verdict'], row['outcome'], row['reason'], flush=True)
        if row['outcome'] != 'win' or row['verdict'] != 'game_result':
            break


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('ids', nargs='+')
    parser.add_argument('--candidates', type=Path, help='pinned non-roster candidates, same format as oss-roster.json')
    args = parser.parse_args()
    specs = {s['id']:s for s in (load(args.candidates) if args.candidates else roster())}
    for name in args.ids:
        asyncio.run(run(args.root, specs[name]))
