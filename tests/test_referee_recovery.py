import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from s2clientprotocol import sc2api_pb2 as sc

from arena import runner


class RefereeRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_final_observation_from_lagging_client_is_not_substituted(self):
        for verdict in (sc.Victory, sc.Defeat):
            first = sc.ResponseObservation(player_result=[sc.PlayerResult(player_id=1, result=sc.Victory)])
            second = sc.ResponseObservation(player_result=[sc.PlayerResult(player_id=1, result=verdict)])
            obs = [first, sc.ResponseObservation()]
            clients = [AsyncMock(), AsyncMock()]
            clients[1].request.side_effect = [sc.ResponseObservation(), runner.GameAlreadyEnded(), second]
            await runner._finish_observations(clients, obs, 16)
            self.assertEqual([o.player_result[0].result for o in obs], [sc.Victory, verdict])
            clients[0].request.assert_not_awaited()

    def test_temporary_windows_reader_lock_does_not_lose_new_checkpoint(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / 'state.json'
            runner.save(target, {'slot': 8})
            replace = Path.replace
            locked = PermissionError('reader has file open')
            locked.winerror = 5
            def transient(src, dest):
                self.assertEqual(json.loads(target.read_bytes()), {'slot': 8})
                if not attempts:
                    attempts.append(1)
                    raise locked
                return replace(src, dest)
            attempts = []
            with patch.object(Path, 'replace', transient):
                runner.save(target, {'slot': 9})
            self.assertEqual(json.loads(target.read_bytes()), {'slot': 9})
