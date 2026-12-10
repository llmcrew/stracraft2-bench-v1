"""Player IDs, spawn roles and engine/replay names must describe the same bots."""
from contextlib import asynccontextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from sc2.ids.unit_typeid import UnitTypeId
from s2clientprotocol import common_pb2 as common, sc2api_pb2 as sc

from arena import runner
from arena.oss.gateway import Opponent
from tests.test_season_opponent_race import Controller, RefereeClient, TrustedOpponent
from tracks.developer.league_run import _entrant_player_names
from tracks.developer.panel import developer_player_name


class NamedClient(RefereeClient):
    omit_names = False
    replay_info_error = False

    async def request(self, op, payload):
        if op == 'join_game':
            self.name = payload.player_name
        elif op == 'leave_game':
            return sc.ResponseLeaveGame()
        elif op == 'game_info':
            reply = await super().request(op, payload)
            for client in reversed(self.peers):
                if self.omit_names:
                    reply.player_info.add(player_id=client.player_id)
                    continue
                reply.player_info.add(player_id=client.player_id, player_name=client.name)
            return reply
        elif op == 'replay_info':
            if self.replay_info_error:
                raise RuntimeError('metadata temporarily unavailable')
            assert Path(payload.replay_path).read_bytes() == b'MPQ-test'
            reply = sc.ResponseReplayInfo()
            for client in reversed(self.peers):
                if self.omit_names:
                    reply.player_info.add(player_info=sc.PlayerInfo(player_id=client.player_id))
                    continue
                reply.player_info.add(player_info=sc.PlayerInfo(player_id=client.player_id, player_name=client.name))
            return reply
        elif op == 'create_game':
            self.creates += 1
            if self.change_spawn and self.creates == 2:
                self.peers[0].start, self.peers[1].start = self.peers[1].start, self.peers[0].start
        return await super().request(op, payload)


class ComputerClient(NamedClient):
    async def request(self, op, payload):
        if op == 'create_game':
            self.creates += 1
            self.setup = list(payload.player_setup)
            computer = next(p for p in payload.player_setup if p.type == sc.Computer)
            self.peers[1].name = computer.player_name
            return sc.ResponseCreateGame()
        return await super().request(op, payload)


class BotNamesTest(unittest.IsolatedAsyncioTestCase):
    async def game(self, *, mirror=False, mixed=False, change_spawn=False, omit_names=False,
                   computer=False, replay_info_error=False):
        starts = [[20, 20], [80, 80]]
        host_type = ComputerClient if computer else NamedClient
        host = host_type(common.Terran, UnitTypeId.COMMANDCENTER, 2, starts[1])
        guest = NamedClient(common.Zerg if mixed else common.Terran,
                            UnitTypeId.HATCHERY if mixed else UnitTypeId.COMMANDCENTER, 1, starts[0])
        for client in (host, guest):
            client.peers, client.creates, client.change_spawn = [host, guest], 0, change_spawn
            client.omit_names = omit_names
            client.replay_info_error = replay_info_error
        a = Controller()
        b = None if computer else TrustedOpponent(1) if mixed else Controller()
        scenario = dict(participant_start=0, starts=starts, map_sha256=runner.digest(b'map'),
                        setup_timeout_seconds=3, match_timeout_seconds=3, step_loops=8,
                        max_game_loop=100, seed=1729)
        ports = SimpleNamespace(server=(1, 2), players=[(3, 4), (5, 6)], clean=lambda: None)

        @asynccontextmanager
        async def clients(_directory, name, _lock):
            yield host if name.startswith('host') else guest

        with TemporaryDirectory() as temp:
            root = Path(temp)
            with (patch.object(runner, 'client', clients), patch.object(runner, 'Paths', SimpleNamespace(MAPS=root)),
                  patch.object(runner.Portconfig, 'contiguous_ports', return_value=ports),
                  patch.object(runner, 'settings', return_value=(scenario, {}, root / 'map.SC2Map', b'map'))):
                result = await runner.match(root / 'game', controllers=(a, b), mirror=mirror,
                                            opponent_race='Zerg' if mixed else None,
                                            computer_opponent={'race': 'Terran', 'difficulty': 'Easy'} if computer else None,
                                            player_names=('provider/actual-model', 'Actual opponent'))
            manifest = json.loads((root / 'game' / 'manifest.json').read_text(encoding='utf-8'))
            replay_exists = (root / 'game' / 'match.SC2Replay').exists()
        return result, manifest, host, guest, a, replay_exists

    async def test_tvt_both_mirrored_starts_use_actual_role_not_join_or_player_id_order(self):
        for mirror in (False, True):
            with self.subTest(mirror=mirror):
                result, manifest, host, guest, a, replay_exists = await self.game(mirror=mirror)
                self.assertEqual(result['status'], 'completed', result)
                self.assertTrue(replay_exists, result)
                self.assertEqual(a.binding['start'], [[20, 20], [80, 80]][mirror])
                actual_a = host if mirror else guest
                self.assertEqual(host.creates, 1 if mirror else 2)
                self.assertEqual(actual_a.name, 'provider/actual-model')
                self.assertEqual(manifest['named_players'][0]['player_id'], actual_a.player_id)
                self.assertEqual(result['replay_players'], manifest['named_players'])

    async def test_mixed_race_keeps_join_identity_without_restarting(self):
        result, manifest, host, guest, a, replay_exists = await self.game(mixed=True)
        self.assertEqual(result['status'], 'completed', result)
        self.assertTrue(replay_exists, result)
        self.assertEqual(host.creates, 1)
        self.assertEqual(host.name, 'provider/actual-model')
        self.assertEqual(a.binding['player_id'], host.player_id)
        self.assertEqual(result['replay_players'], manifest['named_players'])

    async def test_changed_spawn_retries_before_any_model_actions_instead_of_reversing_names(self):
        result, _, host, guest, a, replay_exists = await self.game(change_spawn=True)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(host.creates, 3)
        self.assertEqual(a.binding['player_id'], host.player_id)
        self.assertEqual(host.name, 'provider/actual-model')
        self.assertEqual(result['replay_players'][0]['player_id'], host.player_id)
        self.assertTrue(replay_exists)

    async def test_missing_protocol_names_are_not_claimed_as_replay_verification(self):
        result, manifest, host, guest, a, replay_exists = await self.game(omit_names=True)
        self.assertEqual(result['status'], 'completed', result)
        self.assertTrue(replay_exists)
        self.assertFalse(result['replay_names_verified'])
        self.assertNotIn('replay_players', result)
        self.assertEqual({p['player_name'] for p in result['replay_player_info']}, {''})
        self.assertEqual(manifest['player_names_evidence'], 'join_game_player_id_and_observed_spawn')

    async def test_metadata_error_preserves_good_replay_without_claiming_corruption(self):
        result, _, host, guest, a, replay_exists = await self.game(replay_info_error=True)
        self.assertEqual(result['status'], 'completed', result)
        self.assertTrue(replay_exists)
        self.assertFalse(result['replay_names_verified'])
        self.assertNotIn('replay_error', result)
        self.assertIn('metadata temporarily unavailable', result['replay_name_verification_error'])

    async def test_blizzard_both_setup_sides_keep_actual_participant_and_computer_names(self):
        for mirror in (False, True):
            with self.subTest(mirror=mirror):
                result, manifest, host, guest, a, replay_exists = await self.game(mirror=mirror, computer=True)
                self.assertEqual(result['status'], 'completed', result)
                self.assertTrue(replay_exists)
                self.assertEqual(host.creates, 1)
                self.assertEqual(host.setup[mirror].type, sc.Participant)
                self.assertLessEqual(len(host.setup[mirror].player_name.encode()), 16)
                self.assertEqual(host.setup[mirror].player_name, manifest['player_names'][0])
                self.assertEqual(host.setup[not mirror].player_name, 'Actual opponent')
                self.assertEqual(result['replay_players'], manifest['named_players'])

    async def test_oss_sdk_game_info_does_not_expose_private_names(self):
        opponent = Opponent({}, 'unused', 1)
        opponent.process = object()
        opponent.pending_step = None
        opponent._receive = AsyncMock(side_effect=[sc.Request(game_info=sc.RequestGameInfo()),
                                                   sc.Request(observation=sc.RequestObservation()),
                                                   sc.Request(step=sc.RequestStep())])
        opponent._send = AsyncMock()
        info = sc.ResponseGameInfo(local_map_path='private/path', player_info=[
            sc.PlayerInfo(player_id=1, player_name='private-panel-bot'),
            sc.PlayerInfo(player_id=2, player_name='private-author-model')])
        client = SimpleNamespace(request=AsyncMock(return_value=info))
        await opponent.step_sc2({'units': [], 'game_loop': 0}, sc.ResponseObservation(), client)
        sdk_info = opponent._send.call_args_list[0].args[1]
        self.assertFalse(sdk_info.local_map_path)
        self.assertTrue(all(not player.player_name for player in sdk_info.player_info))

    def test_replay_mapping_is_by_id_and_rejects_swapped_names(self):
        rows = [sc.PlayerInfo(player_id=2, player_name='B'), sc.PlayerInfo(player_id=1, player_name='A')]
        self.assertEqual(runner.named_players(rows, [1, 2], ['A', 'B'])[0]['player_name'], 'A')
        with self.assertRaisesRegex(RuntimeError, 'do not match assigned roles'):
            runner.named_players(rows, [2, 1], ['A', 'B'])

    def test_developer_uses_selected_model_never_registry_slot(self):
        ledger = SimpleNamespace(state={'events': [dict(event='session_created', model={
            'name': 'slot-alias', 'model': 'provider/selected-model', 'thinking': 'high'})]})
        self.assertEqual(developer_player_name(ledger, 'a' * 64), 'selected-model')
        self.assertEqual(developer_player_name(SimpleNamespace(state={}), 'a' * 64), 'Bot-aaaaaaaaaaaa')

    def test_same_selected_model_gets_effort_suffix_only_for_collisions(self):
        entries = {
            'slot-a': {'model': 'provider/selected-model', 'thinking': 'high'},
            'slot-b': {'model': 'provider/selected-model', 'thinking': 'low'},
            'slot-c': {'model': 'provider/other-model', 'thinking': 'high'},
        }
        self.assertEqual(_entrant_player_names(entries), {
            'slot-a': 'selected-model (high)', 'slot-b': 'selected-model (low)', 'slot-c': 'other-model'})
        entries['slot-b']['thinking'] = 'high'
        names = _entrant_player_names(entries)
        self.assertEqual(names['slot-a'], 'selected-model (high) [slot-a]')
        self.assertNotEqual(names['slot-a'], names['slot-b'])

    def test_long_utf8_names_fit_sc2_without_collapsing_distinct_models(self):
        a, b = ('модель-' * 20 + suffix for suffix in ('high', 'low'))
        short_a, short_b = runner.sc2_player_name(a), runner.sc2_player_name(b)
        self.assertLessEqual(len(short_a.encode('utf-8')), 32)
        self.assertLessEqual(len(short_b.encode('utf-8')), 32)
        self.assertNotEqual(short_a, short_b)


if __name__ == '__main__':
    unittest.main()
