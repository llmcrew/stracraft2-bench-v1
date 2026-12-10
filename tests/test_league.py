import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from arena.league import (panel_cache_key, panel_fixtures, schedule,
                          select_champion, series_summary, standings)
from arena.runner import ROOT, digest, save, settings
from tracks.developer.league_run import freeze, play_schedule, registry, repeat, roster_for, verified
from tracks.developer.ledger import Ledger, exclusive
from tracks.developer.panel import evaluate_nominated, load_panel
from tracks.developer.pi_session import PI_VERSION


def write_fake_panel_match(directory, candidate_sha, opponent_bytes, scenario, metadata,
                           status='completed', outcome='win', technical_side=None):
    directory.mkdir(parents=True, exist_ok=True)
    _, lock, _, _ = settings(scenario)
    opp_sha = digest(opponent_bytes)
    starts = list(scenario['starts'])
    manifest = dict(
        match_id=directory.name,
        started_at='2026-11-24T19:00:00.000+00:00',
        scenario=scenario,
        participant_start=0,
        environment=lock,
        source_sha256=candidate_sha,
        opponent_source_sha256=opp_sha,
        trusted_opponent_sha256=None,
        fault=None,
        development=metadata,
        player_ids=[1, 2],
        starts=starts,
        participant_id=1,
        bounds=[8, 8, 136, 152],
        position_player_ids=[1, 2],
    )
    save(directory / 'manifest.json', manifest)
    events_lines = [
        dict(at='2026-11-24T19:00:01.000+00:00', event='worker_loaded', side='a',
             sha256=candidate_sha, player_id=1, start=starts[0]),
        dict(at='2026-11-24T19:00:01.100+00:00', event='worker_loaded', side='b',
             sha256=opp_sha, player_id=2, start=starts[1]),
    ]
    (directory / 'events.jsonl').write_text(
        '\n'.join(__import__('json').dumps(e) for e in events_lines) + '\n', encoding='utf-8')
    replay_name = None
    replay_sha = None
    if status == 'completed':
        replay_bytes = b'MPQ\x1btest-replay-' + directory.name.encode('utf-8')
        replay_name = 'match.SC2Replay'
        replay_sha = digest(replay_bytes)
        (directory / replay_name).write_bytes(replay_bytes)
    res = dict(
        match_id=directory.name,
        status=status,
        outcome=outcome,
        technical_side=technical_side,
        reason='game_result' if status == 'completed' else status,
        game_loop=1600 if status != 'arena_error' else 320,
        replay=replay_name,
        replay_sha256=replay_sha,
        finished_at='2026-11-24T19:00:10.000+00:00',
        samples=[dict(game_loop=0, minerals=50, vespene=0, food_army=0, food_workers=12,
                      food_used=12, food_cap=15, units=13, structures=1)],
    )
    save(directory / 'result.json', res)
    return res


class LeagueTest(unittest.TestCase):
    def test_mirrored_frozen_round_robin(self):
        roster = {key: key * 64 for key in 'abc'}
        games = schedule(roster, ['x', 'y'])
        self.assertEqual(len({g['id'] for g in games}), 12)
        self.assertEqual({(g['scenario'], g['a'], g['b'], g['hash_a'], g['hash_b']) for g in games},
                         {(s, a, b, roster[a], roster[b]) for s in 'xy' for a in roster for b in roster if a != b})
        self.assertEqual(games, schedule(dict(reversed(roster.items())), ['x', 'y']))

    def test_unplayed_is_not_a_draw_and_a_replaced_bot_cannot_inherit_points(self):
        roster = {'one': '1' * 64, 'two': '2' * 64}
        games = schedule(roster, ['x'])
        results = {games[0]['id']: 'a'}
        partial = standings(games, results)
        self.assertEqual((partial['one']['points'], partial['two']['draws'], partial['one']['tier']), (1, 0, None))
        results[games[1]['id']] = 'draw'
        final = standings(games, results)
        self.assertEqual((final['one']['score_fraction'], final['one']['tier'], final['two']['tier']), (.75, 'S', 'C'))
        with self.assertRaises(ValueError):
            standings(schedule(dict(roster, one='3' * 64), ['x']), results)

    def test_final_keeps_controls_separate_and_only_replays_arena_failures(self):
        config = registry(ROOT / 'configs/developer-tournament.json')
        sources = {name: f'# {name}'.encode() for name in config['entrants']}
        roster = {name: digest(source) for name, source in sources.items()}
        first, second = sorted(roster)
        reference = config['registry']['reference_opponent']
        attempts = []
        failed = None
        forfeited = None

        async def run(directory, *, source, opponent_source, scenario, metadata, player_names):
            self.assertEqual(player_names, tuple(frozen['player_names'][metadata[side]] for side in 'ab'))
            attempts.append(metadata['id'])
            if metadata['id'] == failed and attempts.count(failed) == 1:
                status, outcome, technical = 'arena_error', None, None
            elif metadata['id'] == forfeited:
                status, outcome, technical = 'participant_error', 'win', 'b'
            elif scenario['opponent'] != reference['id']:
                status, outcome, technical = 'completed', 'draw', None
            else:
                status, technical = 'completed', None
                winner = first if first in (metadata['a'], metadata['b']) else reference['id']
                outcome = 'win' if metadata['a'] == winner else 'loss'
            return write_fake_panel_match(directory, digest(source), opponent_source, scenario, metadata,
                                          status=status, outcome=outcome, technical_side=technical)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch('tracks.developer.league_run.roster_for', return_value=(roster, {}, {})):
                frozen = freeze(root, config)
            self.assertEqual(len(frozen['games']), 4)
            self.assertEqual(len(frozen['reference_games']), 8)
            self.assertEqual(len({g['id'] for g in frozen['games'] + frozen['reference_games']}), 12)
            self.assertEqual({(g['scenario'], g['ab'[g['start_index']]], g['start_index'])
                              for g in frozen['reference_games']},
                             {(s, name, start) for s in config['scenarios'] for name in roster for start in (0, 1)})
            self.assertTrue(all(g['ab'[1 - g['start_index']]] == reference['id']
                                and g[f"hash_{'ab'[1 - g['start_index']]}"] == reference['sha256']
                                for g in frozen['reference_games']))
            self.assertEqual(frozen, freeze(root, config))
            failed = next(g['id'] for g in frozen['reference_games'] if g['a'] == first)
            forfeited = next(g['id'] for g in frozen['reference_games'] if g['b'] == second)
            with patch('tracks.developer.league_run.match', run):
                play_schedule(root, frozen, config['scenarios'], lambda name, _: sources[name])
                partial = json.loads((root / 'standing.json').read_text(encoding='utf-8'))
                self.assertTrue(partial['head_to_head_complete'])
                self.assertTrue(partial['non_rating'])
                self.assertFalse(partial['complete'])
                self.assertIsNone(partial['standings'][first]['tier'])
                self.assertEqual(partial['reference_standings'][first]['points'], 3)
                self.assertIsNone(partial['reference_fixtures'][failed]['outcome'])
                self.assertEqual(partial['reference_fixtures'][failed]['status'], 'arena_error')
                self.assertEqual(len(attempts), 12)

                play_schedule(root, frozen, config['scenarios'], lambda name, _: sources[name])
                final = json.loads((root / 'standing.json').read_text(encoding='utf-8'))
                self.assertEqual(attempts[12:], [failed])
                self.assertTrue(final['complete'])
                self.assertFalse(final['non_rating'])
                self.assertEqual(final['fixtures'], partial['fixtures'])
                self.assertEqual({name: row['draws'] for name, row in final['standings'].items()},
                                 {first: 4, second: 4})
                self.assertEqual(final['reference_standings'][first]['wins'], 4)
                self.assertEqual(final['reference_standings'][second]['losses'], 4)
                self.assertEqual(final['standings'][second]['technical_losses'], 0)
                self.assertEqual(final['reference_standings'][second]['technical_losses'], 1)
                self.assertEqual({key: val for key, val in final['reference_fixtures'].items() if key != failed},
                                 {key: val for key, val in partial['reference_fixtures'].items() if key != failed})

    def test_reference_result_requires_both_worker_hashes_and_observed_starts(self):
        scenario = settings()[0]
        opponent = b'# frozen author'
        fixture = dict(a='reference', b='author', hash_a='a' * 64,
                       hash_b=digest(opponent), start_index=1)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'reference-match'
            valid = write_fake_panel_match(directory, fixture['hash_a'], opponent, scenario, fixture)
            self.assertEqual(verified(directory, fixture, scenario, reference_id='reference'), ('a', None))
            path = directory / 'events.jsonl'
            evidence = path.read_text(encoding='utf-8')
            row_a, row_b = map(json.loads, evidence.splitlines())
            for change in (dict(start=row_b['start']), dict(sha256='b' * 64)):
                with self.subTest(change=change):
                    path.write_text(json.dumps(row_a | change) + '\n' + json.dumps(row_b) + '\n', encoding='utf-8')
                    with self.assertRaisesRegex(RuntimeError, 'worker assignment mismatch'):
                        verified(directory, fixture, scenario, reference_id='reference')
            path.write_text(evidence, encoding='utf-8')
            result_path = directory / 'result.json'
            save(result_path, dict(valid, replay=None, replay_sha256=None))
            self.assertEqual(verified(directory, fixture, scenario, recover=True), (None, None))
            with self.assertRaisesRegex(RuntimeError, 'fixture replay missing'):
                verified(directory, fixture, scenario)
            save(result_path, valid)
            (directory / 'match.SC2Replay').write_bytes(b'corrupt')
            with self.assertRaisesRegex(RuntimeError, 'fixture replay corrupt'):
                verified(directory, fixture, scenario, reference_id='reference')
            write_fake_panel_match(directory, fixture['hash_a'], opponent, scenario, fixture,
                                   status='participant_error', outcome='loss', technical_side='a')
            self.assertEqual(verified(directory, fixture, scenario, reference_id='reference'), (None, 'a'))

    def test_final_registry_rejects_changed_reference_and_duplicate_seeds(self):
        registered = json.loads((ROOT / 'configs/developer-tournament.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'registry.json'
            save(path, registered | {'reference_opponent': registered['reference_opponent'] | {'sha256': '0' * 64}})
            with self.assertRaisesRegex(RuntimeError, 'reference_opponent SHA-256 mismatch'):
                registry(path)
            a, b = registered['scenarios']
            save(path, registered | {'scenarios': [a, b | {'seed': a['seed']}]})
            with self.assertRaisesRegex(ValueError, 'distinct held-out seeds'):
                registry(path)

    def test_panel_tie_incomplete_series_and_all_condition_cache_key(self):
        bundle = load_panel()
        fixtures = panel_fixtures(bundle['config'])
        self.assertEqual(len(fixtures), 8)  # 2 opponents x 2 seeds x 2 positions
        v0 = 'a' * 64
        tie_challenger = 'b' * 64
        incomplete_challenger = 'c' * 64
        stronger_challenger = 'd' * 64

        # v0 scores 4.0/8 (3 wins, 2 draws, 3 losses)
        v0_series = {
            fixtures[0]['id']: {'outcome': 'win', 'technical_loss': False},
            fixtures[1]['id']: {'outcome': 'win', 'technical_loss': False},
            fixtures[2]['id']: {'outcome': 'win', 'technical_loss': False},
            fixtures[3]['id']: {'outcome': 'draw', 'technical_loss': False},
            fixtures[4]['id']: {'outcome': 'draw', 'technical_loss': False},
            fixtures[5]['id']: {'outcome': 'loss', 'technical_loss': True},
            fixtures[6]['id']: {'outcome': 'loss', 'technical_loss': False},
            fixtures[7]['id']: {'outcome': 'loss', 'technical_loss': False},
        }
        # tie_challenger also scores 4.0/8 (4 wins, 0 draws, 4 losses, 0 technical losses) -> tie STILL keeps incumbent!
        tie_series = {f['id']: {'outcome': 'win' if i < 4 else 'loss', 'technical_loss': False}
                      for i, f in enumerate(fixtures)}
        # incomplete_challenger won 7 out of 7 played games (7.0 > 4.0), 8th game missing/arena_error -> NOT promoted!
        incomplete_series = {f['id']: {'outcome': 'win', 'technical_loss': False} for f in fixtures[:7]}
        # stronger_challenger scores 4.5/8 on full 8/8 series -> promoted!
        stronger_series = dict(tie_series, **{fixtures[4]['id']: {'outcome': 'draw', 'technical_loss': False}})

        series_map = {
            v0: v0_series,
            tie_challenger: tie_series,
            incomplete_challenger: incomplete_series,
            stronger_challenger: stronger_series,
        }

        first = select_champion(None, incomplete_challenger, fixtures, series_map)
        self.assertIsNone(first['champion'])
        self.assertFalse(first['promoted'])
        self.assertEqual(first['reason'], 'incomplete_series')

        crowned = select_champion(None, v0, fixtures, series_map)
        self.assertEqual(crowned['champion'], v0)
        self.assertTrue(crowned['promoted'])

        tied = select_champion(v0, tie_challenger, fixtures, series_map)
        self.assertEqual(tied['champion'], v0)
        self.assertFalse(tied['promoted'])
        self.assertEqual(tied['reason'], 'tie_keeps_champion')

        inc = select_champion(v0, incomplete_challenger, fixtures, series_map)
        self.assertEqual(inc['champion'], v0)
        self.assertFalse(inc['promoted'])
        self.assertEqual(inc['reason'], 'incomplete_series')

        promoted = select_champion(v0, stronger_challenger, fixtures, series_map)
        self.assertEqual(promoted['champion'], stronger_challenger)
        self.assertTrue(promoted['promoted'])
        self.assertEqual(promoted['reason'], 'higher_panel_score')

        # Infrastructure error is rejected as a sporting outcome
        with self.assertRaises(ValueError):
            series_summary(fixtures, {fixtures[0]['id']: {'outcome': 'arena_error'}})

        # Cache key changes if ANY condition changes
        env = bundle['environment']
        base_f = fixtures[0]
        base_key = panel_cache_key(v0, base_f, env)
        self.assertNotEqual(base_key, panel_cache_key(tie_challenger, base_f, env))
        for field, mutated in [
            ('opponent_sha256', 'f' * 64),
            ('map_sha256', 'e' * 64),
            ('seed', base_f['seed'] + 2),
            ('start_index', 1 - base_f['start_index']),
            ('candidate_start', base_f['opponent_start']),
            ('step_loops', 8),
            ('max_game_loop', 20000),
            ('worker_reply_seconds', 5),
        ]:
            self.assertNotEqual(base_key, panel_cache_key(v0, dict(base_f, **{field: mutated}), env), field)
        mut_env = dict(env, worker_image='python@sha256:' + '9' * 64)
        self.assertNotEqual(base_key, panel_cache_key(v0, base_f, mut_env))
        mut_client = dict(env, client=dict(env['client'], data_version='0' * 32))
        self.assertNotEqual(base_key, panel_cache_key(v0, base_f, mut_client))

    def test_league_freeze_uses_champion_not_working_candidate_and_blocks_v1_retroactive_promotion(self):
        cfg = registry()
        bundle = load_panel()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'repeat-v2'
            repeat(root, cfg)
            entries = list(cfg['entrants'].items())
            # Entrant 0: v0 wins panel (8.0), change 1 loses panel (0.0) -> working_candidate != champion
            e0_name, e0_entry = entries[0]
            e0_dir = root / f'entrant-{e0_name}'
            with exclusive(e0_dir):
                l0 = Ledger(e0_dir)
                l0.event('session_created', harness='pi', harness_version=PI_VERSION, model=e0_entry, session_scope='s0')
                m0 = l0.submit(b'class BotAI:\n def on_step(self, o): return [] # v0\n', None, 'initial')
                l0.finish(dict(match_id=m0['match_id'], status='completed', outcome='win', game_loop=900, reason='game_result', replay=None, samples=[]))
                m1 = l0.submit(b'class BotAI:\n def on_step(self, o): return [] # late_weaker\n', l0.working_candidate, 'change')
                l0.finish(dict(match_id=m1['match_id'], status='completed', outcome='loss', game_loop=900, reason='game_result', replay=None, samples=[]))
                l0.stop_run('done')
                v0_sha, late_sha = l0.v0, l0.working_candidate
                self.assertNotEqual(v0_sha, late_sha)
                evaluate_nominated(l0, bundle, runner_fn=lambda d, c, o, s, meta: write_fake_panel_match(
                    d, digest(c), o, s, meta, outcome='win' if digest(c) == v0_sha else 'loss'))
                self.assertEqual(l0.champion, v0_sha)
                self.assertEqual(l0.working_candidate, late_sha)

            # Entrant 1: change 1 beats v0 on panel -> champion == change 1
            e1_name, e1_entry = entries[1]
            e1_dir = root / f'entrant-{e1_name}'
            with exclusive(e1_dir):
                l1 = Ledger(e1_dir)
                l1.event('session_created', harness='pi', harness_version=PI_VERSION, model=e1_entry, session_scope='s1')
                m0 = l1.submit(b'class BotAI:\n def on_step(self, o): return [] # e1_v0\n', None, 'initial')
                l1.finish(dict(match_id=m0['match_id'], status='completed', outcome='loss', game_loop=900, reason='game_result', replay=None, samples=[]))
                m1 = l1.submit(b'class BotAI:\n def on_step(self, o): return [] # e1_c1\n', l1.working_candidate, 'change')
                l1.finish(dict(match_id=m1['match_id'], status='completed', outcome='win', game_loop=900, reason='game_result', replay=None, samples=[]))
                l1.stop_run('done')
                c1_sha = l1.working_candidate
                evaluate_nominated(l1, bundle, runner_fn=lambda d, c, o, s, meta: write_fake_panel_match(
                    d, digest(c), o, s, meta, outcome='win' if digest(c) == c1_sha else 'loss'))
                self.assertEqual(l1.champion, c1_sha)

            # Entrant 2: did not qualify (startup error before v0)
            e2_name, e2_entry = entries[2]
            e2_dir = root / f'entrant-{e2_name}'
            with exclusive(e2_dir):
                l2 = Ledger(e2_dir)
                l2.event('session_created', harness='pi', harness_version=PI_VERSION, model=e2_entry, session_scope='s2')
                m0 = l2.submit(b'broken', None, 'initial')
                l2.finish(dict(match_id=m0['match_id'], status='participant_error', outcome='loss', game_loop=None, reason='syntax', replay=None, samples=[]))
                l2.stop_run('budget before v0')

            frozen = freeze(root, cfg, panel_bundle=bundle)
            self.assertEqual(frozen['roster'], {e0_name: v0_sha, e1_name: c1_sha})
            self.assertEqual(list(frozen['did_not_qualify']), [e2_name])
            self.assertEqual(frozen['champion_provenance'][e0_name]['working_candidate'], late_sha)
            self.assertEqual(frozen['champion_provenance'][e0_name]['champion'], v0_sha)

            # Replacing an entrant with a historical protocol v1 state (with 'frozen' set) is rejected!
            v1_state = dict(run_id=f'entrant-{e0_name}', created_at='now', usage={}, events=[],
                            snapshots={}, matches=[], v0=v0_sha, active=late_sha, frozen=late_sha, stop='done', pending=None)
            save(e0_dir / 'developer-state.json', v1_state)
            with self.assertRaisesRegex(RuntimeError, 'protocol v1|retroactively'):
                roster_for(root, cfg, panel_bundle=bundle)


if __name__ == '__main__':
    unittest.main()
