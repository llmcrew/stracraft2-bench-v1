from contextlib import contextmanager, nullcontext
import errno
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tracks.developer import campaign, neon_campaign


class SharedLaneTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.base = self.root/'base'
        self.supplement = self.root/'supplement'
        self.base.mkdir()
        self.supplement.mkdir()
        (self.base/'.developer.lock').write_bytes(b'0')

    def test_waits_on_acquisition_only_and_preserves_base(self):
        before = (self.base/'.developer.lock').read_bytes()
        lock = Mock(side_effect=[OSError(errno.EACCES, 'busy'), nullcontext()])
        with patch.object(neon_campaign, 'exclusive', lock), patch.object(neon_campaign.time, 'sleep') as sleep:
            with neon_campaign.shared_lane(self.base, self.supplement):
                state = campaign.load(self.supplement/'supervisor-state.json')
                self.assertEqual(state['status'], 'training_lane')
        self.assertEqual(lock.call_count, 2)
        sleep.assert_called_once_with(7)
        self.assertEqual((self.base/'.developer.lock').read_bytes(), before)
        self.assertEqual(list(self.base.iterdir()), [self.base/'.developer.lock'])

    def test_body_oserror_is_not_retried(self):
        with patch.object(neon_campaign, 'exclusive', return_value=nullcontext()) as lock:
            with self.assertRaisesRegex(OSError, 'game failed'):
                with neon_campaign.shared_lane(self.base, self.supplement):
                    raise OSError(errno.EACCES, 'game failed')
        lock.assert_called_once_with(self.base)

    def test_stop_while_waiting_prevents_lane_entry(self):
        def stop(_):
            (self.supplement/'STOPPED').touch()
        with patch.object(neon_campaign, 'exclusive', side_effect=OSError(errno.EACCES, 'busy')) as lock:
            with patch.object(neon_campaign.time, 'sleep', side_effect=stop):
                with self.assertRaisesRegex(RuntimeError, 'STOPPED'):
                    with neon_campaign.shared_lane(self.base, self.supplement):
                        self.fail('stopped run acquired lane')
        lock.assert_called_once()

    def test_missing_base_lock_is_not_created(self):
        (self.base/'.developer.lock').unlink()
        with patch.object(neon_campaign, 'exclusive') as lock:
            with self.assertRaisesRegex(RuntimeError, 'lock is missing'):
                with neon_campaign.shared_lane(self.base, self.supplement):
                    self.fail('missing lock acquired')
        lock.assert_not_called()
        self.assertEqual(list(self.base.iterdir()), [])


class SupplementalTrainingTest(unittest.TestCase):
    def test_original_schedule_and_capture_share_lane_but_model_turns_do_not(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        author = neon_campaign.AUTHOR
        entrant = root/f'entrant-{author["name"]}'
        entrant.mkdir()
        ledger = SimpleNamespace(root=entrant, state={'matches': []}, read=Mock())
        events, scenarios = [], []
        in_lane = False

        @contextmanager
        def lane():
            nonlocal in_lane
            self.assertFalse(in_lane)
            in_lane = True
            events.append('enter')
            try:
                yield
            finally:
                events.append('exit')
                in_lane = False

        def ask(*args, **kwargs):
            self.assertFalse(in_lane)
            events.append('ask')

        model = SimpleNamespace(ask=ask)
        factory = Mock(return_value=model)

        def prepare(active_ledger, active_model, slot, spec, opponent, rules):
            self.assertIs(active_ledger, ledger)
            self.assertEqual(rules, 'same rules')
            active_model.ask()
            return {'match_id': f'training-{slot+1}', 'hash': 'frozen-source'}

        def play(active_ledger, pending, *, scenario):
            self.assertTrue(in_lane)
            events.append('play')
            scenarios.append(scenario)
            row = dict(pending, status='completed', outcome='win', reason='sporting')
            (entrant/pending['match_id']).mkdir()
            campaign.save(entrant/pending['match_id']/'participant-report.json', {})
            active_ledger.state['matches'].append(row)
            return row, {}

        def captured(*args):
            self.assertTrue(in_lane)
            events.append('capture')

        spec = dict(opponents=['first', 'second'], games_per_opponent=3, seeds=[1729, 1733, 1753],
                    scenario={'setup_timeout_seconds': 90})
        self.enterContext(patch.object(campaign, 'exclusive', return_value=nullcontext()))
        self.enterContext(patch.object(campaign, 'Ledger', return_value=ledger))
        self.enterContext(patch.object(campaign, 'prepare', side_effect=prepare))
        self.enterContext(patch.object(campaign, 'play', side_effect=play))
        self.enterContext(patch.object(campaign, 'training_report'))
        self.enterContext(patch.object(campaign, 'opponent_info', side_effect=lambda name: {'id': name, 'race': 'Terran'}))
        self.enterContext(patch.object(campaign.shutil, 'disk_usage', return_value=SimpleNamespace(free=4*1024**3)))
        self.enterContext(patch('tracks.developer.campaign_video.refresh', side_effect=captured))
        self.enterContext(patch('tracks.developer.campaign_video.record_pending', side_effect=captured))
        campaign.run_author(root, author, None, spec, 'same rules', model_factory=factory, lane=lane)
        factory.assert_called_once_with(ledger, {key: author[key] for key in ('name', 'model', 'thinking')}, None, api_key=None)
        self.assertEqual(events, ['ask', 'enter', 'play', 'capture', 'capture', 'exit'] * 6)
        self.assertEqual([s['seed'] for s in scenarios], [1729, 1733, 1753] * 2)
        self.assertEqual([s['participant_start'] for s in scenarios], [0, 1, 0] * 2)
        self.assertEqual([s['opponent'] for s in scenarios], ['first'] * 3 + ['second'] * 3)
        final = campaign.load(entrant/'final.json')
        self.assertEqual(final['hash'], 'frozen-source')
        self.assertEqual(final['match_id'], 'training-6')

    def test_stopped_training_never_requests_a_model_turn(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        (root/'STOPPED').touch()
        ledger = SimpleNamespace(state={'matches': []})
        with patch.object(campaign, 'exclusive', return_value=nullcontext()), patch.object(campaign, 'Ledger', return_value=ledger):
            with patch.object(campaign, 'prepare') as prepare:
                with self.assertRaisesRegex(RuntimeError, 'STOPPED'):
                    campaign.run_author(root, neon_campaign.AUTHOR, None,
                                        {'opponents': ['first'], 'games_per_opponent': 3}, '', model_factory=Mock())
        prepare.assert_not_called()


if __name__ == '__main__':
    unittest.main()
