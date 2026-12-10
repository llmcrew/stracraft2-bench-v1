import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from s2clientprotocol import raw_pb2 as raw, sc2api_pb2 as sc

from arena.gateway import ParticipantError
from arena.human.controller import RealtimeCommanderController
from arena.human.ui import CONTROLS_GUIDE, CompanionWindow, format_instructions
from arena.human_match import (
    HUMAN_MODE,
    LEAGUE_EXCLUSION_REASON,
    human_scenario,
    play,
    preflight_check,
)
from arena.runner import digest
from tracks.commander.baseline import ScriptedBaselineCommander
from tracks.commander.llm import OpenAICompatibleCommander
from tracks.commander.schema import validate_dataset_row


class FakeProcess:
    def __init__(self):
        self.returncode = None
        self.pid = 424242

    def poll(self):
        return self.returncode

    def exit(self, code=0):
        self.returncode = code


class FakeSC2Client:
    """In-memory mock of a local SC2 client supporting realtime=True progression."""

    def __init__(self, name, *, player_id, start_pos, enemy_start_pos, script=None):
        self.name = name
        self.player_id = player_id
        self.start_pos = list(start_pos)
        self.enemy_start_pos = list(enemy_start_pos)
        self.process = FakeProcess()
        self.calls = []
        self.game_loop = 0
        self.script = script or {}
        self.obs_count = 0
        self.left_game = False
        self.quit_called = False

    async def request(self, key, payload):
        self.calls.append((key, payload))
        if key == 'step':
            raise AssertionError('RequestStep MUST NEVER be sent in realtime=True human mode!')
        if key == 'create_game':
            return sc.ResponseCreateGame()
        if key == 'join_game':
            return sc.ResponseJoinGame(player_id=self.player_id)
        if key == 'game_info':
            info = sc.ResponseGameInfo()
            info.start_raw.playable_area.p0.x = 8
            info.start_raw.playable_area.p0.y = 8
            info.start_raw.playable_area.p1.x = 136
            info.start_raw.playable_area.p1.y = 152
            return info
        if key == 'data':
            data = sc.ResponseData()
            cc = data.units.add(unit_id=18)
            cc.attributes.append(8)
            depot = data.units.add(unit_id=19)
            depot.attributes.append(8)
            return data
        if key == 'observation':
            self.obs_count += 1
            on_obs = self.script.get('on_observation')
            if callable(on_obs):
                on_obs(self)
            return self._build_observation()
        if key == 'action':
            if self.script.get('action_after_end'):
                raise RuntimeError("SC2 action: ['Not supported if game has already ended']")
            return sc.ResponseAction(result=[1 for _ in payload.actions])
        if key == 'save_replay':
            return sc.ResponseSaveReplay(data=b'MPQ\x1aFAKE-HUMAN-REALTIME-REPLAY-BYTES')
        if key == 'leave_game':
            self.left_game = True
            return sc.ResponseLeaveGame()
        if key == 'quit':
            self.quit_called = True
            return sc.ResponseQuit()
        raise AssertionError(f'unexpected SC2 request: {key}')

    def _build_observation(self):
        resp = sc.ResponseObservation()
        obs = resp.observation
        obs.game_loop = int(self.game_loop)
        obs.player_common.minerals = int(self.script.get('minerals', 200))
        obs.player_common.vespene = int(self.script.get('vespene', 0))
        obs.player_common.food_used = 12
        obs.player_common.food_cap = 15
        obs.player_common.food_workers = 12
        obs.player_common.food_army = 0

        # Own Command Center + SCV + mineral patch
        cc = obs.raw_data.units.add(
            alliance=raw.Self, tag=100 + self.player_id, unit_type=18,
            display_type=raw.Visible, build_progress=1.0, health=1500.0,
        )
        cc.pos.x, cc.pos.y = self.start_pos[0], self.start_pos[1]
        scv = obs.raw_data.units.add(
            alliance=raw.Self, tag=200 + self.player_id, unit_type=45,
            display_type=raw.Visible, build_progress=1.0, health=45.0,
        )
        scv.pos.x, scv.pos.y = self.start_pos[0] + 2.0, self.start_pos[1] + 2.0
        mineral = obs.raw_data.units.add(
            alliance=raw.Neutral, tag=900, unit_type=341,
            display_type=raw.Visible, build_progress=1.0, health=10000.0,
            mineral_contents=1500,
        )
        mineral.pos.x, mineral.pos.y = self.start_pos[0] - 6.0, self.start_pos[1]

        # Hidden enemy unit in fog (must NEVER be exposed to LLM!)
        hidden_enemy = obs.raw_data.units.add(
            alliance=raw.Enemy, tag=999, unit_type=27,
            display_type=raw.Hidden, build_progress=1.0, health=1250.0,
        )
        hidden_enemy.pos.x, hidden_enemy.pos.y = self.enemy_start_pos[0], self.enemy_start_pos[1]

        # Model-side observations can include chat sent by the human.
        resp.chat.add(player_id=3 - self.player_id, message='HUMAN_SECRET_CHAT_INPUT_DO_NOT_LEAK')

        terminal_loop = self.script.get('terminal_loop')
        if terminal_loop is not None and self.game_loop >= terminal_loop:
            model_res = self.script.get('model_result', sc.Victory)
            human_res = sc.Defeat if model_res == sc.Victory else (sc.Victory if model_res == sc.Defeat else sc.Tie)
            model_pid = self.script.get('model_player_id', 1)
            human_pid = 2 if model_pid == 1 else 1
            resp.player_result.add(player_id=model_pid, result=model_res)
            resp.player_result.add(player_id=human_pid, result=human_res)
            if self.script.get('action_after_end'):
                resp.ClearField('observation')

        return resp


class StubPolicy:
    def __init__(self, responses, *, name='stub_llm_commander'):
        self.responses = list(responses)
        self.name = name
        self.calls = []

    def manifest_info(self):
        return {'kind': 'openai_compatible', 'model': self.name, 'prompt_sha256': 'stub-hash'}

    async def decide(self, request):
        self.calls.append(request)
        if not self.responses:
            return {'orders': []}
        nxt = self.responses.pop(0)
        if callable(nxt):
            res = nxt(request)
            return (await res) if asyncio.iscoroutine(res) else res
        return nxt


def _make_shown(game_loop=0, *, minerals=200, units=None):
    default_units = [
        {'tag': 1, 'type': 18, 'alliance': 'Self', 'x': 114.5, 'y': 25.5, 'health': 1500.0, 'build': 1.0, 'orders': [], 'energy': 0.0, 'addon': 0, 'assigned': 0, 'ideal': 0},
        {'tag': 10, 'type': 45, 'alliance': 'Self', 'x': 116.5, 'y': 27.5, 'health': 45.0, 'build': 1.0, 'orders': [], 'energy': 0.0, 'addon': 0, 'assigned': 0, 'ideal': 0},
        {'tag': 900, 'type': 341, 'alliance': 'Neutral', 'x': 108.5, 'y': 25.5, 'health': 10000.0, 'build': 1.0, 'mineral_contents': 1500, 'vespene_contents': 0},
    ]
    return {
        'game_loop': game_loop,
        'start': [114.5, 25.5],
        'starts': [[114.5, 25.5], [29.5, 134.5]],
        'bounds': [8.0, 8.0, 136.0, 152.0],
        'minerals': minerals,
        'vespene': 0,
        'food_used': 12,
        'food_cap': 15,
        'food_workers': 12,
        'food_army': 0,
        'units': default_units if units is None else list(units),
    }


class HumanMatchTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        os.environ.get('SC2PATH') or Path(r'C:\Program Files (x86)\StarCraft II\Versions').exists(),
        'requires local StarCraft II installation',
    )
    def test_preflight_check_real_environment_and_policy_dry_readiness(self):
        baseline = ScriptedBaselineCommander()
        report = preflight_check(policy=baseline)
        self.assertTrue(report['ready'], msg=f"preflight errors: {report['errors']}")
        self.assertEqual(report['mode'], HUMAN_MODE)
        self.assertTrue(report['realtime'])
        self.assertFalse(report['ranked'])
        self.assertFalse(report['league_eligible'])
        self.assertEqual(report['league_exclusion_reason'], LEAGUE_EXCLUSION_REASON)
        self.assertTrue(report['checks']['environment_lock']['ok'])
        self.assertTrue(report['checks']['map']['local_only_no_battlenet'])
        self.assertTrue(report['checks']['sc2_executable']['ok'])
        self.assertTrue(report['checks']['local_ports']['ok'])
        self.assertFalse(report['checks']['companion_ui']['gameplay_control'])
        self.assertTrue(report['unverified_without_human'])

        # Dry LLM readiness check without API key must fail safely without network calls.
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('TEST_MISSING_HUMAN_KEY', None)
            llm = OpenAICompatibleCommander(
                model='dry-check-model',
                base_url='https://api.example.invalid/v1',
                api_key_env='TEST_MISSING_HUMAN_KEY',
            )
            llm_report = preflight_check(policy=llm)
            self.assertFalse(llm_report['ready'])
            self.assertFalse(llm_report['checks']['policy']['ok'])
            self.assertIn('TEST_MISSING_HUMAN_KEY', llm_report['errors'][0])

    async def test_play_contract_realtime_native_isolation_and_model_perspective_outcomes(self):
        for expected_sc2_result, expected_outcome in ((sc.Victory, 'win'), (sc.Defeat, 'loss')):
            with self.subTest(expected_outcome=expected_outcome), tempfile.TemporaryDirectory() as tmp:
                match_dir = Path(tmp) / f'human-{expected_outcome}'
                raced_end = expected_outcome == 'loss'
                scen = human_scenario(match_timeout_seconds=30, decision_deadline_seconds=5.0)
                starts = scen['starts']
                created_clients = {}

                def advance_on_obs(client):
                    # First obs returns loop 0, subsequent model observations advance by 8 loops in realtime.
                    if client.name == 'model' and client.obs_count > 1:
                        client.game_loop += 8

                @asynccontextmanager
                async def fake_factory(directory, name, lock, **kwargs):
                    is_model = (name == 'model')
                    c = FakeSC2Client(
                        name,
                        player_id=1 if is_model else 2,
                        start_pos=starts[0] if is_model else starts[1],
                        enemy_start_pos=starts[1] if is_model else starts[0],
                        script={
                            'on_observation': advance_on_obs,
                            'terminal_loop': 8 if raced_end else 32,
                            'model_result': expected_sc2_result,
                            'model_player_id': 1,
                            'action_after_end': raced_end,
                        },
                    )
                    created_clients[name] = c
                    yield c

                rationale = 'Grow the opening economy before investing in production.'
                content = json.dumps({
                    'orders': [{'order_id': 'econ-0', 'type': 'set_economy', 'target_scvs': 16, 'gas_workers': 0}],
                    'rationale': rationale,
                })
                reasoning = {'source': 'reasoning_content', 'text': 'HUMAN_MATCH_PROVIDER_ONLY', 'truncated': False}
                policy = StubPolicy([{'raw_payload': content, 'provider_reasoning': reasoning}])

                # Exact 3-arg contract: play(directory, policy, scenario) (+ test hooks via kwargs)
                result = await play(
                    match_dir,
                    policy,
                    scen,
                    show_hud=False,
                    print_guide=False,
                    poll_interval_seconds=0.001,
                    _client_factory=fake_factory,
                    _install_map=False,
                )

                # Result structure matches arena.runner.match from MODEL perspective
                self.assertEqual(result['match_id'], match_dir.name)
                self.assertEqual(result['status'], 'completed')
                self.assertEqual(result['outcome'], expected_outcome)
                self.assertEqual(result['reason'], 'game_result')
                self.assertEqual(result['perspective'], 'model')
                self.assertEqual(result['game_loop'], 0 if raced_end else 32)
                self.assertEqual(result['player_results'][1], sc.Result.Name(expected_sc2_result))
                self.assertEqual(result['replay'], 'match.SC2Replay')
                self.assertTrue((match_dir / 'match.SC2Replay').is_file())
                self.assertEqual(result['replay_sha256'], digest((match_dir / 'match.SC2Replay').read_bytes()))
                self.assertFalse(result['replay_partial'])

                # Explicit league exclusion flags in both manifest.json and result.json
                manifest = json.loads((match_dir / 'manifest.json').read_text(encoding='utf-8'))
                saved_result = json.loads((match_dir / 'result.json').read_text(encoding='utf-8'))
                for doc in (manifest, saved_result):
                    self.assertEqual(doc['mode'], HUMAN_MODE)
                    self.assertTrue(doc['realtime'])
                    self.assertFalse(doc['ranked'])
                    self.assertFalse(doc['league_eligible'])
                    self.assertEqual(doc['league_exclusion_reason'], LEAGUE_EXCLUSION_REASON)
                self.assertEqual(manifest['participant_id'], 1)
                self.assertEqual(manifest['human_player_id'], 2)
                self.assertTrue(manifest['human_input_isolated'])

                # Verify native SC2 realtime protocol invariants
                model_client = created_clients['model']
                human_client = created_clients['human']

                create_calls = [p for k, p in model_client.calls if k == 'create_game']
                self.assertEqual(len(create_calls), 1)
                self.assertTrue(create_calls[0].realtime)
                self.assertFalse(create_calls[0].disable_fog)
                self.assertTrue(create_calls[0].HasField('local_map'))
                self.assertFalse(create_calls[0].HasField('battlenet_map_name'))

                self.assertNotIn('step', [key for key, _ in model_client.calls])
                self.assertEqual([key for key, _ in human_client.calls], ['join_game', 'leave_game'])
                self.assertTrue(any(k == 'action' for k, _ in model_client.calls))

                # Human input / chat / fogged enemy units NEVER enter LLM request!
                self.assertEqual(len(policy.calls), 1)
                req_dump = json.dumps(policy.calls[0], ensure_ascii=False)
                self.assertNotIn('HUMAN_SECRET_CHAT_INPUT', req_dump)
                self.assertEqual(policy.calls[0]['observation']['visible_enemies'], [])

                # Dataset rows written by CommanderController.finalize validate cleanly
                dataset_path = match_dir / 'commander-dataset-player-1.jsonl'
                self.assertTrue(dataset_path.is_file())
                dataset_text = dataset_path.read_text(encoding='utf-8')
                rows = [json.loads(line) for line in dataset_text.splitlines()]
                self.assertEqual(len(rows), 1)
                self.assertTrue(validate_dataset_row(rows[0]))
                self.assertEqual(rows[0]['schema_version'], 'commander_decision_row.v2')
                self.assertEqual(rows[0]['commander_decision']['rationale'], rationale)
                self.assertNotIn('HUMAN_MATCH_PROVIDER_ONLY', dataset_text)
                self.assertNotIn('raw_payload', dataset_text)

                events = [json.loads(line) for line in (match_dir / 'commander-player-1.jsonl').read_text(encoding='utf-8').splitlines()]
                decision = next(e for e in events if e['event'] == 'decision_recorded')
                self.assertEqual(decision['rationale'], rationale)
                self.assertEqual(decision['provider_reasoning'], reasoning)
                self.assertEqual(decision['raw_payload'], content)

    async def test_realtime_nonblocking_execution_and_wall_clock_stale_cutoff(self):
        slow_cancelled = False
        gate = asyncio.Event()
        wall_time = 100.0

        async def slow_policy(_req):
            nonlocal slow_cancelled
            try:
                await gate.wait()
                return {'orders': [{'order_id': 'late-rax', 'type': 'build', 'item': 'barracks'}]}
            except asyncio.CancelledError:
                slow_cancelled = True
                raise

        policy = StubPolicy([
            {'orders': [{'order_id': 'econ-0', 'type': 'set_economy', 'target_scvs': 16, 'gas_workers': 0}]},
            slow_policy,
        ])

        with tempfile.TemporaryDirectory() as tmp, mock.patch('arena.human.controller.monotonic', lambda: wall_time):
            root = Path(tmp)
            ctrl = RealtimeCommanderController(policy, decision_deadline_seconds=0.04, max_stale_loops=336)
            ctrl.bind(
                match_id='m-rt-wall', directory=root, side='a', player_id=1,
                start=[114.5, 25.5], starts=[[114.5, 25.5], [29.5, 134.5]], bounds=[8, 8, 136, 152],
            )

            # Round 0 fast response -> econ-0 active
            cmds0 = await ctrl.step_realtime(_make_shown(0, minerals=150))
            self.assertIn(524, [c['ability'] for c in cmds0])
            ctrl.on_action_results(0, [1 for _ in cmds0])

            # The executor completes while the policy still waits for a signal.
            cmds336 = await asyncio.wait_for(ctrl.step_realtime(_make_shown(336, minerals=150)), timeout=3)
            self.assertIn(524, [c['ability'] for c in cmds336])
            self.assertTrue(ctrl.realtime_stats()['inflight'])

            wall_time += 0.06
            cmds344 = await ctrl.step_realtime(_make_shown(344, minerals=150))
            await asyncio.sleep(0)
            self.assertTrue(slow_cancelled)
            self.assertFalse(ctrl.realtime_stats()['inflight'])
            self.assertNotIn('late-rax', ctrl.orders_by_id)
            self.assertIn(524, [c['ability'] for c in cmds344])
            self.assertEqual(ctrl.realtime_stats()['rounds_expired_wall_timeout'], 1)
            self.assertEqual(ctrl.consecutive_failures, 1)

            journal = [json.loads(line) for line in (root / 'commander-player-1.jsonl').read_text(encoding='utf-8').splitlines()]
            stale_events = [e for e in journal if e['event'] == 'stale_decision_ignored']
            self.assertEqual(len(stale_events), 1)
            self.assertEqual(stale_events[0]['stale_reason'], 'wall_deadline_exceeded')

    async def test_realtime_stale_game_loop_cutoff_round_mismatch_and_supersede(self):
        gate_r0 = asyncio.Event()
        gate_r1 = asyncio.Event()

        async def gated_r0(_req):
            await gate_r0.wait()
            return {'orders': [{'order_id': 'stale-loop-depot', 'type': 'build', 'item': 'supply_depot'}]}

        async def wrong_id_r1(_req):
            return {
                'round_id': 'wrong-round-id',
                'game_loop': 0,
                'raw_payload': json.dumps({'orders': [{'order_id': 'wrong-id-depot', 'type': 'build', 'item': 'supply_depot'}]}),
            }

        async def never_finishes_r2(_req):
            await gate_r1.wait()
            return {'orders': [{'order_id': 'superseded-depot', 'type': 'build', 'item': 'supply_depot'}]}

        policy = StubPolicy([gated_r0, wrong_id_r1, never_finishes_r2])
        ctrl = RealtimeCommanderController(
            policy,
            decision_interval_loops=336,
            decision_deadline_seconds=10.0,
            max_stale_loops=80,
            max_consecutive_failures=None,
        )
        ctrl.bind(
            match_id='m-rt-stale', directory=None, side='a', player_id=1,
            start=[114.5, 25.5], starts=[[114.5, 25.5], [29.5, 134.5]], bounds=[8, 8, 136, 152],
        )

        # Round 0 launched at loop 0; finishes after game advances to loop 96 (> max_stale_loops=80)
        await ctrl.step_realtime(_make_shown(0, minerals=200))
        gate_r0.set()
        await asyncio.sleep(0)
        await ctrl.step_realtime(_make_shown(96, minerals=200))
        self.assertNotIn('stale-loop-depot', ctrl.orders_by_id)
        self.assertEqual(ctrl.realtime_stats()['rounds_rejected_stale'], 1)

        # Round 1 at loop 336 returns mismatched round_id -> rejected as stale!
        await ctrl.step_realtime(_make_shown(336, minerals=200))
        self.assertNotIn('wrong-id-depot', ctrl.orders_by_id)
        self.assertEqual(ctrl.realtime_stats()['rounds_rejected_stale'], 2)

        # Round 2 at loop 672 still running when loop 1008 boundary arrives -> superseded!
        await ctrl.step_realtime(_make_shown(672, minerals=200))
        self.assertIsNotNone(ctrl._inflight)
        await ctrl.step_realtime(_make_shown(1008, minerals=200))
        self.assertNotIn('superseded-depot', ctrl.orders_by_id)
        self.assertEqual(ctrl.realtime_stats()['rounds_superseded'], 1)
        await ctrl.cancel_inflight()

    async def test_three_consecutive_realtime_timeouts_forfeit_model(self):
        async def always_slow(_req):
            await asyncio.sleep(0.5)
            return {'orders': []}

        policy = StubPolicy([always_slow, always_slow, always_slow])
        with tempfile.TemporaryDirectory() as tmp:
            match_dir = Path(tmp) / 'human-timeout-forfeit'
            scen = human_scenario(match_timeout_seconds=30, decision_deadline_seconds=0.02)
            starts = scen['starts']
            created = {}

            def advance_on_obs(client):
                if client.name == 'model' and client.obs_count > 1:
                    client.game_loop += 112

            @asynccontextmanager
            async def fake_factory(directory, name, lock, **kwargs):
                is_model = (name == 'model')
                c = FakeSC2Client(
                    name,
                    player_id=1 if is_model else 2,
                    start_pos=starts[0] if is_model else starts[1],
                    enemy_start_pos=starts[1] if is_model else starts[0],
                    script={'on_observation': advance_on_obs},
                )
                created[name] = c
                yield c

            result = await play(
                match_dir,
                policy,
                scen,
                decision_deadline_seconds=0.02,
                show_hud=False,
                print_guide=False,
                poll_interval_seconds=0.015,
                _client_factory=fake_factory,
                _install_map=False,
            )

            self.assertEqual(result['status'], 'participant_error')
            self.assertEqual(result['outcome'], 'loss')
            self.assertEqual(result['technical_side'], 'a')
            self.assertTrue(created['model'].left_game)
            self.assertEqual(result['replay'], 'match.SC2Replay')
            self.assertTrue(result['replay_partial'])
            self.assertFalse(result['league_eligible'])

    async def test_human_window_closed_and_user_abort_save_partial_artifacts(self):
        for case in ('window_closed', 'user_aborted'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                match_dir = Path(tmp) / f'human-{case}'
                scen = human_scenario(match_timeout_seconds=30, decision_deadline_seconds=5.0)
                starts = scen['starts']
                stop_event = asyncio.Event()
                created = {}

                def advance_on_obs(client):
                    if client.name == 'model' and client.obs_count > 1:
                        client.game_loop += 8
                        if client.game_loop == 24:
                            if case == 'window_closed':
                                created['human'].process.exit(0)
                            else:
                                stop_event.set()

                @asynccontextmanager
                async def fake_factory(directory, name, lock, **kwargs):
                    is_model = (name == 'model')
                    c = FakeSC2Client(
                        name,
                        player_id=1 if is_model else 2,
                        start_pos=starts[0] if is_model else starts[1],
                        enemy_start_pos=starts[1] if is_model else starts[0],
                        script={'on_observation': advance_on_obs},
                    )
                    created[name] = c
                    yield c

                result = await play(
                    match_dir,
                    StubPolicy([{'orders': []}]),
                    scen,
                    show_hud=False,
                    print_guide=False,
                    stop_event=stop_event,
                    poll_interval_seconds=0.005,
                    human_exit_grace_seconds=0.02,
                    _client_factory=fake_factory,
                    _install_map=False,
                )

                self.assertEqual(result['status'], 'aborted')
                self.assertIsNone(result['outcome'])
                expected_reason = 'human_window_closed' if case == 'window_closed' else 'user_aborted'
                self.assertEqual(result['reason'], expected_reason)
                self.assertEqual(result['replay'], 'match.SC2Replay')
                self.assertTrue(result['replay_partial'])
                self.assertFalse(result['league_eligible'])
                self.assertTrue((match_dir / 'result.json').is_file())
                self.assertTrue((match_dir / 'manifest.json').is_file())

    async def test_instructions_readonly_ui_and_policy_validation(self):
        guide = format_instructions(
            match_id='m-doc',
            map_name='BelShirVestigeLE.SC2Map',
            model_name='test-llm',
            decision_deadline_seconds=10.0,
            max_stale_loops=336,
        )
        self.assertIn('КАК ИГРАТЬ', guide)
        self.assertIn('КАК ЗАКОНЧИТЬ', guide)
        self.assertIn('F10 → Surrender', guide)
        self.assertIn('КАК ВЫЙТИ', guide)
        self.assertIn('Alt+F4', guide)
        self.assertIn('Ctrl+C', guide)
        self.assertIn('вне рейтинга пошаговой лиги', guide)
        self.assertIn('без Battle.net', guide)

        # CompanionWindow exposes no gameplay action methods
        hud = CompanionWindow(
            match_id='m-doc',
            map_name='BelShirVestigeLE.SC2Map',
            model_name='test-llm',
            decision_deadline_seconds=10.0,
            max_stale_loops=336,
        )
        public_attrs = {name for name in dir(hud) if not name.startswith('_')}
        self.assertEqual(public_attrs & {'send_action', 'step', 'attack', 'move', 'play_turn', 'client'}, set())
        self.assertIn('how_to_play', CONTROLS_GUIDE)
        self.assertIn('how_to_finish', CONTROLS_GUIDE)
        self.assertIn('how_to_exit', CONTROLS_GUIDE)

        # Invalid/missing policy fails fast without creating a match directory
        with tempfile.TemporaryDirectory() as tmp:
            bad_dir = Path(tmp) / 'should-not-exist'
            with self.assertRaises(ValueError):
                await play(bad_dir, None, human_scenario())
            self.assertFalse(bad_dir.exists())


if __name__ == '__main__':
    unittest.main()
