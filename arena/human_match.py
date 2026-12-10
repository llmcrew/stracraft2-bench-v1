"""Interactive local Human (native StarCraft II window) vs LLM Commander realtime match runner.

Runs completely separately from the lockstep automatic series (`arena.runner.match`) and
turn-based league (`arena.league`). Returns the same artifact and result structure
(`manifest.json`, `result.json`, `events.jsonl`, `match.SC2Replay`) from the MODEL's perspective,
explicitly marked unranked (`mode='human_realtime'`, `realtime=True`, `league_eligible=False`).
"""
import argparse
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from pathlib import Path
import subprocess
import tempfile
import uuid

import aiohttp
import portpicker
from sc2.ids.unit_typeid import UnitTypeId
from sc2.paths import Paths
from sc2.portconfig import Portconfig
from s2clientprotocol import common_pb2 as common, raw_pb2 as raw, sc2api_pb2 as sc

from .gateway import ParticipantError, actions, view
from .human.controller import (
    DEFAULT_REALTIME_DECISION_DEADLINE_SECONDS,
    RealtimeCommanderController,
)
from .human.ui import (
    CONTROLS_GUIDE,
    CompanionWindow,
    preview_window,
    print_instructions,
    tag_sc2_window,
)
from .runner import Client, digest, log, sample, save, settings, utc
from tracks.commander.baseline import ScriptedBaselineCommander
from tracks.commander.llm import OpenAICompatibleCommander
from tracks.commander.schema import (
    DECISION_INTERVAL_LOOPS,
    MAX_CONSECUTIVE_FAILURES,
    MAX_GAME_LOOP,
    STEP_LOOPS,
)

HUMAN_MODE = 'human_realtime'
LEAGUE_EXCLUSION_REASON = 'realtime_human_interactive_mode'
DEFAULT_HUMAN_MATCH_TIMEOUT_SECONDS = 3600
DEFAULT_POLL_INTERVAL_SECONDS = 0.05
DEFAULT_HUMAN_EXIT_GRACE_SECONDS = 3.0
HUMAN_WINDOW_TITLE = 'StarCraft II — Human Player (F10: Surrender | Alt+F4: Exit)'
MODEL_WINDOW_TITLE = 'StarCraft II — LLM Commander'
GAME_ENDED_ON_ACTION = {
    "SC2 action: ['Game has already ended']",
    "SC2 action: ['Not supported if game has already ended']",
}


def human_scenario(
    base=None,
    *,
    seed=None,
    max_game_loop=MAX_GAME_LOOP,
    match_timeout_seconds=DEFAULT_HUMAN_MATCH_TIMEOUT_SECONDS,
    decision_deadline_seconds=DEFAULT_REALTIME_DECISION_DEADLINE_SECONDS,
    opponent_label='human_native_window',
):
    """Build a local realtime Human-vs-Commander scenario from the locked base scenario."""
    base_scenario, _, _, _ = settings(base)
    scen = dict(base_scenario)
    scen['step_loops'] = STEP_LOOPS
    scen['max_game_loop'] = int(max_game_loop)
    scen['match_timeout_seconds'] = int(match_timeout_seconds)
    scen['opponent'] = opponent_label
    scen['mode'] = HUMAN_MODE
    scen['realtime'] = True
    scen['ranked'] = False
    scen['league_eligible'] = False
    scen['realtime_decision_deadline_seconds'] = float(decision_deadline_seconds)
    if seed is not None:
        scen['seed'] = int(seed)
    return scen


def _validate_policy(policy):
    if policy is None:
        raise ValueError(
            'policy is required (pass a Commander policy with async decide(request) and manifest_info())'
        )
    if isinstance(policy, RealtimeCommanderController):
        return policy, True
    if not callable(getattr(policy, 'decide', None)) or not callable(getattr(policy, 'manifest_info', None)):
        raise TypeError('policy must provide callable decide(request) and manifest_info()')
    return policy, False


def _sanitize_player_name(name, default='LLMCommander'):
    cleaned = ''.join(ch for ch in str(name or '') if 32 <= ord(ch) < 127).strip()
    return (cleaned[:32] or default)


def preflight_check(scenario=None, policy=None):
    """Safe offline preparation check: validates lock, map, local SC2 binary, ports, and policy contract.

    Never launches StarCraft II, never connects to Battle.net, and never calls any paid/remote LLM API.
    """
    checks = {}
    errors = []
    lock = None
    scen = None
    map_path = None

    try:
        scen, lock, map_path, _ = settings(scenario)
        checks['environment_lock'] = {
            'ok': True,
            'python': lock['python'],
            'burnysc2': lock['burnysc2'],
            'pys2clientprotocol': lock['pys2clientprotocol'],
            'base_build': lock['client']['base_build'],
        }
        checks['map'] = {
            'ok': True,
            'path': str(map_path),
            'sha256': scen['map_sha256'],
            'local_only_no_battlenet': True,
        }
    except Exception as exc:
        errors.append(f'settings: {type(exc).__name__}: {exc}')
        checks['environment_lock'] = {'ok': False, 'error': str(exc)}

    if lock is not None:
        executable = Paths.BASE / 'Versions' / f"Base{lock['client']['base_build']}" / 'SC2_x64.exe'
        exe_ok = executable.is_file()
        checks['sc2_executable'] = {'ok': exe_ok, 'path': str(executable)}
        if not exe_ok:
            errors.append(f'sc2_executable missing: {executable}')

        maps_dir_ok = Paths.MAPS.is_dir()
        checks['sc2_maps_dir'] = {'ok': maps_dir_ok, 'path': str(Paths.MAPS)}
        if not maps_dir_ok:
            errors.append(f'sc2_maps_dir missing: {Paths.MAPS}')

    try:
        ports = Portconfig.contiguous_ports()
        try:
            checks['local_ports'] = {
                'ok': True,
                'server': list(ports.server),
                'players': [list(p) for p in ports.players],
            }
        finally:
            ports.clean()
    except Exception as exc:
        errors.append(f'local_ports: {type(exc).__name__}: {exc}')
        checks['local_ports'] = {'ok': False, 'error': str(exc)}

    try:
        import tkinter
        checks['companion_ui'] = {'ok': True, 'tk_version': str(tkinter.TkVersion), 'gameplay_control': False}
    except Exception as exc:
        checks['companion_ui'] = {'ok': False, 'optional': True, 'error': str(exc), 'gameplay_control': False}

    if policy is not None:
        try:
            validated, is_ctrl = _validate_policy(policy)
            p_info = validated.manifest_info()
            readiness = validated.check_readiness() if callable(getattr(validated, 'check_readiness', None)) else None
            policy_ok = True
            if isinstance(readiness, dict) and readiness.get('api_key_present') is False:
                policy_ok = False
                errors.append(f"policy API key missing in env var {readiness.get('api_key_env')}")
            checks['policy'] = {
                'ok': policy_ok,
                'is_controller': is_ctrl,
                'manifest_info': p_info,
                'readiness': readiness,
            }
        except Exception as exc:
            errors.append(f'policy: {type(exc).__name__}: {exc}')
            checks['policy'] = {'ok': False, 'error': str(exc)}

    return {
        'ready': not errors,
        'mode': HUMAN_MODE,
        'realtime': True,
        'ranked': False,
        'league_eligible': False,
        'league_exclusion_reason': LEAGUE_EXCLUSION_REASON,
        'controls': CONTROLS_GUIDE,
        'checks': checks,
        'errors': errors,
        'unverified_without_human': [
            'live_native_sc2_human_mouse_keyboard_input',
            'live_two_sc2_process_realtime_loopback_session',
            'live_f10_surrender_and_alt_f4_window_close_flow',
            'live_human_match_sc2replay_playback_and_external_llm_latency',
        ],
    }


@asynccontextmanager
async def launch_sc2_client(
    directory,
    name,
    lock,
    *,
    display_mode=0,
    width=1280,
    height=720,
    placement=None,
    window_title=None,
    hide=False,
):
    """Launch a local StarCraft II client on 127.0.0.1 with explicit window options and clean shutdown."""
    port = portpicker.pick_unused_port()
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix=f'SC2-human-{name}-') as temp, (directory / f'{name}.client.log').open('wb') as out:
            executable = Paths.BASE / 'Versions' / f"Base{lock['client']['base_build']}" / 'SC2_x64.exe'
            argv = [
                str(executable),
                '-listen', '127.0.0.1',
                '-port', str(port),
                '-dataDir', str(Paths.BASE),
                '-dataVersion', lock['client']['data_version'],
                '-tempDir', temp,
                '-displayMode', str(int(display_mode)),
            ]
            if not int(display_mode):
                argv.extend(['-windowwidth', str(int(width)), '-windowheight', str(int(height))])
                if placement and len(placement) == 2:
                    argv.extend(['-windowx', str(int(placement[0])), '-windowy', str(int(placement[1]))])

            try:
                startup = None
                if hide:
                    startup = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=subprocess.SW_HIDE)
                process = subprocess.Popen(argv, cwd=Paths.CWD, stdout=out, stderr=subprocess.STDOUT, startupinfo=startup)
                async with aiohttp.ClientSession(trust_env=False) as session:
                    async with asyncio.timeout(45):
                        while True:
                            if process.poll() is not None:
                                raise RuntimeError(f'SC2 client launch exited ({process.returncode}): {executable}')
                            try:
                                ws = await session.ws_connect(f'ws://127.0.0.1:{port}/sc2api', max_msg_size=64 * 1024 * 1024)
                                break
                            except aiohttp.ClientConnectorError:
                                await asyncio.sleep(0.2)
                    async with ws:
                        instance = Client(ws, process, port)
                        ping = await instance.request('ping', sc.RequestPing())
                        actual = {k: getattr(ping, k) for k in ('game_version', 'data_version', 'data_build', 'base_build')}
                        save(directory / f'{name}.version.json', actual)
                        for k, value in actual.items():
                            want = lock['client'].get(k)
                            if want is not None and want != value:
                                raise RuntimeError(f'SC2 {k}: expected {want}, got {value}')
                        if window_title or hide:
                            tag_sc2_window(process.pid, window_title or 'StarCraft II', hide=hide)
                        yield instance
            finally:
                if process is not None and process.poll() is None:
                    process.terminate()
                    with suppress(subprocess.TimeoutExpired):
                        process.wait(timeout=10)
                    if process.poll() is None:
                        process.kill()
                        with suppress(subprocess.TimeoutExpired):
                            process.wait(timeout=5)
    finally:
        portpicker.return_port(port)


def _install_local_map(map_path, map_data, map_sha256):
    relative_map = Path('LLMBattleground') / map_sha256 / map_path.name
    installed = Paths.MAPS / relative_map
    installed.parent.mkdir(parents=True, exist_ok=True)
    if not installed.exists():
        try:
            with installed.open('xb') as out:
                out.write(map_data)
        except FileExistsError:
            pass
    if digest(installed.read_bytes()) != map_sha256:
        raise RuntimeError(f'installed replay map checksum mismatch: {installed}')
    return relative_map


def _map_outcome_for_player(player_results, player_id):
    by_id = {p.player_id: sc.Result.Name(p.result) for p in player_results}
    if player_id not in by_id:
        return None, by_id
    outcome = {'Victory': 'win', 'Defeat': 'loss', 'Tie': 'draw'}[by_id[player_id]]
    return outcome, by_id


async def play(
    directory,
    policy,
    scenario=None,
    *,
    mirror=False,
    human_fullscreen=False,
    human_resolution=(1280, 720),
    human_placement=None,
    decision_interval_loops=DECISION_INTERVAL_LOOPS,
    decision_deadline_seconds=None,
    max_stale_loops=None,
    max_consecutive_failures=MAX_CONSECUTIVE_FAILURES,
    show_hud=True,
    print_guide=True,
    stop_event=None,
    metadata=None,
    poll_interval_seconds=DEFAULT_POLL_INTERVAL_SECONDS,
    human_exit_grace_seconds=DEFAULT_HUMAN_EXIT_GRACE_SECONDS,
    _client_factory=None,
    _install_map=True,
):
    """Launch a real local Human (native SC2 window) vs LLM Commander match in realtime mode.

    Contract:
    - Signature: `async play(directory, policy, scenario)` (extra options keyword-only).
    - Separate from automatic series (`arena.runner.match`) and turn-based league (`arena.league`).
    - Returns the `arena.runner.match` result structure (`manifest.json`, `result.json`,
      `events.jsonl`, `match.SC2Replay`) with outcome reported from the MODEL's perspective.
    - Human plays natively with mouse/keyboard and own fog-of-war; UI never plays the game;
      human input is NEVER forwarded to the LLM; stale/expired LLM replies are cut off.
    """
    validated_policy, is_ctrl = _validate_policy(policy)

    directory = Path(directory)
    directory.mkdir(parents=True)
    events = directory / 'events.jsonl'
    result = {
        'match_id': directory.name,
        'mode': HUMAN_MODE,
        'realtime': True,
        'ranked': False,
        'league_eligible': False,
        'league_exclusion_reason': LEAGUE_EXCLUSION_REASON,
        'perspective': 'model',
        'outcome': None,
        'status': 'arena_error',
        'reason': None,
        'game_loop': None,
        'replay': None,
        'samples': [],
    }

    stage = 'settings'
    replay_missing = True
    controller = None
    hud = None
    last_model_shown = None
    last_model_upgrades = None

    internal_stop = stop_event if stop_event is not None else asyncio.Event()
    loop_ref = asyncio.get_running_loop()

    def request_abort():
        loop_ref.call_soon_threadsafe(internal_stop.set)

    try:
        raw_s, lock, map_path, map_data = settings(scenario)
        s = dict(raw_s)
        if scenario is None:
            s['match_timeout_seconds'] = DEFAULT_HUMAN_MATCH_TIMEOUT_SECONDS
        s['step_loops'] = STEP_LOOPS
        s['mode'] = HUMAN_MODE
        s['realtime'] = True
        s['ranked'] = False
        s['league_eligible'] = False

        effective_deadline = (
            float(decision_deadline_seconds)
            if decision_deadline_seconds is not None
            else float(s.get('realtime_decision_deadline_seconds', DEFAULT_REALTIME_DECISION_DEADLINE_SECONDS))
        )

        if is_ctrl:
            controller = validated_policy
        else:
            controller = RealtimeCommanderController(
                validated_policy,
                decision_interval_loops=decision_interval_loops,
                decision_deadline_seconds=effective_deadline,
                max_stale_loops=max_stale_loops,
                max_consecutive_failures=max_consecutive_failures,
            )

        policy_info = controller.policy.manifest_info()
        model_label = str(policy_info.get('model') or policy_info.get('kind') or 'LLMCommander')
        model_display_name = _sanitize_player_name(model_label, default='LLMCommander')

        manifest = {
            'match_id': directory.name,
            'started_at': utc(),
            'scenario': s,
            'participant_start': None,
            'environment': lock,
            'source_sha256': None,
            'opponent_source_sha256': None,
            'trusted_opponent_sha256': None,
            'fault': None,
            'development': metadata,
            'commander': [controller.manifest_info(), None],
            'mode': HUMAN_MODE,
            'realtime': True,
            'ranked': False,
            'league_eligible': False,
            'league_exclusion_reason': LEAGUE_EXCLUSION_REASON,
            'opponent_type': 'human_native_window',
            'human_input_isolated': True,
            'model_side': 'a',
            'human_side': 'b',
            'mirror': bool(mirror),
            'controls': CONTROLS_GUIDE,
        }
        save(directory / 'manifest.json', manifest)

        if print_guide:
            print_instructions(
                match_id=directory.name,
                map_name=map_path.name,
                model_name=model_label,
                decision_deadline_seconds=controller.decision_deadline_seconds,
                max_stale_loops=controller.max_stale_loops,
            )

        if show_hud:
            hud = CompanionWindow(
                match_id=directory.name,
                map_name=map_path.name,
                model_name=model_label,
                decision_deadline_seconds=controller.decision_deadline_seconds,
                max_stale_loops=controller.max_stale_loops,
                on_abort=request_abort,
            )
            hud.start()

        stage = 'map_install'
        relative_map = (
            _install_local_map(map_path, map_data, s['map_sha256'])
            if _install_map
            else Path('LLMBattleground') / s['map_sha256'] / map_path.name
        )

        stage = 'clients'
        client_cm = _client_factory if _client_factory is not None else launch_sc2_client
        async with AsyncExitStack() as stack:
            model_client = await stack.enter_async_context(
                client_cm(
                    directory,
                    'model',
                    lock,
                    display_mode=0,
                    width=640,
                    height=360,
                    placement=(0, 0),
                    window_title=MODEL_WINDOW_TITLE,
                    hide=True,
                )
            )
            human_client = await stack.enter_async_context(
                client_cm(
                    directory,
                    'human',
                    lock,
                    display_mode=1 if human_fullscreen else 0,
                    width=human_resolution[0],
                    height=human_resolution[1],
                    placement=human_placement,
                    window_title=HUMAN_WINDOW_TITLE,
                )
            )

            ports = Portconfig.contiguous_ports()
            stack.callback(ports.clean)

            stage = 'create_join'
            if hud is not None:
                hud.update_status(phase='Создание локального realtime-матча...')

            async with asyncio.timeout(s['setup_timeout_seconds']):
                # Local map only (never battlenet_map_name), native fog for both sides, realtime=True!
                host_client = human_client if mirror else model_client
                create_req = sc.RequestCreateGame(
                    local_map=sc.LocalMap(map_path=relative_map.as_posix()),
                    player_setup=[
                        sc.PlayerSetup(type=sc.Participant),
                        sc.PlayerSetup(type=sc.Participant),
                    ],
                    disable_fog=False,
                    realtime=True,
                    random_seed=s['seed'],
                )
                await host_client.request('create_game', create_req)

                def _join(c, player_name):
                    return c.request(
                        'join_game',
                        sc.RequestJoinGame(
                            race=common.Terran,
                            player_name=player_name,
                            options=sc.InterfaceOptions(raw=True, score=False),
                            server_ports=sc.PortSet(game_port=ports.server[0], base_port=ports.server[1]),
                            client_ports=[sc.PortSet(game_port=p[0], base_port=p[1]) for p in ports.players],
                        ),
                    )

                model_join, human_join = await asyncio.gather(
                    _join(model_client, model_display_name),
                    _join(human_client, 'Human'),
                )
                model_player_id = int(model_join.player_id)
                human_player_id = int(human_join.player_id)
                if sorted((model_player_id, human_player_id)) != [1, 2]:
                    raise RuntimeError(f'unexpected player IDs: model={model_player_id}, human={human_player_id}')
                if _client_factory is None:
                    tag_sc2_window(model_client.process.pid, MODEL_WINDOW_TITLE, hide=True)
                    tag_sc2_window(human_client.process.pid, HUMAN_WINDOW_TITLE)

                # Query map info, static data, and initial observation strictly from the MODEL client.
                info = await model_client.request('game_info', sc.RequestGameInfo())
                p = info.start_raw.playable_area
                bounds = [p.p0.x, p.p0.y, p.p1.x, p.p1.y]
                data = await model_client.request('data', sc.RequestData(unit_type_id=True))
                structures = {u.unit_id for u in data.units if 8 in u.attributes}

                model_raw_obs = await model_client.request('observation', sc.RequestObservation(disable_fog=False))
                base = next(
                    u for u in model_raw_obs.observation.raw_data.units
                    if u.alliance == raw.Self and u.unit_type == UnitTypeId.COMMANDCENTER.value
                )
                model_start = [base.pos.x, base.pos.y]
                if model_start not in s['starts']:
                    raise RuntimeError(f'unexpected model start: {model_start} not in {s["starts"]}')
                participant_start = s['starts'].index(model_start)
                human_start = s['starts'][1 - participant_start]

                position_player_ids = [None, None]
                position_player_ids[participant_start] = model_player_id
                position_player_ids[1 - participant_start] = human_player_id

                manifest.update(
                    participant_start=participant_start,
                    player_ids=[model_player_id, human_player_id],
                    starts=[model_start, human_start],
                    participant_id=model_player_id,
                    opponent_player_id=human_player_id,
                    model_player_id=model_player_id,
                    human_player_id=human_player_id,
                    bounds=bounds,
                    position_player_ids=position_player_ids,
                )
                save(directory / 'manifest.json', manifest)

                controller.bind(
                    match_id=directory.name,
                    directory=directory,
                    side='a',
                    player_id=model_player_id,
                    start=model_start,
                    starts=s['starts'],
                    bounds=bounds,
                )
                log(
                    events,
                    'commander_loaded',
                    side='a',
                    player_id=model_player_id,
                    start=model_start,
                    info=controller.manifest_info(),
                )

            stage = 'play'
            result['game_loop'] = int(model_raw_obs.observation.game_loop)
            log(
                events,
                'match_started',
                game_loop=result['game_loop'],
                mode=HUMAN_MODE,
                realtime=True,
                model_player_id=model_player_id,
                human_player_id=human_player_id,
            )
            if hud is not None:
                hud.update_status(phase='Идёт партия (играйте в окне StarCraft II)', game_loop=result['game_loop'])

            player_log = directory / f'player-{model_player_id}.jsonl'
            next_exec_loop = 0
            last_report = -224
            model_interrupted = False
            human_exited_at = None
            first_tick = True
            match_clock = asyncio.timeout(s['match_timeout_seconds'])

            try:
                async with match_clock:
                    while True:
                        if internal_stop.is_set():
                            result.update(status='aborted', reason='user_aborted')
                            break

                        now = loop_ref.time()
                        human_alive = human_client.process.poll() is None
                        if not human_alive and human_exited_at is None:
                            human_exited_at = now
                            log(
                                events,
                                'human_client_exited',
                                game_loop=result['game_loop'],
                                returncode=human_client.process.returncode,
                            )

                        if not first_tick:
                            try:
                                model_raw_obs = await model_client.request(
                                    'observation', sc.RequestObservation(disable_fog=False),
                                )
                            except (RuntimeError, aiohttp.ClientError, aiohttp.WSMessageTypeError):
                                if human_client.process.poll() is None:
                                    raise
                                result.update(status='aborted', reason='human_window_closed')
                                break
                        first_tick = False

                        if model_raw_obs.player_result:
                            outcome, player_results = _map_outcome_for_player(model_raw_obs.player_result, model_player_id)
                            if outcome is None:
                                raise RuntimeError(f'missing model outcome in player_result: {player_results}')
                            result.update(status='completed', outcome=outcome, reason='game_result', player_results=player_results)
                            if not model_raw_obs.observation.HasField('raw_data'):
                                break
                        elif human_exited_at is not None and now - human_exited_at >= human_exit_grace_seconds:
                            result.update(status='aborted', reason='human_window_closed')
                            break

                        model_obs = model_raw_obs.observation
                        current_loop = int(model_obs.game_loop)
                        result['game_loop'] = current_loop
                        model_shown = view(model_obs, model_start, s['starts'], bounds)
                        model_upgrades = sorted(model_obs.raw_data.player.upgrade_ids)
                        last_model_shown, last_model_upgrades = model_shown, model_upgrades

                        if current_loop >= last_report + 224 or model_raw_obs.player_result:
                            row = sample(model_shown, structures)
                            result['samples'].append(dict(game_loop=current_loop, **row))
                            log(events, 'observation', game_loop=current_loop, sides=[row])
                            log(player_log, 'sample', game_loop=current_loop, **row)
                            last_report = current_loop

                        if result['status'] == 'completed':
                            break
                        if human_exited_at is not None:
                            await asyncio.sleep(poll_interval_seconds)
                            continue

                        if hud is not None:
                            st = controller.realtime_stats()
                            expired_total = (
                                st['rounds_expired_wall_timeout']
                                + st['rounds_rejected_stale']
                                + st['rounds_superseded']
                            )
                            hud.update_status(
                                game_loop=current_loop,
                                rounds_started=st['rounds_started'],
                                rounds_expired=expired_total,
                            )

                        if current_loop >= s['max_game_loop']:
                            result.update(status='completed', outcome='draw', reason='game_loop_limit')
                            break

                        # Always check in-flight LLM expiry/completion promptly, even between 8-loop ticks.
                        if current_loop < next_exec_loop:
                            controller.poll_decision(model_shown, model_upgrades)
                            await asyncio.sleep(poll_interval_seconds)
                            continue

                        # Execute one non-blocking 8-loop Commander tick and send actions ONLY to model_client.
                        proposed = await controller.step_realtime(model_shown, upgrades=model_upgrades)
                        cmds = actions(proposed, model_shown)
                        if cmds:
                            try:
                                reply = await model_client.request('action', sc.RequestAction(actions=cmds))
                            except RuntimeError as exc:
                                if str(exc) not in GAME_ENDED_ON_ACTION:
                                    raise
                                # Native surrender can land between the observation and the action.
                                await asyncio.sleep(poll_interval_seconds)
                                continue
                            log(
                                player_log,
                                'actions',
                                game_loop=current_loop,
                                commands=[
                                    {
                                        'ability': a.action_raw.unit_command.ability_id,
                                        'unit_tags': list(a.action_raw.unit_command.unit_tags),
                                        'queue': a.action_raw.unit_command.queue_command,
                                        'point': [
                                            a.action_raw.unit_command.target_world_space_pos.x,
                                            a.action_raw.unit_command.target_world_space_pos.y,
                                        ] if a.action_raw.unit_command.HasField('target_world_space_pos') else None,
                                        'target': a.action_raw.unit_command.target_unit_tag or None,
                                    }
                                    for a in cmds
                                ],
                                results=list(reply.result),
                            )
                            controller.on_action_results(current_loop, list(reply.result))
                        else:
                            controller.on_action_results(current_loop, [])

                        next_exec_loop = current_loop + STEP_LOOPS
                        await asyncio.sleep(poll_interval_seconds)

            except ParticipantError as exc:
                result.update(status='participant_error', outcome='loss', technical_side='a', reason=str(exc))
            except TimeoutError:
                if not match_clock.expired():
                    raise
                model_interrupted = True
                result.update(status='aborted', reason='match_timeout')
            except (asyncio.CancelledError, KeyboardInterrupt):
                model_interrupted = True
                result.update(status='aborted', reason='user_aborted')

            if result['status'] == 'aborted':
                log(events, 'match_aborted', game_loop=result['game_loop'], reason=result['reason'])
            await controller.cancel_inflight()
            controller.finalize(
                game_loop=result['game_loop'],
                status=result['status'],
                outcome=result['outcome'],
                reason=result['reason'],
                shown=last_model_shown,
                upgrades=last_model_upgrades,
            )

            stage = 'replay'
            result['realtime_stats'] = controller.realtime_stats()
            result['finished_at'] = utc()
            save(directory / 'result.json', result)

            if hud is not None:
                hud.update_status(
                    phase='Завершено — сохранение реплея',
                    game_loop=result['game_loop'],
                    note=f"{result['status']} / model={result['outcome']}",
                )

            if result['game_loop'] is not None and result['status'] in ('completed', 'participant_error', 'aborted'):
                replay_errors = []
                for candidate_name, candidate_client in (('model', model_client), ('human', human_client)):
                    if candidate_name == 'model' and model_interrupted:
                        continue  # A cancelled SC2 request can leave an unread response on this socket.
                    if candidate_client.process.poll() is not None:
                        continue
                    try:
                        replay = await candidate_client.request('save_replay', sc.RequestSaveReplay())
                        if not replay.data.startswith(b'MPQ'):
                            raise RuntimeError(f'SC2 ({candidate_name}) returned no MPQ replay')
                        tmp = directory / 'match.SC2Replay.tmp'
                        tmp.write_bytes(replay.data)
                        tmp.replace(directory / 'match.SC2Replay')
                        replay_missing = False
                        result.update(
                            replay='match.SC2Replay',
                            replay_sha256=digest(replay.data),
                            replay_partial=result['reason'] != 'game_result',
                        )
                        break
                    except Exception as exc:
                        replay_errors.append(f'{candidate_name}: {type(exc).__name__}: {exc}')
                if replay_missing:
                    result['replay_error'] = '; '.join(replay_errors) or 'no connected SC2 client available'
                save(directory / 'result.json', result)

            # Best-effort leave_game before quitting processes.
            for c in (model_client, human_client):
                if c.process.poll() is None and not (c is model_client and model_interrupted):
                    with suppress(Exception):
                        await asyncio.wait_for(c.request('leave_game', sc.RequestLeaveGame()), timeout=2.0)

    except (asyncio.CancelledError, KeyboardInterrupt):
        if 'finished_at' not in result:
            result.update(status='aborted', reason='user_aborted', finished_at=utc())
        save(directory / 'result.json', result)
    except Exception as exc:
        if controller is not None:
            with suppress(Exception):
                await controller.cancel_inflight()
        if 'finished_at' in result:
            result['finalization_error'] = f'{stage}: {type(exc).__name__}: {exc}'
        else:
            result.update(
                status='arena_error',
                outcome=None,
                reason=f'{stage}: {type(exc).__name__}: {exc}',
                finished_at=utc(),
            )
            if controller is not None:
                result['realtime_stats'] = controller.realtime_stats()
                with suppress(Exception):
                    controller.finalize(
                        game_loop=result['game_loop'],
                        status='arena_error',
                        outcome=None,
                        reason=result['reason'],
                    )
        save(directory / 'result.json', result)
    finally:
        if hud is not None:
            hud.close()

    log(events, 'match_finished', **{k: v for k, v in result.items() if k != 'samples'}, replay_missing=replay_missing)
    return result


def _parse_resolution(raw_value):
    parts = str(raw_value).lower().split('x')
    if len(parts) != 2:
        raise argparse.ArgumentTypeError('resolution must be WxH, e.g. 1280x720')
    w, h = int(parts[0]), int(parts[1])
    if w < 640 or h < 480:
        raise argparse.ArgumentTypeError('resolution must be at least 640x480')
    return (w, h)


def _build_policy_from_args(args):
    if args.policy == 'baseline':
        return ScriptedBaselineCommander(name=args.model or 'scripted_terran_v1')
    if args.policy == 'llm':
        return OpenAICompatibleCommander(
            model=args.model or 'gpt-compatible',
            base_url=args.api_base,
            api_key_env=args.api_key_env,
        )
    raise ValueError(f'unsupported policy: {args.policy}')


def main():
    parser = argparse.ArgumentParser(
        description='Local interactive Human (native SC2 window) vs LLM Commander realtime runner (unranked).'
    )
    parser.add_argument('run', nargs='?', type=Path, help='Parent directory (e.g. runs/human) for match artifacts')
    parser.add_argument('--check', action='store_true', help='Run offline preparation/preflight check without starting SC2')
    parser.add_argument('--preview-ui', action='store_true', help='Open brief non-focus-stealing read-only companion HUD preview')
    parser.add_argument('--preview-seconds', type=float, default=1.5, help='Auto-close duration for --preview-ui')
    parser.add_argument('--policy', choices=['baseline', 'llm'], default='baseline')
    parser.add_argument('--model', default=None, help='Model name (or baseline label)')
    parser.add_argument('--api-base', default=None, help='OpenAI-compatible base URL when --policy llm')
    parser.add_argument('--api-key-env', default='SC2_COMMANDER_API_KEY')
    parser.add_argument('--seed', type=int, default=None)
    parser.add_argument('--mirror', action='store_true', help='Swap host/guest start assignment')
    parser.add_argument('--fullscreen', action='store_true', help='Launch human SC2 window fullscreen')
    parser.add_argument('--resolution', type=_parse_resolution, default=(1280, 720), help='Human SC2 window WxH (default 1280x720)')
    parser.add_argument('--decision-deadline', type=float, default=DEFAULT_REALTIME_DECISION_DEADLINE_SECONDS)
    parser.add_argument('--max-stale-loops', type=int, default=None)
    parser.add_argument('--max-game-loop', type=int, default=MAX_GAME_LOOP)
    parser.add_argument('--match-timeout', type=int, default=DEFAULT_HUMAN_MATCH_TIMEOUT_SECONDS)
    parser.add_argument('--no-hud', action='store_true', help='Disable read-only companion status window')
    args = parser.parse_args()

    if args.preview_ui:
        import json
        info = preview_window(seconds=args.preview_seconds)
        print(json.dumps(info, ensure_ascii=False))
        return 0 if info.get('started') else 1

    if args.check:
        import json
        try:
            policy = _build_policy_from_args(args)
        except ValueError as exc:
            parser.error(str(exc))
        report = preflight_check(policy=policy)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report['ready'] else 1

    if args.run is None:
        parser.error('run directory is required unless --check or --preview-ui is set')

    import json
    policy = _build_policy_from_args(args)
    scen = human_scenario(
        seed=args.seed,
        max_game_loop=args.max_game_loop,
        match_timeout_seconds=args.match_timeout,
        decision_deadline_seconds=args.decision_deadline,
    )
    match_dir = args.run / ('human-' + uuid.uuid4().hex[:12])
    result = asyncio.run(
        play(
            match_dir,
            policy,
            scen,
            mirror=args.mirror,
            human_fullscreen=args.fullscreen,
            human_resolution=args.resolution,
            decision_deadline_seconds=args.decision_deadline,
            max_stale_loops=args.max_stale_loops,
            show_hud=not args.no_hud,
        )
    )
    print(json.dumps({k: v for k, v in result.items() if k != 'samples'}, ensure_ascii=False))
    return int(result['status'] not in ('completed', 'aborted'))


if __name__ == '__main__':
    raise SystemExit(main())
