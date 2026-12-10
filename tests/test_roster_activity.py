from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from arena.oss.expert import qualified
from arena.oss.recheck import inspect_game
from arena.runner import digest
from tracks.developer.panel import QUARANTINED_RAIDER, default_panel_runner


class RosterActivityTest(unittest.TestCase):
    def test_admission_needs_three_different_expert_wins_with_replays(self):
        rows = [dict(race=r, difficulty='VeryHard', verdict='game_result', outcome='win', replay_sha256='f'*64)
                for r in ('Terran', 'Zerg', 'Protoss')]
        self.assertTrue(qualified(rows))
        for change in ({'race':'Terran'}, {'verdict':'opponent_failure'}, {'difficulty':'Medium'},
                       {'replay_sha256':None}, {'outcome':'draw'}):
            self.assertFalse(qualified([*rows[:2], rows[2] | change]))

    def test_finished_replay_alone_does_not_prove_activity(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            replay = folder / 'match.SC2Replay'
            replay.write_bytes(b'MPQfixture')
            result: dict = dict(status='completed', reason='game_result', outcome='loss',
                                replay=replay.name, replay_sha256=digest(replay.read_bytes()))
            active = dict(buildings=[21], peak_army=9, damage=220)
            for key, empty in [('buildings', []), ('peak_army', 0), ('damage', 0)]:
                result['activity'] = active | {key: empty}
                self.assertEqual(inspect_game(folder, result)['verdict'], 'insufficient_activity')
            result['activity'] = active
            self.assertEqual(inspect_game(folder, result)['verdict'], 'game_result')
            replay.unlink()
            self.assertEqual(inspect_game(folder, result)['verdict'], 'inconclusive')

    def test_quarantined_raider_cannot_start_a_new_judged_game(self):
        with self.assertRaisesRegex(RuntimeError, 'карантине'):
            default_panel_runner(None, None, None, {}, {'opponent_sha256': QUARANTINED_RAIDER})
