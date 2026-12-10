from hashlib import sha256
import asyncio
import importlib
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from s2clientprotocol import error_pb2 as err, query_pb2 as query, raw_pb2 as raw, sc2api_pb2 as sc

from arena.gateway import ParticipantError
from arena.oss import wire
from arena.oss.gateway import Opponent, checked_actions, checked_query, player_observation, sandbox
from arena.oss.install import stage_bot


class OssGatewayTests(unittest.TestCase):
    def test_guest_gets_one_sided_fog_and_only_own_dead_units(self):
        observation = sc.ResponseObservation(chat=[sc.ChatReceived(player_id=1, message='untrusted')])
        view = observation.observation.raw_data
        view.units.add(tag=1, alliance=raw.Self, orders=[raw.UnitOrder(ability_id=16)])
        view.units.add(tag=2, alliance=raw.Enemy, display_type=raw.Visible, orders=[raw.UnitOrder(ability_id=16)])
        view.units.add(tag=3, alliance=raw.Enemy, display_type=raw.Snapshot)
        view.units.add(tag=4, alliance=raw.Neutral, display_type=raw.Snapshot)
        view.units.add(tag=6, alliance=raw.Neutral, display_type=raw.Visible, unit_type=90000)
        view.event.dead_units.extend([5, 6])
        shown = {'units': [{'tag': 1, 'alliance': 'Self'}, {'tag': 2, 'alliance': 'Enemy'},
                           {'tag': 6, 'alliance': 'Neutral'}]}
        sanitized, own, visible = player_observation(observation, shown, {5})
        game = sanitized.observation.raw_data
        self.assertEqual({u.tag: len(u.orders) for u in game.units}, {1: 1, 2: 0, 4: 0})
        self.assertEqual(list(game.event.dead_units), [5])
        self.assertFalse(sanitized.chat)
        self.assertEqual(own, {1})
        self.assertEqual(visible, {1, 2})

    def test_observation_normalizes_only_own_order_ids_without_changing_native_frame(self):
        observation = sc.ResponseObservation()
        units = observation.observation.raw_data.units
        units.add(tag=1, alliance=raw.Self, orders=[
            raw.UnitOrder(ability_id=16),
            raw.UnitOrder(ability_id=90001, target_unit_tag=6, progress=0.5),
            raw.UnitOrder(ability_id=90002),
            raw.UnitOrder(ability_id=90003),
            raw.UnitOrder(ability_id=23),
        ])
        units.add(tag=2, alliance=raw.Enemy, display_type=raw.Visible, orders=[raw.UnitOrder(ability_id=90001)])
        units.add(tag=3, alliance=raw.Enemy, display_type=raw.Snapshot, orders=[raw.UnitOrder(ability_id=16)])
        shown = {'units': [{'tag': 1, 'alliance': 'Self'}, {'tag': 2, 'alliance': 'Enemy'}]}

        reply, _, _ = player_observation(observation, shown, set(), {16: 16, 23: 23, 90001: 16})

        own, enemy = reply.observation.raw_data.units
        self.assertEqual([order.ability_id for order in own.orders], [16, 16, 23])
        self.assertEqual((own.orders[1].target_unit_tag, own.orders[1].progress), (6, 0.5))
        self.assertEqual(enemy.tag, 2)
        self.assertFalse(enemy.orders)
        self.assertEqual([order.ability_id for order in units[0].orders], [16, 90001, 90002, 90003, 23])

    def test_raw_commands_cannot_control_opponent_or_target_hidden_units(self):
        action = sc.RequestAction()
        command = action.actions.add().action_raw.unit_command
        command.ability_id = 16
        command.unit_tags.append(17)
        command.target_unit_tag = 21
        self.assertEqual(checked_actions(action, {17}, {17, 20}, [0, 0, 20, 20], 64),
                         ([], [err.MustTargetVisibleUnit]))
        self.assertEqual(checked_actions(action, {20}, {17, 20, 21}, [0, 0, 20, 20], 64),
                         ([], [err.YouCantControlThatUnit]))

    def test_queries_cannot_retrieve_foreign_unit_abilities(self):
        request = query.RequestQuery()
        request.abilities.add(unit_tag=99)
        with self.assertRaises(ParticipantError):
            checked_query(request, {1}, [0, 0, 100, 100])

    def test_only_aiarena_may_omit_bot_license(self):
        with TemporaryDirectory() as temp:
            cache = Path(temp)
            archive = cache / 'bot.zip'
            with ZipFile(archive, 'w') as file:
                file.writestr('bot/player.py', 'pass')
            lock = {
                'archive': archive.name, 'include': ['bot/player.py'],
                'sha256': sha256(archive.read_bytes()).hexdigest(),
            }
            aiarena = lock | {'source': 'aiarena', 'page': 'https://aiarena.net/bots/1/'}
            target = cache / 'aiarena'
            stage_bot(aiarena, target, cache)
            self.assertTrue((target / 'bot/player.py').is_file())
            with self.assertRaisesRegex(RuntimeError, 'license missing'):
                stage_bot(aiarena | {'license_file': 'LICENSE'}, target, cache)
            with self.assertRaisesRegex(RuntimeError, 'SHA-256 mismatch'):
                stage_bot(aiarena | {'sha256': '0' * 64}, target, cache)

            github = lock | {'repository': 'https://github.com/upstream/bot',
                             'include': ['player.py', 'LICENSE'], 'license_file': 'LICENSE'}
            with self.assertRaisesRegex(RuntimeError, 'license missing'):
                stage_bot(github, cache / 'github', cache)
            with self.assertRaisesRegex(RuntimeError, 'license missing'):
                stage_bot(github | {'license_file': None}, cache / 'github', cache)

    def test_empty_sdk_query_is_valid_but_oversized_query_is_not(self):
        empty = query.RequestQuery(ignore_resource_requirements=True)
        self.assertIs(checked_query(empty, set(), [0, 0, 100, 100]), empty)
        oversized = query.RequestQuery()
        for _ in range(513):
            oversized.abilities.add(unit_tag=1)
        with self.assertRaisesRegex(ParticipantError, 'item limit'):
            checked_query(oversized, {1}, [0, 0, 100, 100])

    def test_offmap_placement_syntax_is_valid_but_nonfinite_points_are_not(self):
        probe = query.RequestQuery()
        probe.placements.add(ability_id=1152, target_pos={'x': 72, 'y': -0.5})
        self.assertIs(checked_query(probe, set(), [0, 0, 144, 160]), probe)
        for invalid in (float('nan'), float('inf'), 100000):
            probe.placements[0].target_pos.y = invalid
            with self.assertRaisesRegex(ParticipantError, 'placement'):
                checked_query(probe, set(), [0, 0, 144, 160])

    def test_data_mount_is_empty_private_tmpfs_and_only_opt_in(self):
        plain = sandbox('image', '--check', name='plain')
        writable = sandbox('image', '--check', name='data', data=True)
        self.assertFalse(any('/bot/data:' in arg for arg in plain))
        self.assertIn('/bot/data:rw,nosuid,nodev,noexec,size=16m,mode=1777', writable)
        self.assertEqual(writable[writable.index('--network') + 1], 'none')
        self.assertIn('--read-only', writable)
        self.assertFalse(any('/bot/MACRO/' in arg for arg in writable))
        with_logs = sandbox('image', '--check', name='logs', data=True, logs=True)
        self.assertIn('/bot/MACRO/Manager_macro/data:rw,nosuid,nodev,noexec,size=16m,mode=1777', with_logs)
        self.assertIn('/bot/MICRO/Micro_unite/data:rw,nosuid,nodev,noexec,size=16m,mode=1777', with_logs)

    def test_optional_overlays_are_discarded_before_rpc_not_acknowledged(self):
        with patch.dict('sys.modules', {'wire': wire}):
            player = importlib.import_module('arena.oss.player')
        client = SimpleNamespace(
            _debug_texts=[1], _debug_lines=[2], _debug_boxes=[3], _debug_spheres=[4],
            _execute=AsyncMock(),
        )
        asyncio.run(player.discard_debug_draw(client))
        self.assertTrue(all(not getattr(client, name) for name in (
            '_debug_texts', '_debug_lines', '_debug_boxes', '_debug_spheres')))
        client._execute.assert_not_called()

    def test_bundled_runtime_preserves_native_extensions_not_windows_code(self):
        with TemporaryDirectory() as temp:
            cache = Path(temp)
            archive = cache / 'runtime.zip'
            with ZipFile(archive, 'w') as zipped:
                for name in ('checkout/LICENSE', 'checkout/sc2pathlib.so', 'checkout/sc2pathlib.pyd'):
                    zipped.writestr(name, b'locked upstream bytes')
            spec = {
                'source': 'aiarena', 'archive': archive.name, 'page': 'https://example.invalid/bot',
                'sha256': sha256(archive.read_bytes()).hexdigest(), 'include': ['checkout'],
                'entry': {'runtime': 'python38'}, 'license_file': 'checkout/LICENSE',
            }
            stage_bot(spec, cache / 'bot', cache)
            self.assertTrue((cache / 'bot/checkout/sc2pathlib.so').is_file())
            self.assertFalse((cache / 'bot/checkout/sc2pathlib.pyd').exists())


class OssDebugBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_placement_queries_keep_order_and_mark_gateway_rejections(self):
        opponent = Opponent({}, 'image', timeout=1)
        opponent.bounds = [8, 8, 136, 152]
        opponent.info = sc.ResponseGameInfo()
        opponent.info.start_raw.map_size.x, opponent.info.start_raw.map_size.y = 144, 160
        request = query.RequestQuery(ignore_resource_requirements=True)
        for x, y in ((72, -0.5), (60.5, 152.5), (144.5, 10), (20, 20)):
            request.placements.add(ability_id=1152, target_pos={'x': x, 'y': y})
        request.abilities.add(unit_tag=1)
        native = query.ResponseQuery()
        native.placements.add(result=err.Success)
        native.placements.add(result=err.CantBuildTooCloseToResources)
        native.abilities.add(unit_tag=1)
        client = SimpleNamespace(request=AsyncMock(return_value=native))
        response = await opponent._query(request, {1}, client)
        forwarded = client.request.call_args.args[1]
        self.assertEqual([(p.target_pos.x, p.target_pos.y) for p in forwarded.placements],
                         [(60.5, 152.5), (20, 20)])
        self.assertTrue(forwarded.ignore_resource_requirements)
        self.assertEqual([a.unit_tag for a in forwarded.abilities], [1])
        self.assertEqual([p.result for p in response.placements], [
            err.CantBuildLocationInvalid, err.Success,
            err.CantBuildLocationInvalid, err.CantBuildTooCloseToResources])
        self.assertEqual([a.unit_tag for a in response.abilities], [1])
        self.assertEqual(opponent.rejected_placements, 2)
        self.assertEqual(len(request.placements), 4)

    async def test_all_offmap_placements_never_reach_native_engine(self):
        opponent = Opponent({}, 'image', timeout=1)
        opponent.bounds = [0, 0, 144, 160]
        request = query.RequestQuery()
        request.placements.add(ability_id=1152, target_pos={'x': 72, 'y': -0.5})
        client = SimpleNamespace(request=AsyncMock())
        response = await opponent._query(request, set(), client)
        self.assertEqual([p.result for p in response.placements], [err.CantBuildLocationInvalid])
        self.assertEqual(opponent.rejected_placements, 1)
        client.request.assert_not_called()

    async def test_debug_rpc_still_fails_closed_for_new_and_existing_entrants(self):
        for entry in ({}, {'disable_debug_draw': True}, {'disable_debug_service': True}):
            for command in ('draw', 'game_state'):
                with self.subTest(entry=entry, command=command):
                    opponent = Opponent({'entry': entry}, 'image', timeout=1)
                    opponent.process = object()
                    opponent.bounds = [0, 0, 100, 100]
                    request = sc.Request()
                    debug = request.debug.debug.add()
                    if command == 'draw':
                        debug.draw.text.add(text='diagnostic')
                    else:
                        debug.game_state = 1
                    opponent._receive = AsyncMock(return_value=request)
                    opponent._send = AsyncMock()
                    client = SimpleNamespace(request=AsyncMock())
                    with self.assertRaisesRegex(ParticipantError, 'disallowed'):
                        await opponent.step_sc2({'units': [], 'game_loop': 1}, sc.ResponseObservation(), client)
                    opponent._send.assert_not_called()
                    client.request.assert_not_called()



if __name__ == '__main__':
    unittest.main()
