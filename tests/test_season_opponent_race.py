from contextlib import asynccontextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from sc2.ids.ability_id import AbilityId
from sc2.ids.unit_typeid import UnitTypeId
from s2clientprotocol import common_pb2 as common, raw_pb2 as raw, sc2api_pb2 as sc

from arena import runner


class RefereeClient:
    def __init__(self, race, townhall, player_id, start):
        self.race, self.townhall, self.player_id, self.start = race, townhall, player_id, start
        self.loop = 0
        self.raw_observations = []
        self.actions = []

    async def request(self, op, payload):
        if op == 'create_game':
            assert [row.type for row in payload.player_setup] == [sc.Participant, sc.Participant]
        elif op == 'join_game':
            assert payload.race == self.race
            return sc.ResponseJoinGame(player_id=self.player_id)
        elif op == 'game_info':
            return sc.ResponseGameInfo(start_raw=raw.StartRaw(playable_area=common.RectangleI(
                p0=common.PointI(x=0, y=0), p1=common.PointI(x=100, y=100))))
        elif op == 'data':
            return sc.ResponseData()
        elif op == 'observation':
            reply = sc.ResponseObservation(observation=sc.Observation(
                game_loop=self.loop,
                raw_data=raw.ObservationRaw(units=[raw.Unit(
                    tag=self.player_id, unit_type=self.townhall.value, alliance=raw.Self,
                    pos=common.Point(x=self.start[0], y=self.start[1]),
                )]),
            ))
            if self.loop:
                reply.player_result.extend([sc.PlayerResult(player_id=2, result=sc.Victory),
                                            sc.PlayerResult(player_id=1, result=sc.Defeat)])
            self.raw_observations.append(reply)
            return reply
        elif op == 'action':
            self.actions.extend(payload.actions)
            return sc.ResponseAction()
        elif op == 'step':
            self.loop += payload.count
        elif op == 'save_replay':
            return sc.ResponseSaveReplay(data=b'MPQ-test')
        else:
            raise AssertionError(op)


class Controller:
    def manifest_info(self):
        return {}

    def bind(self, **kwargs):
        self.binding = kwargs

    async def step(self, shown, *, upgrades):
        self.shown = shown
        return []

    def on_action_results(self, *_):
        pass

    def finalize(self, **kwargs):
        self.final = kwargs


class TrustedOpponent(Controller):
    def __init__(self, tag):
        self.tag = tag

    async def step(self, shown, *, upgrades):
        raise AssertionError('trusted race adapter must receive step_sc2')

    async def step_sc2(self, shown, observation, client):
        self.shown = shown
        self.observation = observation
        self.client = client
        return [{'ability': AbilityId.MOVE.value, 'units': [self.tag], 'point': [50, 50]}]


class SeasonOpponentRaceTest(unittest.IsolatedAsyncioTestCase):
    async def play(self, race_b, townhall_b, start_b, b, **kwargs):
        # Host/A gets player ID 2 and the second declared spawn; B gets ID 1.
        starts = [[20, 20], [80, 80]]
        host = RefereeClient(common.Terran, UnitTypeId.COMMANDCENTER, 2, starts[1])
        guest = RefereeClient(race_b, townhall_b, 1, start_b)
        a = Controller()
        scenario = {'participant_start': 0, 'starts': starts, 'map_sha256': runner.digest(b'map'),
                    'setup_timeout_seconds': 3, 'match_timeout_seconds': 3, 'step_loops': 8,
                    'max_game_loop': 100, 'seed': 1729}

        @asynccontextmanager
        async def clients(_directory, name, _lock):
            yield host if name == 'host' else guest

        with TemporaryDirectory() as temp:
            root = Path(temp)
            job = root / 'job'
            ports = SimpleNamespace(server=(1, 2), players=[(3, 4), (5, 6)], clean=lambda: None)
            with (patch.object(runner, 'client', clients), patch.object(runner, 'Paths', SimpleNamespace(MAPS=root)),
                  patch.object(runner.Portconfig, 'contiguous_ports', return_value=ports),
                  patch.object(runner, 'settings', return_value=(scenario, {}, root / 'map.SC2Map', b'map'))):
                result = await runner.match(job, controllers=(a, b), **kwargs)
            path = job / 'manifest.json'
            manifest = json.loads(path.read_text(encoding='utf-8')) if path.exists() else None
        return result, manifest, a, host, guest

    async def test_mixed_race_uses_join_roles_even_at_reversed_spawns(self):
        b = TrustedOpponent(1)
        result, manifest, a, host, guest = await self.play(
            common.Zerg, UnitTypeId.HATCHERY, [20, 20], b, opponent_race='Zerg',
        )
        self.assertEqual((result['status'], result['outcome']), ('completed', 'win'), result)
        self.assertEqual(a.binding['player_id'], 2)
        self.assertEqual(b.binding['player_id'], 1)
        self.assertEqual((manifest['participant_start'], manifest['position_player_ids']), (1, [1, 2]))
        self.assertEqual(manifest['starts'], [[80, 80], [20, 20]])
        self.assertIs(b.client, guest)
        self.assertIs(b.observation, guest.raw_observations[0])
        self.assertEqual(b.shown['start'], [20, 20])
        self.assertEqual(list(guest.actions[0].action_raw.unit_command.unit_tags), [1])
        self.assertFalse(host.actions)

    async def test_protoss_positions_are_observed_and_adapter_actions_still_checked(self):
        b = TrustedOpponent(2)  # Attempts to command A's unit from B.
        result, manifest, a, host, guest = await self.play(
            common.Protoss, UnitTypeId.NEXUS, [20.5, 20], b, opponent_race='Protoss',
        )
        self.assertEqual((result['status'], result['technical_side'], result['outcome']),
                         ('participant_error', 'b', 'win'), result)
        self.assertEqual(manifest['starts'], [[80, 80], [20.5, 20]])
        self.assertEqual(a.shown['starts'], [[80, 80], [20.5, 20]])
        self.assertFalse(host.actions or guest.actions)

    async def test_terran_keeps_declared_position_assignment(self):
        for kwargs, b in (({}, Controller()), ({'opponent_race': 'Terran'}, TrustedOpponent(2))):
            with self.subTest(**kwargs):
                result, manifest, a, host, guest = await self.play(
                    common.Terran, UnitTypeId.COMMANDCENTER, [20, 20], b, **kwargs,
                )
                self.assertEqual((result['status'], result['outcome']), ('completed', 'loss'), result)
                self.assertEqual((a.binding['player_id'], b.binding['player_id']), (1, 2))
                self.assertEqual((manifest['participant_start'], manifest['position_player_ids']), (0, [1, 2]))

    async def test_explicit_race_rejects_missing_trusted_controller(self):
        result, manifest, *_ = await self.play(
            common.Zerg, UnitTypeId.HATCHERY, [20, 20], None, opponent_race='Zerg',
        )
        self.assertEqual(result['status'], 'arena_error')
        self.assertIn('requires controllers[1]', result['reason'])
        self.assertIsNone(manifest)
