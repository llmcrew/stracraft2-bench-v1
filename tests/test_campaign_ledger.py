import json
import operator
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tracks.developer.ledger import CAMPAIGN_LIMITS, LIMITS, Ledger


SOURCE = b'class BotAI: pass\n'


def finish(ledger, status='completed', game_loop: int | None = 100):
    return ledger.finish(dict(
        match_id=ledger.state['pending']['match_id'],
        status=status,
        outcome='loss' if status != 'arena_error' else None,
        game_loop=game_loop,
        reason=status,
        replay=None,
    ))


class CampaignLedgerContract(unittest.TestCase):
    def setUp(self):
        # Git publication has its own contract tests; these exercise reservations and budgets.
        self.history = self.enterContext(patch('tracks.developer.ledger.GitHistory')).return_value
        self.history.sync.return_value = {}
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_fixed_campaign_caps_persist_without_changing_default_limits(self):
        ledger = Ledger(self.root, campaign=True)
        self.assertEqual(ledger.left(), dict(requests=150, training=27, feedback_matches=27, changes=26))
        ledger.event('campaign_created')
        self.assertEqual(Ledger(self.root).left(), ledger.left())
        self.assertEqual(Ledger(self.root, campaign=True).state, ledger.state)
        default = Ledger(self.root / 'default')
        self.assertEqual(default.left(), LIMITS)
        self.assertEqual(LIMITS, dict(requests=150, training=16, feedback_matches=24, changes=10))
        with self.assertRaises(TypeError):
            operator.setitem(CAMPAIGN_LIMITS, 'training', 99)
        default.event('created')
        with self.assertRaisesRegex(ValueError, 'cannot convert'):
            Ledger(default.root, campaign=True)
        data = json.loads(ledger.path.read_text(encoding='utf-8'))
        data['budget_profile'] = 'campaign-99'
        ledger.path.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'unknown immutable budget profile'):
            Ledger(self.root)

    def test_unchanged_and_prior_versions_reserve_new_games_without_submissions(self):
        ledger = Ledger(self.root, campaign=True)
        first = ledger.submit(SOURCE, kind='initial')
        finish(ledger)
        second = ledger.submit(SOURCE + b'# changed\n')
        finish(ledger)
        published = self.history.record.call_count
        for sha in (second['hash'], first['hash'], first['hash']):
            with self.assertRaisesRegex(ValueError, 'previously submitted hash'):
                ledger.submit(ledger.read(sha))
            ledger.checkout(sha)
            reservation = ledger.reserve_training()
            self.assertEqual(reservation['hash'], sha)
            self.assertNotIn(reservation['match_id'], [row['match_id'] for row in ledger.state['matches']])
            self.assertNotIn('training_opponent', reservation)
            self.assertNotIn('campaign_ordinal', reservation)
            finish(ledger)
        self.assertEqual(len(ledger.state['snapshots']), 2)
        self.assertEqual(self.history.record.call_count, published)
        self.assertEqual(ledger.state['usage'], dict(requests=0, training=5, feedback_matches=5, changes=1))
        self.assertEqual(ledger.working_candidate, first['hash'])

    def test_technical_loss_can_be_followed_by_the_same_hash(self):
        for game_loop in (None, 100):
            with self.subTest(game_loop=game_loop):
                ledger = Ledger(self.root / str(game_loop), campaign=True)
                first = ledger.submit(SOURCE, kind='initial')
                finish(ledger, 'participant_error', game_loop)
                self.assertIsNone(ledger.v0)
                resumed = Ledger(ledger.root, campaign=True)
                reservation = resumed.reserve_training(first['hash'])
                self.assertNotEqual(reservation['match_id'], first['match_id'])
                self.assertEqual(reservation['hash'], first['hash'])
                finish(resumed)
                self.assertEqual(resumed.v0, first['hash'])
                self.assertEqual(resumed.state['usage']['training'], 2)
                self.assertEqual(resumed.state['usage']['changes'], 0)

    def test_27_independent_games_reach_cap_without_changes(self):
        ledger = Ledger(self.root, campaign=True)
        first = ledger.submit(SOURCE, kind='initial')
        finish(ledger)
        for _ in range(26):
            ledger.reserve_training(first['hash'])
            finish(ledger)
        self.assertEqual(len({row['match_id'] for row in ledger.state['matches']}), 27)
        self.assertEqual(ledger.left()['training'], 0)
        self.assertEqual(ledger.left()['feedback_matches'], 0)
        self.assertEqual(ledger.left()['changes'], 26)
        with self.assertRaisesRegex(ValueError, 'budget exhausted'):
            ledger.reserve_training()
        self.assertIsNone(ledger.state['pending'])
        self.assertEqual(len(ledger.state['matches']), 27)

    def test_26_changes_are_allowed_and_no_27th_change_is_debited(self):
        ledger = Ledger(self.root, campaign=True)
        ledger.submit(SOURCE, kind='initial')
        finish(ledger)
        for number in range(26):
            reservation = ledger.submit(SOURCE + f'# version {number}\n'.encode())
            self.assertEqual(reservation['attempt'], number + 1)
            finish(ledger)
        self.assertEqual(ledger.left()['changes'], 0)
        self.assertEqual(ledger.left()['training'], 0)
        with self.assertRaisesRegex(ValueError, 'budget exhausted'):
            ledger.submit(SOURCE + b'# version 27\n')
        self.assertEqual(len(ledger.state['snapshots']), 27)
        self.assertEqual(ledger.state['usage']['changes'], 26)

    def test_arena_error_retries_same_slot_without_spending_or_new_code(self):
        ledger = Ledger(self.root, campaign=True)
        first = ledger.submit(SOURCE, kind='initial')
        finish(ledger, 'arena_error', None)
        for _ in range(2):
            ledger = Ledger(self.root)
            with self.assertRaisesRegex(ValueError, 'retry unresolved arena_error'):
                ledger.reserve_training(first['hash'])
            with self.assertRaisesRegex(ValueError, 'retry unresolved arena_error'):
                ledger.submit(SOURCE + b'# changed\n')
            reservation = ledger.retry()
            self.assertEqual(reservation['hash'], first['hash'])
            self.assertNotEqual(reservation['match_id'], first['match_id'])
            self.assertEqual(ledger.state['usage']['training'], 1)
            self.assertEqual(ledger.state['usage']['feedback_matches'], 1)
            finish(ledger, 'arena_error', None)
        ledger.retry()
        finish(ledger)
        for _ in range(26):
            ledger.reserve_training()
            finish(ledger, 'arena_error' if ledger.left()['training'] == 0 else 'completed')
        self.assertEqual(ledger.left()['training'], 0)
        for _ in range(2):
            ledger = Ledger(self.root, campaign=True)
            ledger.retry()
            self.assertEqual(ledger.left()['training'], 0)
            finish(ledger, 'arena_error', None)
        ledger.retry()
        finish(ledger)
        self.assertEqual(sum(row['status'] != 'arena_error' for row in ledger.state['matches']), 27)
        with self.assertRaisesRegex(ValueError, 'budget exhausted'):
            ledger.reserve_training()

    def test_reservation_keeps_ownership_hash_pending_and_stop_guards(self):
        ledger = Ledger(self.root, campaign=True)
        with self.assertRaisesRegex(ValueError, 'prior training match'):
            ledger.reserve_training()
        first = ledger.submit(SOURCE, kind='initial')
        finish(ledger)
        for sha in ('0' * 64, '../bot.py'):
            with self.assertRaisesRegex(ValueError, 'existing own snapshot'):
                ledger.reserve_training(sha)
        source = ledger.snapshots / first['hash'] / 'bot.py'
        source.write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError, 'snapshot verification failed'):
            ledger.reserve_training()
        self.assertEqual(ledger.state['usage']['training'], 1)
        source.write_bytes(SOURCE)
        ledger.reserve_training()
        with self.assertRaisesRegex(ValueError, 'already pending'):
            ledger.reserve_training()
        self.assertEqual(ledger.state['usage']['training'], 2)
        finish(ledger)
        ledger.stop_run()
        with self.assertRaisesRegex(ValueError, 'after stop'):
            ledger.reserve_training()
        self.assertEqual(ledger.state['usage']['training'], 2)

    def test_default_ledger_retains_protective_limits_and_retry_debit(self):
        ledger = Ledger(self.root)
        ledger.submit(SOURCE, kind='initial')
        finish(ledger, 'arena_error', None)
        ledger.retry()
        self.assertEqual(ledger.state['usage']['training'], 2)
        self.assertEqual(ledger.state['usage']['feedback_matches'], 2)
        finish(ledger)
        with self.assertRaisesRegex(ValueError, 'requires a campaign ledger'):
            ledger.reserve_training()
        while ledger.left()['training']:
            ledger.debit('training', 'feedback_matches')
        with self.assertRaisesRegex(ValueError, 'budget exhausted'):
            ledger.debit('training', 'feedback_matches')
        self.assertEqual(ledger.state['usage']['training'], 16)
        self.assertEqual(ledger.left()['changes'], 10)


if __name__ == '__main__':
    unittest.main()
