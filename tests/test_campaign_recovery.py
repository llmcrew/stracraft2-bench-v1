from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from tracks.developer.campaign import load, prepare
from tracks.developer.ledger import Ledger
from tests.test_campaign_ledger import SOURCE, finish


class PaidDecisionRecovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ledger = Ledger(self.root, campaign=True)
        self.enterContext(patch('tracks.developer.ledger.GitHistory'))
        self.enterContext(patch('tracks.developer.campaign.prompt', return_value='same slot'))
        self.initial = self.ledger.submit(SOURCE, kind='initial')['hash']
        finish(self.ledger)
        self.ledger.request('game-02', 'prompt', {}, [])

    def reserve(self, model):
        return prepare(self.ledger, model, 1, {}, {'id': 'mulebot'}, '')

    def test_interrupted_unconfirmed_request_is_not_repeated(self):
        model = Mock()
        with self.assertRaisesRegex(RuntimeError, 'unaccounted'):
            self.reserve(model)
        model.ask.assert_not_called()

    def test_provider_rejections_cannot_trigger_carry_on_resume(self):
        self.ledger.event('model_response', phase='game-02', request=1, stop_reason='quota_exhausted')
        n = self.ledger.request('game-02', 'prompt', {}, [])
        self.ledger.event('model_response', phase='game-02', request=n, stop_reason='provider_error')
        model = Mock()
        model.ask.return_value = {'keep': True, 'note': 'accepted after reset'}
        self.reserve(model)
        self.assertEqual(load(self.root / 'game-02-decision.json'), model.ask.return_value)
        model.ask.assert_called_once()

    def test_one_retry_after_restart_then_explicit_referee_carry(self):
        self.ledger.event('model_response', phase='game-02', request=1, stop_reason='error')
        def failure(*args, **kwargs):
            n = self.ledger.request('game-02', 'new-prompt', {}, [])
            self.ledger.event('model_response', phase='game-02', request=n, stop_reason='error')
            raise RuntimeError('incomplete')
        model = Mock()
        model.ask.side_effect = failure
        game = self.reserve(model)
        self.assertEqual(game['hash'], self.initial)
        self.assertEqual(game['campaign_slot'], 2)
        self.assertEqual(self.ledger.state['usage']['changes'], 0)
        self.assertTrue(load(self.root / 'game-02-decision.json')['carry_previous'])
        self.assertNotIn('note', load(self.root / 'game-02-decision.json'))
        self.assertEqual(game['match_id'], self.reserve(model)['match_id'])
        model.ask.assert_called_once()
