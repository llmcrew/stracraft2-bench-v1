"""Referee-handshake checks; never launches an upstream bot or SC2."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from proxy import checked_join
from s2clientprotocol import common_pb2 as common, sc2api_pb2 as sc


class JoinTests(unittest.TestCase):
    def test_join_requires_assigned_race_raw_and_no_observer(self):
        request = sc.Request(join_game=sc.RequestJoinGame(race=common.Terran,
                            options=sc.InterfaceOptions(raw=True, score=True)))
        checked_join(request, 'Terran')
        for race, raw, observe in ((common.Zerg, True, False), (common.Terran, False, False),
                                   (common.Terran, True, True)):
            with self.subTest(race=race, raw=raw, observe=observe):
                altered = sc.Request()
                altered.CopyFrom(request)
                altered.join_game.race = race
                altered.join_game.options.raw = raw
                if observe:
                    altered.join_game.observed_player_id = 2
                with self.assertRaises(ValueError):
                    checked_join(altered, 'Terran')
        with self.assertRaises(ValueError):
            checked_join(sc.Request(create_game=sc.RequestCreateGame()), 'Terran')


if __name__ == '__main__':
    unittest.main()
