from contextlib import asynccontextmanager
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from sc2.ids.unit_typeid import UnitTypeId
from s2clientprotocol import common_pb2 as common, raw_pb2 as raw, sc2api_pb2 as sc

from arena import oss_roster, runner
from tracks.developer import training_opponents as opponents
from tracks.developer.ledger import Ledger, exclusive
from tracks.developer.pilot import develop, participant_history, play
from tests.test_developer_pilot import write_training_artifacts
from tests.test_season_opponent_race import RefereeClient, TrustedOpponent

SOURCE = b'class BotAI:\n def on_step(self, o): return []\n'


class TrainingCatalogTest(unittest.TestCase):
    def test_validation_is_ordered_unique_and_independent_of_local_readiness(self):
        with (patch.object(opponents, 'catalog', side_effect=AssertionError('readiness is not validation')),
              patch.object(oss_roster, '_host_preflight', side_effect=AssertionError('no host checks')),
              patch.object(oss_roster, 'inspect_image', side_effect=AssertionError('no image checks'))):
            self.assertEqual(opponents.validate_pool(None), ['trusted_pressure'])
            self.assertEqual(opponents.validate_pool(['really', 'blizzard-zerg-easy', 'really']),
                             ['really', 'blizzard-zerg-easy'])
            for invalid in ([], 'trusted_pressure', [None], ['raider_pressure'], ['macro_defense'], ['no-such-bot']):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    opponents.validate_pool(invalid)

    def test_catalog_checks_local_images_without_running_or_downloading_bots(self):
        def image(spec):
            if spec['id'] == 'really':
                raise subprocess.CalledProcessError(1, ['docker', 'image', 'inspect'])
            return 'sha256:local'

        with (patch.object(oss_roster, '_host_preflight'), patch.object(opponents, 'docker') as docker,
              patch.object(oss_roster, 'inspect_image', side_effect=image) as inspect_image):
            rows = opponents.catalog()
        by_id = {row['id']: row for row in rows}
        self.assertEqual(len(rows), 1 + 3 * len(runner.COMPUTER_DIFFICULTIES) + len(oss_roster.roster()))
        self.assertTrue(by_id['trusted_pressure']['ready'])
        self.assertTrue(by_id['blizzard-protoss-veryhard']['ready'])
        self.assertFalse(by_id['really']['ready'])
        self.assertIn('python -m arena.oss.install really', by_id['really']['reason'])
        self.assertNotIn('raider_pressure', by_id)
        self.assertNotIn('macro_defense', by_id)
        self.assertEqual(inspect_image.call_count, len(oss_roster.roster()))
        self.assertEqual(docker.call_args.args[:3], ('image', 'inspect', '--format'))
        self.assertTrue(all(set(row) == {'id', 'label', 'ready', 'reason', 'kind', 'race'} for row in rows))

    def test_missing_shared_worker_or_host_disables_every_opponent(self):
        for host_error in (None, RuntimeError('SC2 unavailable')):
            with self.subTest(host_error=host_error):
                with (patch.object(oss_roster, '_host_preflight', side_effect=host_error),
                      patch.object(opponents, 'docker', side_effect=RuntimeError('worker image unavailable')),
                      patch.object(oss_roster, 'inspect_image') as images):
                    rows = opponents.catalog()
                self.assertTrue(all(not row['ready'] for row in rows))
                self.assertTrue(all(row['reason'] for row in rows))
                images.assert_not_called()


class TrainingRoutingTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        spec = next(s for s in oss_roster.roster() if s['id'] == 'really')
        self.enterContext(patch.object(oss_roster, 'qualification', return_value={
            'qualified': {spec['id']: spec['sha256']}, 'report': 'test controls'}))

    async def test_unqualified_archive_hash_never_opens_belshir_match(self):
        policy = {'map_sha256': 'locked-map', 'qualified': {'really':'different-archive'}, 'report':'recheck.json'}
        with (patch.object(oss_roster, 'qualification', return_value=policy),
              patch.object(oss_roster, 'play', new_callable=AsyncMock) as start):
            with self.assertRaisesRegex(RuntimeError, 'Нет допуска'):
                await opponents.play(Path('unused'), SOURCE, 'really', {'map_sha256': 'locked-map'})
        start.assert_not_awaited()

    async def test_default_and_blizzard_route_candidate_source_and_exact_scenario(self):
        scenario = {'id': 'frozen-map', 'race': 'Terran vs Terran', 'seed': 7}
        metadata = {'hash': runner.digest(SOURCE)}
        with patch.object(opponents, 'match', new_callable=AsyncMock, return_value={'status': 'completed'}) as match:
            await opponents.play(Path('job'), SOURCE, scenario=scenario, metadata=metadata)
            args = match.call_args.kwargs
            self.assertEqual(args['source'], SOURCE)
            self.assertEqual(args['scenario'], scenario | {'opponent': 'trusted_pressure'})
            self.assertIs(args['metadata'], metadata)
            self.assertNotIn('computer_opponent', args)
            await opponents.play(Path('job-b'), SOURCE, 'blizzard-protoss-hard', scenario, metadata)
            args = match.call_args.kwargs
            self.assertEqual(args['computer_opponent'], {'race': 'Protoss', 'difficulty': 'Hard', 'ai_build': 'RandomBuild'})
            self.assertEqual(args['scenario']['race'], 'Terran vs Protoss')
            self.assertEqual(args['scenario']['opponent'], 'blizzard-protoss-hard')
            self.assertEqual(args['source'], SOURCE)
        self.assertEqual(scenario, {'id': 'frozen-map', 'race': 'Terran vs Terran', 'seed': 7})

    async def test_oss_uses_trusted_side_b_and_candidate_worker_not_commander(self):
        scenario = {'id': 'map', 'worker_reply_seconds': 2}
        metadata = {'training_opponent': opponents.opponent_info('really')}
        b = SimpleNamespace(close=AsyncMock())
        with (patch.object(oss_roster, '_host_preflight', return_value=scenario),
              patch.object(oss_roster, 'inspect_image', return_value='sha256:locked'),
              patch.object(oss_roster, '_ensure_windows_sc2_dll_path'),
              patch.object(oss_roster, 'CommanderController') as commander,
              patch.object(oss_roster, 'Opponent', return_value=b) as opponent,
              patch.object(oss_roster, 'match', new_callable=AsyncMock, return_value={'status': 'completed'}) as match):
            await opponents.play(Path('job'), SOURCE, 'really', scenario, metadata)
        commander.assert_not_called()
        self.assertEqual(opponent.call_args.args[0]['id'], 'really')
        self.assertEqual(match.call_args.kwargs['controllers'], (None, b))
        self.assertEqual(match.call_args.kwargs['source'], SOURCE)
        self.assertEqual(match.call_args.kwargs['opponent_race'], 'Protoss')
        self.assertEqual(match.call_args.kwargs['scenario']['race'], 'Terran vs Protoss')
        self.assertIs(match.call_args.kwargs['metadata'], metadata)
        b.close.assert_awaited_once()

    async def test_oss_failures_are_not_substituted_and_close_after_referee_failure(self):
        scenario = {'worker_reply_seconds': 2}
        with (patch.object(oss_roster, '_host_preflight', return_value=scenario),
              patch.object(oss_roster, 'inspect_image', side_effect=RuntimeError('missing locked image')),
              patch.object(opponents, 'match', new_callable=AsyncMock) as fallback):
            with self.assertRaisesRegex(RuntimeError, 'missing locked image'):
                await opponents.play(Path('job'), SOURCE, 'really', scenario)
            fallback.assert_not_called()
        b = SimpleNamespace(close=AsyncMock())
        with (patch.object(oss_roster, '_host_preflight', return_value=scenario),
              patch.object(oss_roster, 'inspect_image', return_value='sha256:locked'),
              patch.object(oss_roster, '_ensure_windows_sc2_dll_path'),
              patch.object(oss_roster, 'Opponent', return_value=b),
              patch.object(oss_roster, 'match', new_callable=AsyncMock, side_effect=RuntimeError('referee failed'))):
            with self.assertRaisesRegex(RuntimeError, 'referee failed'):
                await opponents.play(Path('job'), SOURCE, 'really', scenario)
        b.close.assert_awaited_once()

    async def test_missing_candidate_source_never_turns_into_a_baseline_game(self):
        for source in (None, b'', 'class BotAI: pass'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                await opponents.play(Path('job'), source)


class FogClient(RefereeClient):
    async def request(self, op, payload):
        if op in ('create_game', 'observation'):
            assert not payload.disable_fog
        reply = await super().request(op, payload)
        if op == 'observation':
            reply.observation.raw_data.units.add(tag=999, unit_type=UnitTypeId.SCV.value,
                                                alliance=raw.Enemy, display_type=raw.Hidden)
            # Different contacts per client; the terminal-only contact never reaches on_step.
            contact = UnitTypeId.DRONE if self.loop else self.townhall
            for tag in (701, 702):
                reply.observation.raw_data.units.add(tag=tag, unit_type=contact.value,
                                                    alliance=raw.Enemy, display_type=raw.Visible)
        return reply


class BlizzardClient(FogClient):
    async def request(self, op, payload):
        if op == 'create_game':
            assert not payload.disable_fog
            assert [row.type for row in payload.player_setup] == [sc.Participant, sc.Computer]
            assert payload.player_setup[1].race == common.Zerg
            assert payload.player_setup[1].difficulty == sc.Easy
            return None
        if op == 'game_info':
            return sc.ResponseGameInfo(player_info=[sc.PlayerInfo(player_id=1), sc.PlayerInfo(player_id=2)],
                                       start_raw=raw.StartRaw(playable_area=common.RectangleI(
                                           p0=common.PointI(x=0, y=0), p1=common.PointI(x=100, y=100))))
        return await super().request(op, payload)


class WorkerRefereeRoutingTest(unittest.IsolatedAsyncioTestCase):
    async def test_worker_is_played_against_trusted_race_controllers_and_blizzard_with_fog(self):
        starts = [[20, 20], [80, 80]]
        cases = [('Terran', common.Terran, UnitTypeId.COMMANDCENTER),
                 ('Zerg', common.Zerg, UnitTypeId.HATCHERY),
                 ('Protoss', common.Protoss, UnitTypeId.NEXUS), ('Blizzard', common.Zerg, UnitTypeId.HATCHERY)]
        for name, race, townhall in cases:
            with self.subTest(opponent=name), TemporaryDirectory() as temp:
                root = Path(temp)
                host_type = BlizzardClient if name == 'Blizzard' else FogClient
                host = host_type(common.Terran, UnitTypeId.COMMANDCENTER, 2, starts[1])
                host.port = 1234
                guest = FogClient(race, townhall, 1, starts[0])
                bot = SimpleNamespace(step=AsyncMock(return_value=[]))
                loaded = []

                @asynccontextmanager
                async def clients(_directory, side, _lock):
                    yield host if side == 'host' else guest

                @asynccontextmanager
                async def worker(source, image, timeout):
                    loaded.append((source, image, timeout))
                    yield bot

                scenario = dict(participant_start=0, starts=starts, map_sha256=runner.digest(b'map'),
                                setup_timeout_seconds=3, match_timeout_seconds=3, step_loops=8,
                                max_game_loop=100, seed=1729, worker_reply_seconds=2)
                ports = SimpleNamespace(server=(1, 2), players=[(3, 4), (5, 6)], clean=lambda: None)
                b = TrustedOpponent(2 if name == 'Terran' else 1)
                kwargs = ({'computer_opponent': {'race': 'Zerg', 'difficulty': 'Easy'}} if name == 'Blizzard'
                          else {'controllers': (None, b), 'opponent_race': name})
                with (patch.object(runner, 'client', clients), patch.object(runner, 'worker', worker),
                      patch.object(runner, 'probe', new_callable=AsyncMock, return_value={}) as probe,
                      patch.object(runner, 'Paths', SimpleNamespace(MAPS=root)),
                      patch.object(runner.Portconfig, 'contiguous_ports', return_value=ports),
                      patch.object(runner, 'settings', return_value=(scenario, {'worker_image': 'locked-python'},
                                                                   root / 'map.SC2Map', b'map'))):
                    result = await runner.match(root / 'game', source=SOURCE, metadata={'phase': 'training'}, **kwargs)
                self.assertEqual(result['status'], 'completed', result)
                self.assertEqual(loaded, [(SOURCE, 'locked-python', 2)])
                probe.assert_awaited_once()
                bot.step.assert_awaited_once()
                shown = bot.step.call_args.args[0]
                self.assertNotIn(999, [unit['tag'] for unit in shown['units']])
                self.assertEqual(shown['start'], starts[0] if name == 'Terran' else starts[1])
                side = guest if name == 'Terran' else host
                self.assertEqual(result['enemy_sightings'], [
                    dict(unit_type=side.townhall.value, name=side.townhall.name,
                         first_seen_loop=0, last_seen_loop=0, peak_visible=2)
                ])
                manifest = json.loads((root / 'game' / 'manifest.json').read_text(encoding='utf-8'))
                self.assertEqual(manifest['source_sha256'], runner.digest(SOURCE))
                if name != 'Blizzard':
                    self.assertIs(b.client, host if name == 'Terran' else guest)
                    self.assertEqual(manifest['opponent_race'], name)


class DevelopmentTrainingPoolTest(unittest.TestCase):
    def model(self, asked):
        class FrozenModel:
            def __init__(self, ledger):
                self.ledger = ledger

            def ask(self, phase, prompt):
                self.ledger.request(phase, 'visible/frozen.prompt.txt', {'name': 'frozen'}, ['frozen'])
                asked.append((phase, prompt))
                return {'code': SOURCE.decode() + f'# version {self.ledger.state["usage"]["requests"]}\n'}
        return FrozenModel

    def test_same_round_robin_for_both_authors_and_opponents_in_feedback_and_prompts(self):
        pool = ['blizzard-zerg-easy', 'really', 'blizzard-zerg-easy']
        sequences = []
        for author in ('a', 'b'):
            with self.subTest(author=author), TemporaryDirectory() as temp:
                root = Path(temp)
                asked, played = [], []

                def injected_play(ledger, reservation, scenario=None):
                    played.append((reservation['training_opponent']['id'], scenario['opponent'], scenario['race']))
                    result = write_training_artifacts(root, reservation)
                    return ledger.finish(result), result

                with exclusive(root):
                    ledger = Ledger(root)
                    develop(ledger, max_cycles=2, model_factory=self.model(asked), calibration=False,
                            run_panel=False, play_fn=injected_play, training_opponents=pool)
                expected = ['blizzard-zerg-easy', 'really', 'blizzard-zerg-easy']
                self.assertEqual([row[0] for row in played], expected)
                self.assertEqual([row[1] for row in played], expected)
                self.assertEqual([row[2] for row in played], ['Terran vs Zerg', 'Terran vs Protoss', 'Terran vs Zerg'])
                self.assertEqual(ledger.state['training_opponents'], pool[:2])
                self.assertEqual([row['training_opponent']['id'] for row in participant_history(ledger)], expected)
                for row in ledger.state['matches']:
                    report = json.loads((root / row['match_id'] / 'participant-report.json').read_text(encoding='utf-8'))
                    self.assertEqual(report['training_opponent'], row['training_opponent'])
                    self.assertNotIn('panel', report)
                    self.assertNotIn('champion', report)
                for index, (_, prompt) in enumerate(asked):
                    self.assertIn('Следующий тренировочный соперник: '
                                  + json.dumps(opponents.opponent_info(expected[index]), ensure_ascii=False), prompt)
                    self.assertNotIn('Terran vs Terran', prompt)
                    for hidden in ('panel_score', 'belshir-panel-v2', 'raider_pressure', 'macro_defense'):
                        self.assertNotIn(hidden, prompt)
                self.assertIn('"training_opponent"', asked[1][1])
                sequences.append([row[0] for row in played])
        self.assertEqual(sequences[0], sequences[1])

    def test_pending_resume_and_arena_error_retry_keep_opponent_and_advance_only_on_new_version(self):
        pool = ['really', 'blizzard-zerg-easy']
        with TemporaryDirectory() as temp:
            root = Path(temp)
            asked, played = [], []

            def interrupted(ledger, reservation, scenario=None):
                played.append(reservation['training_opponent']['id'])
                raise RuntimeError('interrupted after reservation')

            def resumed(ledger, reservation, scenario=None):
                played.append(reservation['training_opponent']['id'])
                status = 'arena_error' if len(played) == 2 else 'completed'
                result = write_training_artifacts(root, reservation, status=status,
                                                  outcome=None if status == 'arena_error' else 'loss',
                                                  game_loop=None if status == 'arena_error' else 2800)
                return ledger.finish(result), result

            with exclusive(root):
                ledger = Ledger(root)
                with self.assertRaisesRegex(RuntimeError, 'interrupted after reservation'):
                    develop(ledger, max_cycles=1, model_factory=self.model(asked), calibration=False,
                            run_panel=False, play_fn=interrupted, training_opponents=pool)
            with exclusive(root):
                ledger = Ledger(root)
                pending = json.dumps(ledger.state['pending'])
                with self.assertRaisesRegex(ValueError, 'locked development run'):
                    develop(ledger, calibration=False, run_panel=False, training_opponents=['trusted_pressure'])
                self.assertEqual(json.dumps(ledger.state['pending']), pending)
                develop(ledger, max_cycles=1, model_factory=self.model(asked), calibration=False,
                        run_panel=False, play_fn=resumed)
            self.assertEqual(played, ['really'] * 3 + ['blizzard-zerg-easy'])
            self.assertEqual([phase for phase, _ in asked], ['initial', 'change'])
            self.assertEqual([row['training_opponent']['id'] for row in participant_history(ledger)], pool)
            self.assertEqual([row['status'] for row in ledger.state['matches']],
                             ['arena_error', 'arena_error', 'completed', 'completed'])
            self.assertEqual(len({row['hash'] for row in ledger.state['matches'][:3]}), 1)

    def test_legacy_training_defaults_to_pressure_and_injected_play_signature_stays_unchanged(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            asked, played = [], []

            def injected(ledger, reservation, scenario=None):
                played.append(scenario['opponent'])
                result = write_training_artifacts(root, reservation)
                return ledger.finish(result), result

            with exclusive(root):
                ledger = Ledger(root)
                initial = ledger.submit(SOURCE, None, 'initial')
                ledger.finish(write_training_artifacts(root, initial))
                self.assertNotIn('training_opponents', ledger.state)
                develop(ledger, max_cycles=1, model_factory=self.model(asked), calibration=False,
                        run_panel=False, play_fn=injected)
            self.assertEqual(played, ['trusted_pressure'])
            self.assertEqual(participant_history(ledger)[0]['training_opponent']['id'], 'trusted_pressure')
            self.assertEqual([phase for phase, _ in asked], ['change'])

    def test_default_play_reads_frozen_ledger_source_and_dispatches_chosen_id(self):
        ledger = SimpleNamespace(root=Path('run'), read=Mock(return_value=SOURCE), finish=Mock(return_value='report'))
        reservation = {'match_id': 'training-1', 'hash': runner.digest(SOURCE),
                       'training_opponent': opponents.opponent_info('really')}
        result = {'match_id': 'training-1'}
        with patch('tracks.developer.pilot.play_training', new_callable=AsyncMock, return_value=result) as dispatch:
            self.assertEqual(play(ledger, reservation, {'seed': 1}), ('report', result))
        self.assertEqual(dispatch.call_args.args, (Path('run/training-1'), SOURCE, 'really'))
        self.assertIs(dispatch.call_args.kwargs['metadata'], reservation)
        ledger.read.assert_called_once_with(reservation['hash'])


if __name__ == '__main__':
    unittest.main()
