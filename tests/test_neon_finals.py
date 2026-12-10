from contextlib import contextmanager
from itertools import combinations
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena.runner import digest, save
from tracks.developer import neon_finals as finals


class NeonFinals(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.base, self.root = Path(self.temp) / 'base', Path(self.temp) / 'neon'
        self.base.mkdir()
        self.root.mkdir()
        self.names = [f'original-{n}' for n in range(6)]
        self.spec: dict = dict(authors=[dict(name=n) for n in self.names], seeds=[1729, 1733, 1753],
                         scenario=dict(starts=[[1, 2], [3, 4]], map_sha256='f' * 64, participant_start=0),
                         environment=dict(worker_image='frozen-image'))
        save(self.base / 'campaign.json', self.spec)
        save(self.root / 'campaign.json', dict(self.spec, authors=[dict(name=finals.ENTRANT)]))
        self.sources = {name: f'# {name}\nclass BotAI: pass\n'.encode() for name in self.names + [finals.ENTRANT]}
        self.hashes = {name: digest(source) for name, source in self.sources.items()}
        for name, source in self.sources.items():
            folder = (self.root if name == finals.ENTRANT else self.base) / f'entrant-{name}'
            snapshot = folder / 'snapshots' / self.hashes[name]
            snapshot.mkdir(parents=True)
            (snapshot / 'bot.py').write_bytes(source)
            save(folder / 'final.json', dict(author=name, hash=self.hashes[name], match_id='training-last',
                                            source=f'snapshots/{self.hashes[name]}/bot.py'))
        points, rows = dict.fromkeys(self.names, 0.0), []
        for a, b in combinations(self.names, 2):
            for side in range(2):
                fixture = f'{a}-vs-{b}-{side}'
                first, second = (a, b) if not side else (b, a)
                dest = self.base / 'finals' / fixture
                self.artifact(dest, first, second, 'campaign_final', outcome='draw')
                rows.append(dict(a=a, b=b, fixture=fixture, status='completed', outcome_a='draw', replay='match.SC2Replay'))
                points[a] += 0.5
                points[b] += 0.5
        self.board: dict = dict(played=30, expected=30, points=points, matches=rows, leaders=self.names, complete=True)
        save(self.base / 'finals/standings.json', self.board)
        self.locked, self.acquisitions = False, 0

        @contextmanager
        def lane(base, root):
            self.assertEqual((base, root), (self.base, self.root))
            self.assertFalse(self.locked)
            self.acquisitions += 1
            self.locked = True
            try:
                yield
            finally:
                self.locked = False

        self.enterContext(patch('tracks.developer.neon_campaign.shared_lane', side_effect=lane))
        self.matches = []
        self.statuses = []

        async def play(dest, *, source, opponent_source, scenario, player_names, metadata):
            self.assertTrue(self.locked)
            self.assertFalse(dest.is_relative_to(self.base))
            first, second = player_names
            self.assertEqual(source, self.sources[first])
            self.assertEqual(opponent_source, self.sources[second])
            self.assertEqual(scenario, finals.fixture_scenario(self.spec, second))
            self.assertEqual(metadata, dict(phase='neon_supplement_final', a_sha256=self.hashes[first], b_sha256=self.hashes[second]))
            self.matches.append((dest, first, second))
            status = self.statuses.pop(0) if self.statuses else 'completed'
            return self.artifact(dest, first, second, metadata['phase'], status=status)

        self.enterContext(patch.object(finals, 'match', side_effect=play))

    def artifact(self, dest, first, second, phase, *, status='completed', outcome='win'):
        dest.mkdir(parents=True)
        if status == 'arena_error':
            result = dict(match_id=dest.name, status=status, outcome=None, reason='SC2 unavailable')
            save(dest / 'result.json', result)
            return result
        players = [dict(side=side, player_id=pid, player_name=name)
                   for side, pid, name in zip('ab', [1, 2], [first, second])]
        save(dest / 'manifest.json', dict(match_id=dest.name, source_sha256=self.hashes[first],
             opponent_source_sha256=self.hashes[second], scenario=finals.fixture_scenario(self.spec, second),
             environment=self.spec['environment'], player_names=[first, second], named_players=players,
             player_ids=[1, 2], starts=self.spec['scenario']['starts'], position_player_ids=[1, 2], participant_start=0,
             development=dict(phase=phase, a_sha256=self.hashes[first], b_sha256=self.hashes[second])))
        result: dict = dict(match_id=dest.name, status=status, outcome=outcome, reason='fixture', game_loop=100,
                      replay='match.SC2Replay', replay_sha256=digest(b'MPQ-test-replay'),
                      replay_names_verified=True, replay_players=players)
        if status == 'participant_error':
            result.update(technical_side='b', game_loop=None, replay=None, replay_sha256=None)
        else:
            (dest / 'match.SC2Replay').write_bytes(b'MPQ-test-replay')
        save(dest / 'result.json', result)
        workers = [dict(event='worker_loaded', side=side, sha256=self.hashes[name], player_id=pid, start=start)
                   for side, name, pid, start in zip('ab', [first, second], [1, 2], self.spec['scenario']['starts'])]
        workers.append(dict(event='match_finished', **result))
        (dest / 'events.jsonl').write_text('\n'.join(json.dumps(w) for w in workers), encoding='utf-8')
        return result

    def finish(self):
        finals.finish(self.base, self.root)
        return finals.load(self.root / 'finals/standings.json')

    def test_additive_mirrored_and_resumable_without_base_writes(self):
        before = {str(p.relative_to(self.base)): p.read_bytes() for p in self.base.rglob('*') if p.is_file()}
        board = self.finish()
        self.assertEqual(len(self.matches), 12)
        self.assertEqual(board['played'], 42)
        self.assertTrue(board['complete'])
        self.assertEqual(board['base_points'], self.board['points'])
        self.assertEqual(board['base_matches'], self.board['matches'])
        self.assertEqual(board['matches'][:30], self.board['matches'])
        self.assertEqual(board['points'], dict.fromkeys(self.names + [finals.ENTRANT], 6))
        for name in self.names:
            self.assertEqual([(a, b) for _, a, b in self.matches if name in (a, b)],
                             [(finals.ENTRANT, name), (name, finals.ENTRANT)])
        self.assertEqual(self.finish(), board)
        self.assertEqual(len(self.matches), 12)
        self.assertEqual(before, {str(p.relative_to(self.base)): p.read_bytes() for p in self.base.rglob('*') if p.is_file()})

    def test_waits_for_all_nominees_and_complete_base_without_owning_lane(self):
        board_path = self.base / 'finals/standings.json'
        save(board_path, dict(self.board, complete=False))
        nominee = self.base / f'entrant-{self.names[-1]}/final.json'
        final = nominee.read_bytes()
        nominee.unlink()
        waits = []

        def advance(_):
            self.assertFalse(self.locked)
            self.assertEqual(self.acquisitions, 0)
            waits.append(1)
            if len(waits) == 1:
                save(board_path, self.board)
            else:
                nominee.write_bytes(final)

        with patch.object(finals.time, 'sleep', side_effect=advance):
            self.finish()
        self.assertEqual(len(waits), 2)
        self.assertEqual(self.acquisitions, 1)

    def test_infrastructure_failure_pauses_then_retries_without_replaying_success(self):
        self.statuses = ['completed', 'arena_error']
        with self.assertRaisesRegex(RuntimeError, 'infrastructure failure'):
            self.finish()
        board = finals.load(self.root / 'finals/standings.json')
        self.assertEqual((board['played'], board['additional_played'], board['complete']), (31, 1, False))
        self.assertEqual(board['points'][finals.ENTRANT], 1)
        failed = self.matches[-1][0]
        self.assertTrue((self.root / 'finals/paused.json').is_file())
        board = self.finish()
        self.assertTrue(board['complete'])
        self.assertEqual(len(self.matches), 13)
        self.assertEqual(self.matches[2][0], failed.with_name('attempt-002'))
        self.assertTrue((failed / 'result.json').is_file())
        self.assertFalse((self.root / 'finals/paused.json').exists())

    def test_technical_result_is_recorded_but_scores_no_points(self):
        self.statuses = ['participant_error']
        board = self.finish()
        self.assertEqual(board['additional_played'], 12)
        self.assertEqual(board['points'][finals.ENTRANT], 5)
        self.assertEqual(board['points'][self.names[0]], 6)
        self.assertEqual(board['matches'][30]['status'], 'participant_error')

    def test_unverified_base_result_is_never_attributed_or_replayed(self):
        replay = self.base / 'finals' / self.board['matches'][0]['fixture'] / 'match.SC2Replay'
        replay.write_bytes(b'MPQ-corrupt')
        with self.assertRaisesRegex(RuntimeError, 'corrupt final replay'):
            self.finish()
        self.assertEqual(self.matches, [])
        self.assertFalse((self.root / 'finals/standings.json').exists())

    def test_changed_frozen_nominee_hash_pauses(self):
        self.finish()
        final = self.root / f'entrant-{finals.ENTRANT}/final.json'
        data = finals.load(final)
        (final.parent / data['source']).write_bytes(b'changed')
        with self.assertRaisesRegex(RuntimeError, 'hash mismatch'):
            self.finish()
        self.assertEqual(len(self.matches), 12)

    def test_corrupt_supplemental_replay_is_not_replayed(self):
        self.finish()
        dest = self.matches[0][0]
        (dest / 'match.SC2Replay').write_bytes(b'MPQ-corrupt')
        with self.assertRaisesRegex(RuntimeError, 'corrupt final replay'):
            self.finish()
        self.assertEqual(len(self.matches), 12)

    def test_changed_resolved_outcome_cannot_replace_immutable_evidence(self):
        self.finish()
        dest = self.matches[0][0]
        result = finals.load(dest / 'result.json')
        result['outcome'] = 'loss'
        save(dest / 'result.json', result)
        events_path = dest / 'events.jsonl'
        events = [json.loads(line) for line in events_path.read_text(encoding='utf-8').splitlines()]
        events[-1]['outcome'] = 'loss'
        events_path.write_text('\n'.join(json.dumps(row) for row in events), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'conflicts with evidence'):
            self.finish()
        self.assertEqual(len(self.matches), 12)

    def test_stopped_and_incomplete_attempt_never_launch(self):
        for folder in (self.base, self.root):
            with self.subTest(folder=folder):
                (folder / 'STOPPED').touch()
                with self.assertRaisesRegex(RuntimeError, 'STOPPED'):
                    self.finish()
                self.assertEqual(self.matches, [])
                (folder / 'STOPPED').unlink()
        fixture = self.root / 'finals' / f'{finals.ENTRANT}-vs-{self.names[0]}-0'
        (fixture / 'attempt-001').mkdir(parents=True)
        with self.assertRaisesRegex(RuntimeError, 'needs inspection'):
            self.finish()
        self.assertEqual(self.matches, [])


if __name__ == '__main__':
    unittest.main()
