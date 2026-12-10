import json
import tempfile
import unittest
from pathlib import Path

from arena.runner import ROOT, digest
from tracks.developer.iterations import render, verify_journal_sources
from tracks.developer.ledger import Ledger, exclusive
from tracks.developer.panel import evaluate_nominated, load_panel
from tracks.developer.pilot import audit_snapshots

from tests.test_developer_pilot import write_training_artifacts
from tests.test_league import write_fake_panel_match


class EditSheetTest(unittest.TestCase):
    def test_retry_keeps_failed_match_and_does_not_borrow_its_decision(self):
        snap = dict(hypothesis=dict(change_summary='было A, стало B', hypothesis='очередь пуста',
                                    prediction='очередь вырастет', evidence_match_id='previous', metric='units', at_loop=1200),
                    path='bot.py', diff='change.diff', attempt=2, parent='old', kind='change')
        base = dict(event='match_reserved', phase='training', hash='new', at='now')
        sheet = render(dict(run_id='r', snapshots={'new': snap}, events=[dict(base, match_id='failed'), dict(base, match_id='retry')],
                            matches=[dict(match_id='failed', status='arena_error', outcome=None, reason='timeout', replay=None)]))
        failed, pending = sheet.split('## Итерация 2 · `retry`')
        self.assertIn('Протокол:** v1', failed)
        self.assertIn('arena_error', failed)
        self.assertIn('Реплей:** не сохранён', failed)
        self.assertIn('было A, стало B', pending)
        self.assertIn('очередь пуста', pending)
        self.assertIn('Результат матча:** не записан', pending)
        self.assertNotIn('timeout', pending)

    @unittest.skipUnless(
        (ROOT / 'runs/league-sol-low-01/entrant-gpt-6-2-sol-low/iterations.md').exists(),
        'requires local historical run archive',
    )
    def test_historical_sol_low_journal_verified_from_sources_without_retroactive_champion(self):
        sol_dir = ROOT / 'runs/league-sol-low-01/entrant-gpt-6-2-sol-low'
        before = (sol_dir / 'iterations.md').read_bytes()
        verified = verify_journal_sources(sol_dir)
        self.assertEqual(verified['protocol_version'], 1)
        self.assertGreaterEqual(verified['snapshots_verified'], 11)
        self.assertGreaterEqual(verified['replays_verified'], 10)
        self.assertIn('статус `champion` Developer v2 задним числом не присваивается', verified['sheet'])
        self.assertEqual((sol_dir / 'iterations.md').read_bytes(), before)

    def test_v2_journal_separates_sections_resolves_all_links_and_detects_missing_sources(self):
        bundle = load_panel()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'v2-journal'
            with exclusive(root):
                ledger = Ledger(root)
                m0 = ledger.submit(b'class BotAI:\n    def on_step(self, o):\n        return []\n', None, 'initial')
                ledger.finish(write_training_artifacts(root, m0, status='completed', outcome='loss'))
                sha0 = ledger.v0

                # Change 1 without author note -> motive explicitly marked unknown
                m1 = ledger.submit(b'class BotAI:\n    def on_step(self, o):\n        return []  # v1\n', None, 'change')
                ledger.finish(write_training_artifacts(root, m1, status='completed', outcome='win', army_loop=1120))
                sha1 = ledger.working_candidate
                ledger.stop_run('done')

                evaluate_nominated(
                    ledger, bundle,
                    runner_fn=lambda d, c, o, s, meta: write_fake_panel_match(
                        d, digest(c), o, s, meta, outcome='win' if digest(c) == sha1 else 'loss'))

            report = verify_journal_sources(root)
            sheet = report['sheet']
            self.assertEqual(report['protocol_version'], 2)
            self.assertEqual(report['snapshots_verified'], 2)
            self.assertEqual(report['champion_transitions_verified'], 2)
            self.assertIn('**В коде изменилось:**', sheet)
            self.assertIn('**Пояснение автора:** не указано (мотив автора неизвестен; скрытые рассуждения не собираются).', sheet)
            self.assertIn('**В игре наблюдалось:**', sheet)
            self.assertIn('**Возможное объяснение редактора:**', sheet)
            self.assertIn('НОВЫЙ CHAMPION', sheet)

            # Removing a linked source file causes verify_journal_sources to fail immediately
            (root / 'snapshots' / sha1 / 'change.diff').unlink()
            with self.assertRaises(FileNotFoundError):
                verify_journal_sources(root)

    @unittest.skipUnless(
        (ROOT / 'runs/league-sol-low-01/entrant-gpt-6-2-sol-low/iterations.md').exists(),
        'requires local historical run archive',
    )
    def test_saved_snapshot_audit_journal_entries_independent_of_rejected_v10(self):
        sol_dir = ROOT / 'runs/league-sol-low-01/entrant-gpt-6-2-sol-low'
        sha_v0 = '8a4cf3b8e49629ba5c3cc3af47c08fdd7b4dc2c447e366f81d23f2c6e7a74b13'
        sha_07 = 'e0f9f0c534c93c13c184a6da28f7746f16e6027f9cd41367c038414aa936ef41'
        sha_10 = 'b6ac055ae6b48ff0a37afc5972e02fc3a52983f2f58e8b4de308e3686f2cf151'
        with tempfile.TemporaryDirectory() as tmp:
            a_dir = Path(tmp) / 'a'
            b_dir = Path(tmp) / 'b'
            audit_snapshots(a_dir, sol_dir, snapshot_hashes=[sha_v0, sha_07], run_panel=False)
            audit_snapshots(b_dir, sol_dir, snapshot_hashes=[sha_v0, sha_07, sha_10], run_panel=False)
            va = verify_journal_sources(a_dir)['sheet']
            vb = verify_journal_sources(b_dir)['sheet']
            sec_a = va.split('## Изменение 7 ·')[1]
            sec_b = vb.split('## Изменение 7 ·')[1].split('## Изменение 10 ·')[0]
            self.assertEqual(sec_a.strip(), sec_b.strip())


if __name__ == '__main__':
    unittest.main()
