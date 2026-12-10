import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from arena.season import run_play, run_series
from tracks.commander.baseline import ScriptedBaselineCommander


def opponent(oid, kind, ready=True):
    return {'id': oid, 'label': oid, 'kind': kind, 'ready': ready, 'reason': None if ready else 'unavailable'}


class SeasonPlayTest(unittest.IsolatedAsyncioTestCase):
    async def test_play_awaits_each_integration_and_returns_artifacts(self):
        external = opponent('external-bot', 'opensource')

        async def finish(directory, policy, scenario):
            self.assertIsInstance(policy, ScriptedBaselineCommander)
            self.assertEqual(scenario['opponent'], directory.name)
            directory.mkdir()
            (directory / 'match.SC2Replay').write_bytes(b'MPQ-test')
            (directory / 'manifest.json').write_text('{}', encoding='utf-8')
            return {'status': 'completed', 'outcome': 'win', 'replay': 'match.SC2Replay'}

        async def play_oss(directory, opponent_id, policy, scenario):
            self.assertEqual(opponent_id, external['id'])
            return await finish(directory, policy, scenario)

        with (
            TemporaryDirectory() as temp,
            patch.dict(sys.modules, {
                'arena.oss_roster': SimpleNamespace(entries=lambda: [external], play=play_oss),
                'arena.human_match': SimpleNamespace(play=finish),
            }),
            patch('arena.season.check_local_sc2_readiness', return_value=(True, None)),
        ):
            for oid in (external['id'], 'human-local'):
                job = Path(temp) / oid
                report = await run_play(oid, job, baseline=True, runs_root=temp,
                                        checkpoints_config_path=Path(temp) / 'absent.json')
                self.assertEqual(report['outcome'], 'win')
                self.assertEqual(Path(report['replay']), job / 'match.SC2Replay')
                self.assertEqual(Path(report['manifest']), job / 'manifest.json')
                self.assertEqual(json.loads(Path(report['result']).read_text(encoding='utf-8'))['outcome'], 'win')

    async def test_play_rejects_an_existing_empty_run(self):
        with TemporaryDirectory() as temp:
            job = Path(temp) / 'existing'
            job.mkdir()
            with self.assertRaisesRegex(ValueError, 'already exists'):
                await run_play('human-local', job, baseline=True, runs_root=temp)

    async def test_series_preflights_every_opponent_before_launch(self):
        catalog = {
            'mode': 'baseline', 'season_id': 'test', 'participant': {'ready': True},
            'opponents': [opponent('blizzard', 'blizzard'), opponent('external', 'opensource', False),
                          opponent('weights', 'checkpoint', False), opponent('human-local', 'human', False)],
        }
        with (
            TemporaryDirectory() as temp,
            patch('arena.season.build_catalog', return_value=(catalog, {'ckpt_configs': {}})),
            patch('arena.season._execute_single_opponent', new_callable=AsyncMock) as play,
        ):
            report = await run_series(Path(temp) / 'job', baseline=True, runs_root=temp)
            play.assert_not_awaited()
            self.assertFalse(report['complete'])
            self.assertEqual([failure['id'] for failure in report['preflight']['failures']], ['external', 'weights'])
            self.assertEqual([row['status'] for row in report['matches']],
                             ['not_started', 'skipped_unavailable', 'skipped_unavailable'])
            self.assertEqual(report['excluded_opponents'], ['human-local'])
            self.assertEqual(report['overall']['played'], 0)

    async def test_series_keeps_group_standings_and_continues_after_arena_error(self):
        catalog = {
            'mode': 'baseline', 'season_id': 'test', 'participant': {'ready': True},
            'opponents': [opponent('blizzard', 'blizzard'), opponent('external-error', 'opensource'),
                          opponent('external-draw', 'opensource'), opponent('weights', 'checkpoint'),
                          opponent('human-local', 'human')],
        }
        results = [
            {'status': 'completed', 'outcome': 'win'},
            {'status': 'arena_error', 'outcome': 'win'},
            {'status': 'completed', 'outcome': 'draw'},
            {'status': 'completed', 'outcome': 'loss'},
        ]
        with (
            TemporaryDirectory() as temp,
            patch('arena.season.build_catalog', return_value=(catalog, {'ckpt_configs': {}})),
            patch('arena.season._execute_single_opponent', side_effect=results),
        ):
            report = await run_series(Path(temp) / 'job', baseline=True, runs_root=temp)
            persisted = json.loads(Path(report['series_report']).read_text(encoding='utf-8'))
            self.assertEqual(persisted['status'], 'incomplete')
            self.assertEqual([row['outcome'] for row in persisted['matches']], ['win', None, 'draw', 'loss'])
            self.assertEqual(persisted['overall']['points'], 1.5)
            self.assertEqual(persisted['overall']['arena_errors'], 1)
            self.assertEqual(persisted['groups']['blizzard']['wins'], 1)
            self.assertEqual(persisted['groups']['opensource']['draws'], 1)
            self.assertEqual(persisted['groups']['checkpoint']['losses'], 1)
