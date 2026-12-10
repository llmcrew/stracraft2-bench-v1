import json
import tempfile
import unittest
from pathlib import Path

from arena.runner import ROOT
from tracks.developer.league_run import registry, repeat
from tracks.developer.pi_session import supported_efforts


class DeveloperSetupTests(unittest.TestCase):
    def test_efforts_match_pi_null_and_extended_mappings(self):
        self.assertEqual(supported_efforts({'reasoning': False}), ['off'])
        self.assertEqual(supported_efforts({'reasoning': True, 'thinkingLevelMap': {
            'off': None, 'minimal': None, 'medium': None, 'max': 'max'}}), ['low', 'high', 'max'])

    def test_repeat_pins_effort_and_training_order_without_changing_base(self):
        path = ROOT / 'configs/developer-tournament.json'
        original = json.loads(path.read_text(encoding='utf-8'))
        authors = [dict(e, thinking='high') for e in original['entrants']]
        pool = ['trusted_pressure', 'blizzard-terran-veryeasy']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def selected(authors, opponents):
                return registry(path, {'entrants': authors, 'training_opponents': opponents})
            repeat(root, selected(authors, pool))
            repeat(root, selected(authors, pool))
            with self.assertRaises(RuntimeError):
                repeat(root, registry(path, {'entrants': authors, 'training_opponents': pool, 'iteration_limit': 1}))
            for limit in (-1, 11, True, 0):
                with self.subTest(limit=limit), self.assertRaises(ValueError):
                    registry(path, {'entrants': authors, 'training_opponents': pool, 'iteration_limit': limit})
            with self.assertRaises(RuntimeError):
                repeat(root, selected([dict(e, thinking='medium') for e in original['entrants']], pool))
            with self.assertRaises(RuntimeError):
                repeat(root, selected(authors, pool[::-1]))
            with self.assertRaises(ValueError):
                selected(authors, ['invalid-bot'])
        self.assertEqual(registry(path)['registry'], original)
