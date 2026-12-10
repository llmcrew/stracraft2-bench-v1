from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from arena.runner import save
from arena import replay as recorder
from s2clientprotocol import sc2api_pb2 as sc
from tracks.developer import campaign_video as video


class CampaignVideoTest(unittest.TestCase):
    def fixture(self, root, games=None, name='author'):
        save(root / 'campaign.json', dict(authors=[dict(name=name, model='local/model', thinking='high')],
                                         opponents=['oss'], games_per_opponent=3))
        entrant = root / f'entrant-{name}'
        entrant.mkdir()
        source = b'class BotAI: pass\n'
        sha = hashlib.sha256(source).hexdigest()
        snapshot = entrant / 'snapshots' / sha
        snapshot.mkdir(parents=True)
        (snapshot / 'bot.py').write_bytes(source)
        (snapshot / 'change.diff').write_text('+class BotAI: pass\n', encoding='utf-8')
        games = games or [('completed', 'win', None)]
        matches = []
        for index, (status, outcome, technical_side) in enumerate(games):
            match_id = f'training-{index}'
            folder = entrant / match_id
            folder.mkdir()
            replay = b'MPQ-test-fixture'
            (folder / 'match.SC2Replay').write_bytes(replay)
            # Opponent identity comes from the manifest, not a guessed schedule slot.
            save(folder / 'manifest.json', dict(participant_id=1, source_sha256=sha,
                                                development=dict(training_opponent={'id': 'oss'})))
            save(folder / 'result.json', dict(status=status, outcome=outcome, technical_side=technical_side,
                                              reason='game_result', game_loop=1000, replay='match.SC2Replay',
                                              replay_sha256=hashlib.sha256(replay).hexdigest(),
                                              finished_at='2026-11-25T12:00:00Z'))
            actions = [dict(event='actions', game_loop=180, commands=[dict(ability=319, units=[1])], results=[1]),
                       dict(event='actions', game_loop=280, commands=[dict(ability=560, units=[2])], results=[1]),
                       dict(event='actions', game_loop=400, commands=[dict(ability=3674, units=[3], point=[30, 40])], results=[1])]
            (folder / 'player-1.jsonl').write_text(''.join(json.dumps(a) + '\n' for a in actions), encoding='utf-8')
            diagnostics = dict(milestones=dict(first_new_structure_loop=200, first_army_loop=300, peak_food_army=10),
                               commands=dict(by_ability=[dict(ability=319, name='TERRANBUILD_SUPPLYDEPOT'),
                                                         dict(ability=560, name='BARRACKSTRAIN_MARINE'),
                                                         dict(ability=3674, name='ATTACK')]))
            save(folder / 'participant-report.json', diagnostics)
            matches.append(dict(match_id=match_id, phase='training', hash=sha, status=status, outcome=outcome,
                                game_loop=1000, diagnostics=diagnostics, author_note='Train army, then pressure.'))
        save(entrant / 'developer-state.json', dict(matches=matches, snapshots={sha: {}}, events=[]))
        return sha

    def test_stats_separate_both_technical_sides_and_exclude_arena_errors(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            sha = self.fixture(root, [('completed', 'win', None), ('completed', 'draw', None),
                                      ('completed', 'loss', None), ('participant_error', 'win', 'b'),
                                      ('participant_error', 'loss', 'a'), ('arena_error', 'loss', None)])
            with patch.object(video.subprocess, 'Popen', side_effect=AssertionError('refresh must never launch')):
                report = video.refresh(root)
            self.assertNotIn('error', report)
            self.assertEqual(report['sporting_games'], 3)
            self.assertEqual(report['authors'][0]['opponents']['oss'],
                             dict(wins=1, draws=1, losses=1, technical=2, arena_errors=1))
            cases = report['cases']
            self.assertTrue(cases)
            self.assertTrue(all(c['source_sha256'] == sha and c['action']['result'] == 1 for c in cases))
            self.assertTrue(all(c['finished_at'] == '2026-11-25T12:00:00Z' for c in cases))
            self.assertEqual(len({(c['replay'], c['game_loop']) for c in cases}), len(cases))
            self.assertEqual(len(video.refresh(root)['cases']), len(cases))
            self.assertLessEqual(len(cases), video.MAX_CASES_PER_AUTHOR)
            text = (root / 'campaign-report.md').read_text(encoding='utf-8')
            self.assertIn('Train army, then pressure.', text)
            self.assertIn('[diff]', text)
            self.assertIn('[report]', text)

    def test_missing_ffmpeg_fails_one_case_once_without_launching(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.fixture(root)
            report = video.refresh(root)
            cases = report['cases'][:1]
            # Preserve the other discovered cases as terminal to isolate one pending attempt.
            for case in report['cases'][1:]:
                case['recording_status'] = 'failed'
            save(root / 'video' / 'cases.json', report['cases'])
            with (patch.object(video.shutil, 'which', return_value=None),
                  patch.object(video.subprocess, 'Popen', side_effect=AssertionError('must not launch'))):
                result = video.record_pending(root)
                self.assertEqual(result['recording_status'], 'failed')
                self.assertIn('ffmpeg not found', result['error'])
                self.assertEqual(video.record_pending(root)['recording_status'], 'idle')
            self.assertIn('recording_failed', (root / 'video' / 'events.jsonl').read_text(encoding='utf-8'))
            self.assertEqual(result['id'], cases[0]['id'])

    def test_render_hash_is_actual_file_hash_and_second_call_does_not_duplicate(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.fixture(root)
            cases = video.refresh(root)['cases']
            for case in cases[1:]:
                case['recording_status'] = 'failed'
            save(root / 'video' / 'cases.json', cases)

            def record(root, case, directory):
                capture = directory / 'capture'
                capture.mkdir()
                clip = capture / 'replay.mp4'
                clip.write_bytes(b'rendered-clip-evidence')
                return dict(activity_verified=True, game_loop=case['game_loop'],
                            through_game_loop=case['game_loop'] + 133), clip

            with patch.object(video, '_record', side_effect=record) as recorder:
                result = video.record_pending(root)
                self.assertEqual(result['recording_status'], 'rendered')
                self.assertEqual(result['clip_sha256'], hashlib.sha256(b'rendered-clip-evidence').hexdigest())
                self.assertEqual(video.record_pending(root)['recording_status'], 'idle')
                recorder.assert_called_once()
            events = (root / 'video' / 'events.jsonl').read_text(encoding='utf-8')
            self.assertIn(result['clip_sha256'], events)

    def test_rejected_actions_and_worker_training_are_not_cases(self):
        diagnostics = dict(milestones={'first_army_loop': 300}, commands={'by_ability': []})
        actions = video._action_rows([dict(game_loop=10, commands=[dict(ability=560)], results=[2]),
                                     dict(game_loop=20, commands=[dict(ability=524)], results=[1])])
        candidates = list(video._case_candidates(dict(technical=False, outcome='win', game_loop=1000),
                                                 diagnostics, actions, None))
        self.assertEqual(candidates, [])

    def test_model_slug_dots_are_allowed_but_path_traversal_is_not(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.fixture(root, name='kimi-k3.1-pro')
            report = video.refresh(root)
            self.assertNotIn('error', report)
            self.assertEqual(report['sporting_games'], 1)
            config = json.loads((root / 'campaign.json').read_text(encoding='utf-8'))
            config['authors'][0]['name'] = '../outside'
            save(root / 'campaign.json', config)
            self.assertIn('unsafe entrant name', video.refresh(root)['error'])


class ReplayCameraTest(unittest.IsolatedAsyncioTestCase):
    async def test_worker_only_replay_is_refused_before_encoding(self):
        class Game:
            loop = 0

            async def request(self, name, request):
                if name == 'replay_info':
                    return SimpleNamespace(base_build=1, game_duration_loops=1000)
                if name == 'data':
                    return SimpleNamespace(units=[SimpleNamespace(unit_id=45, attributes=[], weapons=[1])])
                if name == 'step':
                    self.loop += request.count
                if name == 'observation':
                    response = sc.ResponseObservation()
                    response.observation.game_loop = self.loop
                    response.observation.raw_data.units.add(tag=1, unit_type=45, alliance=1, display_type=1,
                                                            build_progress=1)
                    return response

        @asynccontextmanager
        async def client(*args):
            yield Game()

        with TemporaryDirectory() as temp:
            root = Path(temp)
            replay = root / 'match.SC2Replay'
            replay.write_bytes(b'MPQ-test')
            save(root / 'manifest.json', dict(scenario={'map_sha256': 'map'}, participant_id=1))
            save(root / 'result.json', dict(game_loop=1000, replay_sha256=hashlib.sha256(b'MPQ-test').hexdigest()))
            with (patch.object(recorder.shutil, 'which', return_value='ffmpeg'),
                  patch.object(recorder, 'settings', return_value=({'map_sha256': 'map', 'step_loops': 8},
                                                                  {'client': {'base_build': 1}}, None, b'map')),
                  patch.object(recorder, 'client', client),
                  patch.object(recorder.asyncio, 'create_subprocess_exec', side_effect=AssertionError('no encoding'))):
                with self.assertRaisesRegex(RuntimeError, 'worker-only'):
                    await recorder.record(replay, root, 224, 6, active_camera=True)


if __name__ == '__main__':
    unittest.main()
