"""Run one short native Commander match and verify both sides actually played."""
import argparse
import asyncio
import json
from pathlib import Path

from s2clientprotocol.error_pb2 import Success

from arena.oss_roster import play
from tracks.commander.baseline import ScriptedBaselineCommander
from tracks.commander.runner import commander_scenario


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('opponent')
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    scenario = commander_scenario(max_game_loop=448, match_timeout_seconds=150)
    result = asyncio.run(play(args.directory, args.opponent, ScriptedBaselineCommander(), scenario))
    public = {key: result[key] for key in ('status', 'reason', 'outcome', 'game_loop', 'replay')}
    if result['status'] != 'completed' or not result['replay']:
        raise SystemExit(json.dumps(public))
    events = [json.loads(line) for line in (args.directory / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
    exchange = next(event for event in events if event['event'] == 'oss_exchange')
    manifest = json.loads((args.directory / 'manifest.json').read_text(encoding='utf-8'))
    commander_id = manifest['participant_id']
    commander_events = (args.directory / f'player-{commander_id}.jsonl').read_text(encoding='utf-8').splitlines()
    commander_actions = sum(json.loads(line).get('results', []).count(Success) for line in commander_events)
    if exchange['frames'] < 2 or not exchange['engine_accepted_actions'] or not commander_actions:
        raise SystemExit(f'no real two-sided exchange: {exchange}; Commander actions: {commander_actions}')
    print(json.dumps(public | {'opponent': args.opponent, 'frames': exchange['frames'],
                               'opponent_accepted_actions': exchange['engine_accepted_actions'],
                               'commander_accepted_actions': commander_actions,
                               'replay_sha256': result['replay_sha256']}))


if __name__ == '__main__':
    main()
