"""Windows SC2 referee; two independent API clients, one lockstep clock."""
import argparse
import asyncio
import hashlib
import json
import os
import inspect
import platform
import subprocess
import tempfile
import time
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

import aiohttp
import portpicker
from sc2.ids.ability_id import AbilityId
from sc2.ids.unit_typeid import UnitTypeId
from sc2.paths import Paths
from sc2.portconfig import Portconfig
from s2clientprotocol import common_pb2 as common, raw_pb2 as raw, sc2api_pb2 as sc

from .gateway import METRICS, ParticipantError, actions, view
from .workers import probe, worker

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / 'configs/developer-scenario.json'
LOCK = ROOT / 'configs/environment.lock.json'


def utc():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, obj):
    tmp = path.with_name(path.name + '.tmp')
    with tmp.open('w', encoding='utf-8') as out:
        json.dump(obj, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')
        out.flush()
        os.fsync(out.fileno())
    for attempt in range(8):
        try:
            tmp.replace(path)
            return
        except PermissionError as exc:
            # Windows readers can briefly deny replacement of the open destination.
            if getattr(exc, 'winerror', None) not in (5, 32) or attempt == 7:
                raise
            time.sleep(0.025 * (attempt + 1))


def log(path, event, **fields):
    with path.open('a', encoding='utf-8') as out:
        out.write(json.dumps(dict(at=utc(), event=event, **fields), ensure_ascii=False, allow_nan=False) + '\n')
        out.flush()
        os.fsync(out.fileno())


def settings(scenario=None):
    s = scenario if scenario is not None else json.loads(SCENARIO.read_text(encoding='utf-8'))
    lock = json.loads(LOCK.read_text(encoding='utf-8'))
    map_path = ROOT / s['map']
    data = map_path.read_bytes()
    if digest(data) != s['map_sha256']:
        raise RuntimeError(f'map SHA-256 mismatch: {map_path}')
    for pkg in ('burnysc2', 'pys2clientprotocol'):
        if version(pkg) != lock[pkg]:
            raise RuntimeError(f'{pkg}: expected {lock[pkg]}, got {version(pkg)}')
    if platform.python_version() != lock['python']:
        raise RuntimeError(f"expected Python {lock['python']}")
    return s, lock, map_path, data


class GameAlreadyEnded(RuntimeError):
    """A terminal observation is still required to determine the winner."""

async def _finish_observations(clients, raw_obs, step_loops):
    # Keep the first client's verdict; only advance the client still in the game.
    for i, obs in enumerate(raw_obs):
        if obs.player_result:
            continue
        obs = await clients[i].request('observation', sc.RequestObservation(disable_fog=False))
        if not obs.player_result:
            try:
                await clients[i].request('step', sc.RequestStep(count=step_loops))
            except GameAlreadyEnded:
                pass
            obs = await clients[i].request('observation', sc.RequestObservation(disable_fog=False))
        raw_obs[i] = obs



class Client:
    def __init__(self, ws, process, port):
        self.ws, self.process, self.port = ws, process, port

    async def request(self, key, payload):
        if self.process.poll() is not None:
            raise RuntimeError(f'SC2 client exited ({self.process.returncode})')
        # A cancelled request ends this client; never try another read after cancellation.
        async with asyncio.timeout(90 if key == 'start_replay' else 20):
            await self.ws.send_bytes(sc.Request(**{key: payload}).SerializeToString())
            frame = await self.ws.receive_bytes()
        response = sc.Response.FromString(frame)
        if response.error:
            if key == 'step' and list(response.error) == ['Game has already ended']:
                raise GameAlreadyEnded(response.error[0])
            raise RuntimeError(f'SC2 {key}: {list(response.error)}')
        if not response.HasField(key):
            raise RuntimeError(f'SC2 {key}: mismatched response')
        result = getattr(response, key)
        if hasattr(result, 'error_details') and result.HasField('error'):
            raise RuntimeError(f'SC2 {key}: {result.error} {result.error_details}')
        return result


@asynccontextmanager
async def client(directory, name, lock):
    port = portpicker.pick_unused_port()
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix='SC2-pilot-') as temp, (directory / f'{name}.client.log').open('wb') as out:
            executable = Paths.BASE / 'Versions' / f"Base{lock['client']['base_build']}" / 'SC2_x64.exe'
            argv = [str(executable), '-listen', '127.0.0.1', '-port', str(port), '-dataDir', str(Paths.BASE),
                    '-tempDir', temp, '-displayMode', '0', '-windowwidth', '1280', '-windowheight', '720']
            try:
                process = subprocess.Popen(argv, cwd=Paths.CWD, stdout=out, stderr=subprocess.STDOUT)
                async with aiohttp.ClientSession(trust_env=False) as session:
                    async with asyncio.timeout(45):
                        while True:
                            if process.poll() is not None:
                                raise RuntimeError(f'SC2 client launch exited ({process.returncode}): {executable}')
                            try:
                                ws = await session.ws_connect(f'ws://127.0.0.1:{port}/sc2api', max_msg_size=64 * 1024 * 1024)
                                break
                            except aiohttp.ClientConnectorError:
                                await asyncio.sleep(.2)
                    async with ws:
                        instance = Client(ws, process, port)
                        ping = await instance.request('ping', sc.RequestPing())
                        actual = {k: getattr(ping, k) for k in ('game_version', 'data_version', 'data_build', 'base_build')}
                        save(directory / f'{name}.version.json', actual)
                        for k, value in actual.items():
                            want = lock['client'].get(k)
                            if want is not None and want != value:
                                raise RuntimeError(f'SC2 {k}: expected {want}, got {value}')
                        yield instance
            finally:
                if process is not None and process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
    finally:
        portpicker.return_port(port)


def baseline(view, opponent):
    tags = [u['tag'] for u in view['units'] if u['alliance'] == 'Self' and u['type'] == UnitTypeId.SCV.value]
    if not tags:
        return []
    enemy = [u for u in view['units'] if u['alliance'] == 'Enemy']
    if enemy:
        target = min(enemy, key=lambda u: (u['type'] != UnitTypeId.SCV.value, u['health'], u['tag']))
        return [dict(ability=AbilityId.ATTACK.value, units=tags, target=target['tag'])]
    if view['game_loop'] % 128 == 0:
        return [dict(ability=AbilityId.ATTACK.value, units=tags, point=opponent)]
    return []


def _record_enemy_sightings(contacts, shown, structures):
    """Summarize only opponent units present in the candidate's on_step input."""
    counts = {}
    for unit in shown['units']:
        if unit['alliance'] != 'Enemy':
            continue
        kind = unit['type']
        counts[kind] = counts.get(kind, 0) + 1
        if kind not in contacts:
            contacts[kind] = dict(unit_type=kind, first_seen_loop=shown['game_loop'], peak_visible=0)
            try:
                contacts[kind]['name'] = UnitTypeId(kind).name
            except ValueError:
                pass  # New engine types may not be named in the pinned SDK.
        row = contacts[kind]
        row['last_seen_loop'] = shown['game_loop']
        row['peak_visible'] = max(row['peak_visible'], counts[kind])
        if kind in structures:
            row['last_seen_example_xy'] = [unit['x'], unit['y']]


def sample(visible, structures):
    own = [u for u in visible['units'] if u['alliance'] == 'Self']
    return {k: visible[k] for k in METRICS[:6]} | {'units': len(own), 'structures': sum(u['type'] in structures for u in own)}


COMPUTER_RACES = {
    'Terran': common.Terran,
    'Zerg': common.Zerg,
    'Protoss': common.Protoss,
}
STARTING_TOWNHALLS = {
    common.Terran: UnitTypeId.COMMANDCENTER.value,
    common.Zerg: UnitTypeId.HATCHERY.value,
    common.Protoss: UnitTypeId.NEXUS.value,
}
COMPUTER_DIFFICULTIES = {
    'VeryEasy': sc.VeryEasy,
    'Easy': sc.Easy,
    'Medium': sc.Medium,
    'MediumHard': sc.MediumHard,
    'Hard': sc.Hard,
    'Harder': sc.Harder,
    'VeryHard': sc.VeryHard,
}
COMPUTER_AI_BUILDS = {
    'RandomBuild': sc.RandomBuild,
    'Rush': sc.Rush,
    'Timing': sc.Timing,
    'Power': sc.Power,
    'Macro': sc.Macro,
    'Air': sc.Air,
}


def normalize_computer_opponent(spec):
    if not isinstance(spec, dict):
        raise ValueError('computer_opponent must be a dict with race and difficulty')
    race = spec.get('race')
    difficulty = spec.get('difficulty')
    ai_build = spec.get('ai_build', 'RandomBuild')
    if race not in COMPUTER_RACES:
        raise ValueError(f'unsupported Blizzard AI race (only Terran/Zerg/Protoss allowed): {race!r}')
    if difficulty not in COMPUTER_DIFFICULTIES:
        raise ValueError(f'unsupported Blizzard AI difficulty (only VeryEasy..VeryHard allowed): {difficulty!r}')
    if ai_build not in COMPUTER_AI_BUILDS:
        raise ValueError(f'unsupported Blizzard AI build: {ai_build!r}')
    player_name = spec.get('player_name') or f'Blizzard {race} {difficulty}'
    if not isinstance(player_name, str) or not player_name.strip():
        raise ValueError('computer_opponent player_name must be a non-empty string')
    return {
        'type': 'blizzard_ai',
        'race': race,
        'difficulty': difficulty,
        'ai_build': ai_build,
        'player_name': player_name.strip(),
    }


def sc2_player_name(name, limit=32):
    """Shorten UTF-8 names without conflating long model IDs."""
    encoded = name.encode('utf-8')
    return name if len(encoded) <= limit else encoded[:limit - 9].decode('utf-8', errors='ignore') + '-' + digest(encoded)[:8]


def named_players(player_info, role_ids, names, *, allow_missing=False):
    """Check engine/replay identity by player ID, never by array or spawn order."""
    actual = {player.player_id: player.player_name for player in player_info}
    expected = dict(zip(role_ids, names))
    if (len(expected) != 2 or set(actual) != set(expected)
            or any(name != expected[pid] and not (allow_missing and not name) for pid, name in actual.items())):
        raise RuntimeError(f'SC2 player names do not match assigned roles: expected={expected!r}, actual={actual!r}')
    return [dict(side=side, player_id=pid, player_name=expected[pid])
            for side, pid in zip('ab', role_ids)]


async def match(directory, source=None, mirror=False, fault=None, metadata=None, opponent_source=None, scenario=None,
                controllers=None, computer_opponent=None, opponent_race=None, player_names=None, participant_race=None):
    """Run lockstep SC2; opponent_race enables a trusted in-process controller on side B."""
    directory = Path(directory)
    directory.mkdir(parents=True)
    events = directory / 'events.jsonl'
    result = dict(match_id=directory.name, outcome=None, status='arena_error', reason=None, game_loop=None, replay=None, samples=[])
    stage = 'settings'
    replay_missing = True
    has_controllers = controllers is not None
    last_shown, last_observations, last_loops, order = None, None, None, (0, 1)
    try:
        s, lock, map_path, map_data = settings(scenario)
        if player_names is not None:
            if (not isinstance(player_names, (tuple, list)) or len(player_names) != 2
                    or any(not isinstance(name, str) or not name.strip() or len(name) > 255
                           or any(ord(char) < 32 for char in name) for name in player_names)):
                raise ValueError('player_names must contain two non-empty SC2 names (at most 255 characters)')
            # Long names can join a single-client Blizzard game but make its replay initData unreadable.
            player_names = tuple(sc2_player_name(name.strip(), 16 if computer_opponent is not None else 32)
                                 for name in player_names)
        map_starts = s['starts']
        if has_controllers:
            if (not isinstance(controllers, (tuple, list)) or len(controllers) != 2
                    or (controllers[0] is not None and source is not None)
                    or (controllers[1] is not None and opponent_source is not None)
                    or fault is not None):
                raise ValueError('invalid controller assignment')
        comp_spec = normalize_computer_opponent(computer_opponent) if computer_opponent is not None else None
        if participant_race is not None and not (participant_race in COMPUTER_RACES and comp_spec
                and has_controllers and callable(getattr(controllers[0], 'step_sc2', None))):
            raise ValueError('participant_race requires a raw participant controller vs Blizzard')
        race_a = COMPUTER_RACES[participant_race or 'Terran']
        audit = comp_spec is not None and (metadata or {}).get('phase') == 'offline_roster_recheck'
        if comp_spec is not None:
            if opponent_source is not None or fault is not None or (has_controllers and controllers[1] is not None):
                raise ValueError('computer_opponent cannot be combined with opponent_source, controllers[1], or fault')
            if source is None and not (has_controllers and controllers[0] is not None):
                raise ValueError('computer_opponent requires a managed participant (controller or worker source)')
        dual = opponent_source is not None
        if dual and (source is None or fault or mirror):
            raise ValueError('two-worker match requires sources A/B and fixed declared positions')
        has_opponent_ctrl = has_controllers and controllers[1] is not None
        race_b = common.Terran
        if opponent_race is not None:
            if computer_opponent is not None or opponent_source is not None or not has_opponent_ctrl:
                raise ValueError('opponent_race requires controllers[1] and excludes computer_opponent and opponent_source')
            if not isinstance(opponent_race, str) or opponent_race not in COMPUTER_RACES:
                raise ValueError('opponent_race must be Terran, Zerg, or Protoss')
            if not callable(getattr(controllers[1], 'step_sc2', None)):
                raise ValueError('opponent_race requires a trusted step_sc2 controller on side B')
            race_b = COMPUTER_RACES[opponent_race]
        asymmetric = race_b != common.Terran
        participant = None if asymmetric else (0 if dual or comp_spec is not None else s['participant_start'] ^ mirror)
        manifest = dict(match_id=directory.name, started_at=utc(), scenario=s, participant_start=participant,
                        environment=lock, source_sha256=digest(source) if source is not None else None,
                        opponent_source_sha256=digest(opponent_source) if dual else None,
                        trusted_opponent_sha256=None if (dual or has_opponent_ctrl or comp_spec is not None) else digest(inspect.getsource(baseline).encode()),
                        fault=fault, development=metadata)
        if player_names is not None:
            manifest['player_names'] = list(player_names)
        if comp_spec is not None:
            manifest['computer_opponent'] = comp_spec
        if opponent_race is not None:
            manifest['opponent_race'] = opponent_race
        if has_controllers:
            manifest['commander'] = [c.manifest_info() if c is not None else None for c in controllers]
        save(directory / 'manifest.json', manifest)
        stage = 'clients'
        # With map_data SC2 embeds a disposable TempLaunchMap path in the replay.
        relative_map = Path('LLMBattleground') / s['map_sha256'] / map_path.name
        installed = Paths.MAPS / relative_map
        installed.parent.mkdir(parents=True, exist_ok=True)
        if not installed.exists():
            try:
                with installed.open('xb') as out:
                    out.write(map_data)
            except FileExistsError:
                pass
        if digest(installed.read_bytes()) != s['map_sha256']:
            raise RuntimeError(f'installed replay map checksum mismatch: {installed}')
        async with AsyncExitStack() as stack:
            if comp_spec is not None:
                host = await stack.enter_async_context(client(directory, 'host', lock))
                clients = (host,)
            else:
                host, guest = [await stack.enter_async_context(client(directory, name, lock)) for name in ('host', 'guest')]
                clients = (host, guest)
                ports = Portconfig.contiguous_ports()
                stack.callback(ports.clean)
            stage = 'create_join'
            async with asyncio.timeout(s['setup_timeout_seconds']):
                if comp_spec is not None:
                    participant_setup = sc.PlayerSetup(type=sc.Participant, race=race_a,
                        **({'player_name': player_names[0]} if player_names is not None else {}))
                    computer_setup = sc.PlayerSetup(
                        type=sc.Computer,
                        race=COMPUTER_RACES[comp_spec['race']],
                        difficulty=COMPUTER_DIFFICULTIES[comp_spec['difficulty']],
                        ai_build=COMPUTER_AI_BUILDS[comp_spec['ai_build']],
                        player_name=player_names[1] if player_names is not None else sc2_player_name(comp_spec['player_name'], 16),
                    )
                    player_setup = [computer_setup, participant_setup] if mirror else [participant_setup, computer_setup]
                    await host.request('create_game', sc.RequestCreateGame(
                        local_map=sc.LocalMap(map_path=relative_map.as_posix()),
                        player_setup=player_setup,
                        disable_fog=False, realtime=False, random_seed=s['seed'],
                    ))
                    joined = await host.request('join_game', sc.RequestJoinGame(
                        race=race_a,
                        **({'player_name': player_names[0]} if player_names is not None else {}),
                        options=sc.InterfaceOptions(raw=True, score=audit),
                    ))
                    participant_id = joined.player_id
                    info = await host.request('game_info', sc.RequestGameInfo())
                    player_ids = sorted(pi.player_id for pi in info.player_info)
                    if player_ids != [1, 2] or participant_id not in player_ids:
                        raise RuntimeError(f'unexpected computer match player IDs: participant={participant_id}, all={player_ids}')
                    opponent_id = next(pid for pid in player_ids if pid != participant_id)
                    p = info.start_raw.playable_area
                    bounds = [p.p0.x, p.p0.y, p.p1.x, p.p1.y]
                    data = await host.request('data', sc.RequestData(unit_type_id=True))
                    structures = {u.unit_id for u in data.units if 8 in u.attributes}
                    async def observe():
                        return [await host.request('observation', sc.RequestObservation(disable_fog=False))]
                    raw_obs = await observe()
                    base = next(u for u in raw_obs[0].observation.raw_data.units
                                if u.alliance == raw.Self and u.unit_type == STARTING_TOWNHALLS[race_a])
                    own_start = [base.pos.x, base.pos.y]
                    if own_start not in s['starts']:
                        raise RuntimeError(f'unexpected participant start: {own_start}')
                    opp_start = next(pt for pt in s['starts'] if pt != own_start)
                    ids = [participant_id]
                    starts = [own_start]
                    index = 0
                    order = (0,)
                    manifest.update(
                        player_ids=player_ids,
                        starts=[own_start if pid == participant_id else opp_start for pid in player_ids],
                        participant_id=participant_id,
                        opponent_player_id=opponent_id,
                        participant_start=s['starts'].index(own_start),
                        bounds=bounds,
                        position_player_ids=[participant_id if pt == own_start else opponent_id for pt in s['starts']],
                    )
                else:
                    async def observe():
                        return await asyncio.gather(*(c.request('observation', sc.RequestObservation(disable_fog=False)) for c in clients))
                    # TvT roles follow the observed spawn; names are immutable after join.
                    # Recreate only mismatched, unplayed lobbies within the setup deadline.
                    client_names = list(player_names) if player_names is not None else [None, None]
                    setup_attempts = 0
                    while True:
                        setup_attempts += 1
                        await host.request('create_game', sc.RequestCreateGame(local_map=sc.LocalMap(map_path=relative_map.as_posix()),
                            player_setup=[sc.PlayerSetup(type=sc.Participant,
                                **({'player_name': name} if name is not None else {})) for name in client_names],
                            disable_fog=False, realtime=False, random_seed=s['seed']))
                        def join(client, race, name):
                            return client.request('join_game', sc.RequestJoinGame(race=race,
                                **({'player_name': name} if name is not None else {}),
                                options=sc.InterfaceOptions(raw=True, score=False),
                                server_ports=sc.PortSet(game_port=ports.server[0], base_port=ports.server[1]),
                                client_ports=[sc.PortSet(game_port=p[0], base_port=p[1]) for p in ports.players]))
                        ids = [x.player_id for x in await asyncio.gather(
                            *(join(c, race, name) for c, race, name in zip(clients, (common.Terran, race_b), client_names)))]
                        if sorted(ids) != [1, 2]:
                            raise RuntimeError(f'unexpected player IDs: {ids}')
                        raw_obs = await observe()
                        starts = []
                        for o, race in zip(raw_obs, (common.Terran, race_b)):
                            base = next(u for u in o.observation.raw_data.units
                                        if u.alliance == raw.Self and u.unit_type == STARTING_TOWNHALLS[race])
                            starts.append([base.pos.x, base.pos.y])
                        if player_names is None or asymmetric:
                            break
                        if sorted(starts) != sorted(map_starts):
                            raise RuntimeError(f'unexpected starts: {starts}')
                        observed_order = (starts.index(map_starts[participant]), starts.index(map_starts[1 - participant]))
                        if [client_names[i] for i in observed_order] == list(player_names):
                            break
                        for side, client_index in enumerate(observed_order):
                            client_names[client_index] = player_names[side]
                        # BurnySC2 also replaces both processes between multiplayer games to avoid engine crashes.
                        await stack.aclose()
                        host, guest = [await stack.enter_async_context(
                            client(directory, f'{name}-setup-{setup_attempts}', lock)) for name in ('host', 'guest')]
                        clients = (host, guest)
                        ports = Portconfig.contiguous_ports()
                        stack.callback(ports.clean)
                    manifest['name_setup_attempts'] = setup_attempts
                    info = await host.request('game_info', sc.RequestGameInfo())
                    p = info.start_raw.playable_area
                    bounds = [p.p0.x, p.p0.y, p.p1.x, p.p1.y]
                    data = await host.request('data', sc.RequestData(unit_type_id=True))
                    structures = {u.unit_id for u in data.units if 8 in u.attributes}
                    if asymmetric:
                        # Host joined Terran; the spawn draw must not swap the controllers' races.
                        index = 0
                        if sorted(starts) != sorted(map_starts):
                            map_starts = starts
                    else:
                        if sorted(starts) != sorted(map_starts):
                            raise RuntimeError(f'unexpected starts: {starts}')
                        index = starts.index(map_starts[participant])
                    order = (index, 1 - index)
                    manifest.update(player_ids=ids, starts=starts, participant_id=ids[index], bounds=bounds,
                                    participant_start=map_starts.index(starts[index]),
                                    position_player_ids=[ids[starts.index(start)] for start in map_starts])
                    if map_starts is starts:
                        manifest['scenario'] = s | {'starts': map_starts}
                if player_names is not None:
                    named_ids = ([participant_id, opponent_id] if comp_spec is not None
                                 else [ids[i] for i in order])
                    manifest['named_players'] = named_players(info.player_info, named_ids, player_names, allow_missing=True)
                    manifest['player_names_evidence'] = 'join_game_player_id_and_observed_spawn'
                save(directory / 'manifest.json', manifest)
                if has_controllers:
                    for side_idx, ctrl in enumerate(controllers):
                        if ctrl is not None:
                            ctrl.bind(match_id=directory.name, directory=directory, side='ab'[side_idx],
                                      player_id=ids[order[side_idx]], start=starts[order[side_idx]],
                                      starts=map_starts, bounds=bounds)
                            log(events, 'commander_loaded', side='ab'[side_idx], player_id=ids[order[side_idx]],
                                start=starts[order[side_idx]], info=ctrl.manifest_info())
            stage = 'isolation'
            if source is not None or fault == 'worker':
                for game in (host, guest) if dual else (host,):
                    checks = await probe(lock['worker_image'], directory / 'manifest.json', game.port)
                    log(events, 'isolation_passed', **checks)
            stage = 'play'
            bots, failed_side = [None, None], 0
            contacts = None
            try:
                if fault == 'worker':
                    source = b'import os\nclass BotAI:\n def on_step(self, o):\n  if o["game_loop"] >= 128: os._exit(17)\n  return []\n'
                for failed_side, side_source in enumerate((source, opponent_source)):
                    if side_source is not None:
                        bots[failed_side] = await stack.enter_async_context(worker(side_source, lock['worker_image'],
                                                                                  s['worker_reply_seconds']))
                        log(events, 'worker_loaded', side='ab'[failed_side], sha256=digest(side_source),
                            player_id=ids[order[failed_side]], start=starts[order[failed_side]])
                log(events, 'match_started', game_loop=0)
                contacts = {} if source is not None and (metadata or {}).get('phase') == 'training' else None
                previous, last_report = [-1] * len(clients), -224
                async with asyncio.timeout(s['match_timeout_seconds']):
                    while True:
                        observations = [o.observation for o in raw_obs]
                        loops = [o.game_loop for o in observations]
                        terminal = any(o.player_result for o in raw_obs)
                        if not terminal:
                            if len(clients) == 2 and (abs(loops[0] - loops[1]) > s['step_loops'] or any(now <= old for now, old in zip(loops, previous))):
                                raise RuntimeError(f'lockstep violated: previous={previous}, player loops={loops}')
                            if len(clients) == 1 and loops[0] <= previous[0]:
                                raise RuntimeError(f'monotonicity violated: previous={previous}, player loops={loops}')
                        if len(clients) == 2 and loops[0] != loops[1] and previous[0] == 0:
                            log(events, 'client_clock_offset', game_loop=loops[index], loops=loops)
                        previous = loops
                        last = result['game_loop'] = loops[index]
                        shown = [view(o, start, map_starts, bounds) for o, start in zip(observations, starts)]
                        last_shown, last_observations, last_loops = shown, observations, loops
                        if audit:
                            o = observations[0]
                            ss = o.score.score_details
                            own_buildings = [u for u in o.raw_data.units if u.alliance == raw.Self
                                             and u.unit_type in structures and u.build_progress == 1]
                            if 'activity' not in result:
                                initial_buildings = {u.tag for u in own_buildings}
                                result['activity'] = dict(buildings=[], peak_army=0, damage=0)
                            activity = result['activity']
                            for u in own_buildings:
                                if u.tag not in initial_buildings and u.unit_type not in activity['buildings']:
                                    activity['buildings'].append(u.unit_type)
                            activity['peak_army'] = max(activity['peak_army'], o.player_common.food_army)
                            damage = ss.total_damage_dealt
                            activity['damage'] = max(activity['damage'], damage.life + damage.shields)
                            o.ClearField('score')  # Referee-only evidence, not input to the participant.
                        if fault in ('fog-hold', 'fog-move'):
                            enemy_view = shown[1-index]
                            scv = next(u for u in enemy_view['units'] if u['alliance'] == 'Self' and u['type'] == UnitTypeId.SCV.value)
                            if last >= 128:
                                result.update(status='probe_completed', reason='hidden_movement_probe',
                                              worker_view_sha256=digest(json.dumps({k: v for k, v in shown[index].items()
                                                                                   if k != 'game_loop'}, sort_keys=True).encode()),
                                              opponent_scv=[scv['x'], scv['y']],
                                              visible_opponents=sum(u['alliance'] == 'Enemy' for u in shown[index]['units']))
                                break
                            if last == 0:
                                own_scvs = [u['tag'] for u in shown[index]['units']
                                            if u['alliance'] == 'Self' and u['type'] == UnitTypeId.SCV.value]
                                hold = dict(ability=AbilityId.HOLDPOSITION.value, units=own_scvs)
                                await clients[index].request('action', sc.RequestAction(actions=actions([hold], shown[index])))
                                if fault == 'fog-move':
                                    command = dict(ability=AbilityId.MOVE.value, units=[scv['tag']],
                                                   point=[starts[1-index][0] + 6, starts[1-index][1]])
                                    await clients[1-index].request('action', sc.RequestAction(actions=actions([command], enemy_view)))
                            await asyncio.gather(*(c.request('step', sc.RequestStep(count=s['step_loops'])) for c in clients))
                            raw_obs = await observe()
                            continue
                        if last >= last_report + 224 or raw_obs[index].player_result:
                            row = dict(game_loop=last, **sample(shown[index], structures))
                            result['samples'].append(row)
                            log(events, 'observation', game_loop=last, sides=[sample(shown[i], structures) for i in order])
                            for i in order:
                                log(directory / f'player-{ids[i]}.jsonl', 'sample', game_loop=loops[i], **sample(shown[i], structures))
                            last_report = last
                        if terminal:
                            if comp_spec is not None:
                                results = {p.player_id: sc.Result.Name(p.result) for p in raw_obs[0].player_result}
                                participant_res = results.get(ids[index])
                                if participant_res not in ('Victory', 'Defeat', 'Tie'):
                                    raise RuntimeError(f'unexpected game result for participant {ids[index]}: {results}')
                                outcome = {'Victory': 'win', 'Defeat': 'loss', 'Tie': 'draw'}[participant_res]
                                result.update(status='completed', outcome=outcome, reason='game_result', player_results=results)
                                break
                            if not all(o.player_result for o in raw_obs):
                                await _finish_observations(clients, raw_obs, s['step_loops'])
                                observations = [o.observation for o in raw_obs]
                                loops = [o.game_loop for o in observations]
                                shown = [view(o, start, map_starts, bounds) for o, start in zip(observations, starts)]
                                last_shown, last_observations, last_loops = shown, observations, loops
                            results = [{p.player_id: sc.Result.Name(p.result) for p in o.player_result} for o in raw_obs]
                            if not results[0] or results[0] != results[1]:
                                raise RuntimeError(f'inconsistent game result: {results}')
                            outcome = {'Victory': 'win', 'Defeat': 'loss', 'Tie': 'draw'}[results[0][ids[index]]]
                            result.update(status='completed', outcome=outcome, reason='game_result')
                            break
                        if last >= s['max_game_loop']:
                            result.update(status='completed', outcome='draw', reason='game_loop_limit')
                            break
                        if fault == 'client' and last >= 128:
                            guest.process.terminate()
                            guest.process.wait(timeout=5)
                        if contacts is not None:
                            _record_enemy_sightings(contacts, shown[index], structures)
                        if has_controllers:
                            async def query_side(side_idx, i):
                                ctrl = controllers[side_idx]
                                if ctrl is not None:
                                    if (side_idx == 1 and opponent_race is not None) or (side_idx == 0 and participant_race is not None):
                                        return await ctrl.step_sc2(shown[i], raw_obs[i], clients[i])
                                    return await ctrl.step(shown[i], upgrades=sorted(observations[i].raw_data.player.upgrade_ids))
                                bot = bots[side_idx]
                                return (await bot.step(shown[i])) if bot else ([] if i == index else baseline(shown[i], starts[index]))

                            proposals = await asyncio.gather(*(query_side(side_idx, i) for side_idx, i in enumerate(order)),
                                                             return_exceptions=True)
                            for p_res in proposals:
                                if isinstance(p_res, BaseException) and not isinstance(p_res, ParticipantError):
                                    raise p_res
                            if len(proposals) == 2 and all(isinstance(p_res, ParticipantError) for p_res in proposals):
                                result.update(status='participant_error', outcome='draw', technical_side='both',
                                              reason=f'a: {proposals[0]}; b: {proposals[1]}')
                                break
                            accepted = []
                            for failed_side, (i, proposed) in enumerate(zip(order, proposals)):
                                if isinstance(proposed, ParticipantError):
                                    raise proposed
                                accepted.append(actions(proposed, shown[i]))
                        else:
                            accepted = []
                            for failed_side, i in enumerate(order):
                                bot = bots[failed_side]
                                proposed = (await bot.step(shown[i])) if bot else ([] if i == index else baseline(shown[i], starts[index]))
                                accepted.append(actions(proposed, shown[i]))
                        for side_idx, (i, cmds) in enumerate(zip(order, accepted)):
                            if cmds:
                                reply = await clients[i].request('action', sc.RequestAction(actions=cmds))
                                log(directory / f'player-{ids[i]}.jsonl', 'actions', game_loop=loops[i],
                                    commands=[{'ability': a.action_raw.unit_command.ability_id,
                                               'unit_tags': list(a.action_raw.unit_command.unit_tags),
                                               'queue': a.action_raw.unit_command.queue_command,
                                               'point': [a.action_raw.unit_command.target_world_space_pos.x,
                                                         a.action_raw.unit_command.target_world_space_pos.y]
                                                         if a.action_raw.unit_command.HasField('target_world_space_pos') else None,
                                               'target': a.action_raw.unit_command.target_unit_tag or None} for a in cmds],
                                    results=list(reply.result))
                                if has_controllers and controllers[side_idx] is not None:
                                    controllers[side_idx].on_action_results(loops[i], list(reply.result))
                            elif has_controllers and controllers[side_idx] is not None:
                                controllers[side_idx].on_action_results(loops[i], [])
                        steps = await asyncio.gather(*(c.request('step', sc.RequestStep(count=s['step_loops']))
                                                       for c in clients), return_exceptions=True)
                        for step in steps:
                            if isinstance(step, BaseException) and not isinstance(step, GameAlreadyEnded):
                                raise step
                        raw_obs = await observe()
                        if any(isinstance(step, GameAlreadyEnded) for step in steps) and not any(o.player_result for o in raw_obs):
                            raise RuntimeError('SC2 reported end without a terminal observation')
            except ParticipantError as e:
                result.update(status='participant_error', outcome='loss' if failed_side == 0 else 'win',
                              technical_side='ab'[failed_side], reason=str(e))
            if contacts is not None:
                result['enemy_sightings'] = list(contacts.values())
            if has_controllers:
                for side_idx, ctrl in enumerate(controllers):
                    if ctrl is None:
                        continue
                    side_outcome = result['outcome'] if side_idx == 0 else {'win': 'loss', 'loss': 'win', 'draw': 'draw'}.get(result['outcome'])
                    i = order[side_idx]
                    ctrl.finalize(
                        game_loop=last_loops[i] if last_loops else result['game_loop'],
                        status=result['status'],
                        outcome=side_outcome,
                        reason=result['reason'],
                        shown=last_shown[i] if last_shown else None,
                        upgrades=sorted(last_observations[i].raw_data.player.upgrade_ids) if last_observations else None,
                    )
            stage = 'replay'
            result['finished_at'] = utc()
            save(directory / 'result.json', result)
            if result['status'] == 'completed' or (result['status'] == 'participant_error' and result['game_loop'] is not None):
                try:
                    replay = await host.request('save_replay', sc.RequestSaveReplay())
                    if not replay.data.startswith(b'MPQ'):
                        raise RuntimeError('SC2 returned no MPQ replay')
                    tmp = directory / 'match.SC2Replay.tmp'
                    tmp.write_bytes(replay.data)
                    tmp.replace(directory / 'match.SC2Replay')
                    replay_missing = False
                    result.update(replay='match.SC2Replay', replay_sha256=digest(replay.data),
                                  replay_partial=result['status'] == 'participant_error')
                    if player_names is not None:
                        result['replay_names_verified'] = False
                        try:
                            replay_info = await host.request('replay_info', sc.RequestReplayInfo(
                                replay_path=str((directory / 'match.SC2Replay').resolve())))
                            replay_players = [p.player_info for p in replay_info.player_info]
                            checked_names = named_players(replay_players, named_ids, player_names, allow_missing=True)
                            result['replay_names_verified'] = all(p.player_name for p in replay_players)
                            if result['replay_names_verified']:
                                result['replay_players'] = checked_names
                            else:
                                result['replay_player_info'] = [
                                    dict(player_id=p.player_id, player_name=p.player_name) for p in replay_players]
                        except Exception as e:
                            result['replay_name_verification_error'] = f'{type(e).__name__}: {e}'
                except Exception as e:
                    result['replay_error'] = f'{type(e).__name__}: {e}'
                save(directory / 'result.json', result)
    except Exception as e:
        if 'finished_at' in result:
            result['finalization_error'] = f'{stage}: {type(e).__name__}: {e}'
        else:
            result.update(status='arena_error', outcome=None, reason=f'{stage}: {type(e).__name__}: {e}', finished_at=utc())
            if has_controllers:
                for side_idx, ctrl in enumerate(controllers):
                    if ctrl is not None:
                        try:
                            i = order[side_idx]
                            ctrl.finalize(
                                game_loop=last_loops[i] if last_loops else result['game_loop'],
                                status='arena_error', outcome=None, reason=result['reason'],
                            )
                        except Exception:
                            pass
        save(directory / 'result.json', result)
    log(events, 'match_finished', **{k: v for k, v in result.items() if k != 'samples'}, replay_missing=replay_missing)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('run', type=Path)
    parser.add_argument('--mirror', action='store_true')
    parser.add_argument('--fault', choices=['worker', 'client', 'fog-move', 'fog-hold'])
    args = parser.parse_args()
    result = asyncio.run(match(args.run / ('calibration-' + uuid.uuid4().hex[:12]), mirror=args.mirror, fault=args.fault))
    print(json.dumps({k: v for k, v in result.items() if k != 'samples'}))
    expect = {None: 'completed', 'worker': 'participant_error', 'client': 'arena_error',
              'fog-move': 'probe_completed', 'fog-hold': 'probe_completed'}[args.fault]
    return int(result['status'] != expect or (args.fault is not None and (result['game_loop'] or 0) < 128))


if __name__ == '__main__':
    raise SystemExit(main())
