from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena.runner import save
from tracks.developer import bo3


class BestOfThree(unittest.TestCase):
    def test_retry_draw_and_technical_do_not_award_wins_then_resume_does_not_replay(self):
        outcomes = iter([('arena_error', None), ('completed', 'draw'), ('participant_error', 'win'),
                         ('completed', 'loss'), ('completed', 'loss'), ('completed', 'win')])
        starts = []
        async def play(dest, *, scenario, player_names, **kwargs):
            dest.mkdir()
            status, outcome = next(outcomes)
            starts.append((player_names, scenario['seed']))
            save(dest/'result.json', dict(match_id=dest.name, status=status, outcome=outcome))
        with TemporaryDirectory() as tmp, patch.object(bo3, 'match', play), patch.object(bo3, 'verified', side_effect=lambda d,*_:bo3.load(d/'result.json')):
            args = Path(tmp)/'pair', 'a', 'b', {'scenario': {}, 'seeds': [1,2,3]}, {'a':b'a','b':b'b'}, {'a':'a','b':'b'}, lambda: None, lambda row: None
            result = bo3.series(*args)
            self.assertEqual(starts[:3], [(('a','b'),1), (('a','b'),1), (('b','a'),2)])
            self.assertEqual(result['wins'], {'a':2, 'b':1})
            self.assertEqual(result['winner'], 'a')
            self.assertEqual(bo3.series(*args), result)

    def test_sweep_stops_after_two_actual_wins_with_mirrored_starts(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for i, outcome in enumerate(('win', 'loss'), 1):
                dest = folder/f'game-{i:02}-try-01'
                dest.mkdir()
                save(dest/'result.json', dict(match_id=dest.name, status='completed', outcome=outcome))
            with patch.object(bo3, 'verified', side_effect=lambda d,*_:bo3.load(d/'result.json')), patch.object(bo3,'match', side_effect=AssertionError('unexpected third game')):
                result = bo3.series(folder, 'a','b', {'scenario':{},'seeds':[1,2,3]}, {}, {}, lambda:None, lambda row:None)
            self.assertEqual(result['wins'], {'a':2, 'b':0})
