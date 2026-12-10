import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from s2clientprotocol import raw_pb2 as raw, sc2api_pb2 as sc

from arena.gateway import ParticipantError, actions, view
from arena.runner import ROOT, digest, save, settings
from tracks.developer.ledger import Ledger, exclusive
from tracks.developer.opponents import macro_defense, raider_pressure
from tracks.developer.panel import evaluate_candidate, load_panel
from tracks.developer.pilot import audit_snapshots, compare, develop, status_payload

from tests.test_league import write_fake_panel_match


def write_training_artifacts(root, reservation, status='completed', outcome='loss', game_loop=2800,
                             army_loop=1600, action_batches=12):
    folder = root / reservation['match_id']
    folder.mkdir(parents=True, exist_ok=True)
    scenario, lock, _, _ = settings()
    manifest = dict(
        match_id=reservation['match_id'],
        started_at='2026-11-24T19:00:00.000+00:00',
        scenario=scenario,
        participant_start=0,
        environment=lock,
        source_sha256=reservation['hash'],
        opponent_source_sha256=None,
        trusted_opponent_sha256='0' * 64,
        fault=None,
        development=reservation,
        player_ids=[1, 2],
        starts=scenario['starts'],
        participant_id=1,
        bounds=[8, 8, 136, 152],
        position_player_ids=[1, 2],
    )
    save(folder / 'manifest.json', manifest)
    player_lines = []
    for idx in range(action_batches):
        loop = 16 * (idx + 1)
        aid = 319 if idx == 0 else (321 if idx == 1 else 560)
        player_lines.append(json.dumps(dict(
            at='2026-11-24T19:00:01.000+00:00',
            event='actions',
            game_loop=loop,
            commands=[dict(ability=aid, unit_tags=[100 + idx], queue=False, point=None, target=None)],
            results=[1 if idx % 5 != 4 else 2],
        )))
    (folder / 'player-1.jsonl').write_text('\n'.join(player_lines) + '\n', encoding='utf-8')
    samples = []
    if game_loop is not None:
        for lp in range(0, game_loop + 1, 448):
            samples.append(dict(
                game_loop=lp,
                minerals=120,
                vespene=0,
                food_army=4 if (army_loop is not None and lp >= army_loop) else 0,
                food_workers=14,
                food_used=18 if (army_loop is not None and lp >= army_loop) else 14,
                food_cap=23 if lp >= 896 else 15,
                units=18,
                structures=3 if lp >= 896 else 1,
            ))
    replay = None
    replay_sha = None
    if status == 'completed':
        data = b'MPQ\x1btraining-' + reservation['match_id'].encode('utf-8')
        replay = 'match.SC2Replay'
        replay_sha = digest(data)
        (folder / replay).write_bytes(data)
    res = dict(
        match_id=reservation['match_id'],
        status=status,
        outcome=outcome,
        game_loop=game_loop,
        reason='game_result' if status == 'completed' else status,
        replay=replay,
        replay_sha256=replay_sha,
        samples=samples,
    )
    save(folder / 'result.json', res)
    return res


class DeveloperContract(unittest.TestCase):
    def test_public_notes_survive_initial_repair_change_checkout_and_stop(self):
        asked = []

        class PublicModel:
            def __init__(self, ledger):
                self.ledger = ledger

            def ask(self, phase, prompt):
                self.ledger.request(phase, f'visible/{len(asked)}.prompt.txt', {'name': 'public-test'}, [])
                asked.append((phase, prompt))
                if len(asked) == 1:
                    return {'code': 'broken', 'note': 'Initial design; no match evidence yet.'}
                if len(asked) == 2:
                    return {'code': 'class BotAI: pass # repair\n', 'note': 'Repair the reported startup error.'}
                if len(asked) == 3:
                    return {'code': 'class BotAI: pass # change\n', 'note': 'Change after the available training loss.'}
                if len(asked) == 4:
                    return {'checkout': self.ledger.v0, 'note': 'Return to the admitted baseline.'}
                return {'stop': True, 'working_candidate': self.ledger.v0,
                        'note': 'Stop after comparing the recorded losses.'}

        def fake_play(ledger, reservation, scenario=None):
            failed = reservation['kind'] == 'initial'
            result = write_training_artifacts(ledger.root, reservation,
                                             status='participant_error' if failed else 'completed',
                                             game_loop=None if failed else 2800)
            return ledger.finish(result), result

        with tempfile.TemporaryDirectory() as directory:
            ledger = Ledger(directory)
            develop(ledger, model_factory=PublicModel, calibration=False, run_panel=False, play_fn=fake_play)
            self.assertEqual([phase for phase, _ in asked],
                             ['initial', 'startup-repair', 'change', 'change', 'change'])
            for _, prompt in asked:
                self.assertIn('"note"', prompt)
                self.assertIn('не раскрывай цепочку мыслей', prompt)
                self.assertIn('не придумывай наблюдения', prompt)
            self.assertEqual([snapshot['author_note'] for snapshot in ledger.state['snapshots'].values()],
                             ['Initial design; no match evidence yet.', 'Repair the reported startup error.',
                              'Change after the available training loss.'])
            checkouts = [event for event in ledger.state['events'] if event['event'] == 'working_candidate_selected']
            self.assertEqual([event['reason'] for event in checkouts],
                             ['Return to the admitted baseline.', 'Stop after comparing the recorded losses.'])
            self.assertEqual(ledger.state['stop'], 'participant_stopped')
            stopped = ledger.state['events'][-1]
            self.assertEqual(stopped['event'], 'development_stopped')
            self.assertEqual(stopped['author_note'], 'Stop after comparing the recorded losses.')
            self.assertEqual(Ledger(directory).state, ledger.state)

    def test_zero_iterations_blocks_startup_repair_and_resume_counts_unanswered_request(self):
        for status, limit in [('participant_error', 0), ('completed', 1)]:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                ledger = Ledger(root)
                ledger.request('initial', 'first.txt', {}, [])
                initial = ledger.submit(b'class BotAI: pass\n', None, 'initial')
                result = write_training_artifacts(root, initial, status=status,
                                                  game_loop=100 if status == 'completed' else None)
                ledger.finish(result)
                if limit:
                    ledger.request('change', 'second.txt', {}, [])  # interrupted before a new snapshot
                resumed = Ledger(root)
                develop(resumed, iteration_limit=limit, model_factory=lambda _: None,
                        calibration=False, run_panel=False)
                self.assertEqual(resumed.state['stop'], 'iteration_limit')
                self.assertEqual(resumed.state['usage']['requests'], 1 + limit)
                self.assertEqual(len(resumed.state['snapshots']), 1)

    def test_fog_action_boundary_and_frozen_panel_opponents(self):
        o = sc.Observation(game_loop=224)
        own = o.raw_data.units.add(alliance=raw.Self, tag=10, unit_type=45, display_type=raw.Visible)
        enemy = o.raw_data.units.add(alliance=raw.Enemy, tag=20, unit_type=45, display_type=raw.Hidden)
        shown = view(o, [0, 0], [[0, 0], [1, 1]], [0, 0, 20, 20])
        enemy.pos.x = 5
        actual = view(o, [0, 0], [[0, 0], [1, 1]], [0, 0, 20, 20])
        self.assertEqual(shown, actual)
        for invalid in ([{'debug': 'god'}], [{'ability': 3674, 'units': [own.tag], 'target': enemy.tag}],
                        [{'ability': 3674, 'units': [enemy.tag], 'point': [1, 1]}]):
            with self.assertRaises(ParticipantError):
                actions(invalid, shown)
        self.assertEqual(actions([{'ability': 3674, 'units': [10], 'point': [1, 1]}], shown)[0]
                         .action_raw.unit_command.unit_tags[:], [10])

        # Validate both frozen panel opponents produce gateway-valid commands across game phases
        for bot_cls in (raider_pressure.BotAI, macro_defense.BotAI):
            bot = bot_cls()
            for loop, mins, army in ((0, 50, 0), (320, 180, 0), (1600, 250, 4), (7000, 400, 14)):
                obs = dict(
                    game_loop=loop,
                    start=[114.5, 25.5],
                    starts=[[114.5, 25.5], [29.5, 134.5]],
                    bounds=[8, 8, 136, 152],
                    minerals=mins,
                    vespene=0,
                    food_army=army,
                    food_workers=14,
                    food_used=14 + army,
                    food_cap=31,
                    units=[
                        dict(tag=1, type=18, alliance='Self', x=114.5, y=25.5, health=1500, build=1.0,
                             orders=[], energy=0, addon=0, assigned=12, ideal=16),
                        dict(tag=2, type=132, alliance='Self', x=110.5, y=25.5, health=1500, build=1.0,
                             orders=[], energy=60, addon=0, assigned=0, ideal=16),
                        dict(tag=3, type=19, alliance='Self', x=108.0, y=28.0, health=400, build=1.0,
                             orders=[], energy=0, addon=0, assigned=0, ideal=0),
                        dict(tag=4, type=21, alliance='Self', x=106.5, y=31.5, health=1000, build=1.0,
                             orders=[], energy=0, addon=0, assigned=0, ideal=0),
                        *[dict(tag=10 + i, type=45, alliance='Self', x=115.0 + i * 0.5, y=24.0, health=45,
                               build=1.0, orders=[], energy=0, addon=0, assigned=0, ideal=0) for i in range(12)],
                        *[dict(tag=40 + i, type=48, alliance='Self', x=105.0 + i * 0.5, y=32.0, health=45,
                               build=1.0, orders=[], energy=0, addon=0, assigned=0, ideal=0) for i in range(army)],
                        dict(tag=90, type=341, alliance='Neutral', x=118.5, y=22.5, health=10000, build=1.0,
                             mineral_contents=1500, vespene_contents=0),
                        dict(tag=99, type=48, alliance='Enemy', x=100.0, y=35.0, health=45, build=1.0),
                    ],
                )
                cmds = bot.on_step(obs)
                actions(cmds, obs)  # Must never raise ParticipantError

    def test_single_cycle_workflow_full_rewrite_and_eleventh_rejected_by_fresh_process(self):
        bundle = load_panel()
        asked = []

        class FakeModel:
            def __init__(self, ledger):
                self.ledger = ledger

            def ask(self, phase, prompt):
                self.ledger.request(phase, f'visible/{len(asked)+1:03d}-{phase}.prompt.txt', {'name': 'fake'}, ['fake'])
                asked.append((phase, prompt))
                if phase == 'initial':
                    return {'code': 'class BotAI:\n    def on_step(self, o):\n        return []\n'}
                idx = self.ledger.state['usage']['changes'] + 1
                if idx == 2:
                    # Full multi-function rewrite with zero explanation/hypothesis/prediction
                    lines = ['class BotAI:', '    def __init__(self):', '        self.step_no = 0']
                    lines += [f'    def helper_{k}(self, x):\n        return x + {k}' for k in range(45)]
                    lines += ['    def on_step(self, o):', '        self.step_no += 1', '        return []']
                    return {'code': '\n'.join(lines) + '\n'}
                return {'code': f'class BotAI:\n    # multi-version plan step {idx}\n    def on_step(self, o):\n        return []\n'}

        def fake_play(ledger, reservation, scenario=None):
            res = write_training_artifacts(ledger.root, reservation, status='completed', outcome='loss', action_batches=120)
            return ledger.finish(res), res

        def fake_panel(directory, cand_bytes, opp_bytes, scenario, metadata):
            return write_fake_panel_match(directory, digest(cand_bytes), opp_bytes, scenario, metadata, outcome='draw')

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with exclusive(root):
                ledger = Ledger(root)
                develop(ledger, max_cycles=10, model_factory=FakeModel, calibration=False,
                        panel=bundle, run_panel=True, play_fn=fake_play, panel_runner=fake_panel)
                # Exactly 1 initial + 10 single-turn change requests = 11 requests (not 31!)
                self.assertEqual([p for p, _ in asked], ['initial'] + ['change'] * 10)
                self.assertEqual(ledger.left()['changes'], 0)
                for _, prompt in asked:
                    self.assertNotIn('panel_score', prompt)
                    self.assertNotIn('belshir-panel-v2', prompt)
                    self.assertNotIn('raider_pressure', prompt)
                    self.assertNotIn('macro_defense', prompt)
                # Rewrite snapshot detected automatically without author questionnaire
                rewrite_snaps = [s for s in ledger.state['snapshots'].values()
                                 if s.get('diff_stats', {}).get('scope') == 'full_rewrite']
                self.assertEqual(len(rewrite_snaps), 2)
                self.assertIsNone(rewrite_snaps[0]['author_note'])
                # Whole-match commands counted across all 120 action batches without 80-event truncation
                last_report = json.loads((root / ledger.state['matches'][-1]['match_id'] / 'participant-report.json').read_text(encoding='utf-8'))
                self.assertEqual(last_report['commands']['total_commands'], 120)
                self.assertEqual(last_report['commands']['commands_omitted_from_totals'], 0)
                self.assertNotIn('champion', last_report)
                self.assertNotIn('panel', last_report)

            # 11th change rejected even in a fresh OS process when stop is cleared or before stop
            eleventh = """
from pathlib import Path
from tracks.developer.ledger import Ledger, exclusive
import json, sys
p = Path(sys.argv[1])
with exclusive(p):
    raw = json.loads((p / 'developer-state.json').read_text(encoding='utf-8'))
    raw['stop'] = None
    (p / 'developer-state.json').write_text(json.dumps(raw), encoding='utf-8')
    l = Ledger(p)
    assert l.left()['changes'] == 0
    try:
        l.submit(b'class BotAI:\\n def on_step(self, o): return [] # 11th\\n', l.working_candidate, 'change')
    except ValueError as e:
        assert 'budget exhausted' in str(e), e
    else:
        raise AssertionError('eleventh admitted')
    assert l.state['pending'] is None
    assert l.state['events'][-1]['event'] == 'submission_rejected'
"""
            subprocess.run([sys.executable, '-c', eleventh, directory], check=True)

    def test_pointer_separation_parentage_broken_code_and_checkout(self):
        bundle = load_panel()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with exclusive(root):
                ledger = Ledger(root)
                # v0 completes training and scores 4.0/8 on panel (4 wins, 4 losses)
                c_v0 = b'class BotAI:\n def on_step(self, o): return [] # v0\n'
                m0 = ledger.submit(c_v0, None, 'initial')
                ledger.finish(write_training_artifacts(root, m0, status='completed', outcome='loss'))
                sha_v0 = ledger.v0
                self.assertEqual((ledger.v0, ledger.working_candidate, ledger.champion), (sha_v0, sha_v0, None))

                fixtures = bundle['fixtures']
                win_count_by_sha = {sha_v0: 4}

                def panel_runner(d, cand_bytes, opp_bytes, scenario, metadata):
                    csha = digest(cand_bytes)
                    fidx = next(i for i, f in enumerate(fixtures) if f['id'] == metadata['fixture_id'])
                    outcome = 'win' if fidx < win_count_by_sha[csha] else 'loss'
                    return write_fake_panel_match(d, csha, opp_bytes, scenario, metadata, outcome=outcome)

                evaluate_candidate(ledger, sha_v0, bundle, runner_fn=panel_runner)
                self.assertEqual(ledger.champion, sha_v0)

                # Change A loses training AND scores 1.0/8 on panel -> working_candidate moves to A, champion stays v0!
                c_a = b'class BotAI:\n def on_step(self, o): return [] # A_part1\n'
                ma = ledger.submit(c_a, None, 'change')
                self.assertEqual(ma['parent'], sha_v0)
                ledger.finish(write_training_artifacts(root, ma, status='completed', outcome='loss'))
                sha_a = digest(c_a)
                win_count_by_sha[sha_a] = 1
                evaluate_candidate(ledger, sha_a, bundle, runner_fn=panel_runner)
                self.assertEqual(ledger.working_candidate, sha_a)
                self.assertEqual(ledger.champion, sha_v0)

                # Change B builds on top of A (default parent == working_candidate == A!) and scores 6.0/8 -> becomes champion!
                c_b = b'class BotAI:\n def on_step(self, o): return [] # B_completes_A\n'
                mb = ledger.submit(c_b, None, 'change')
                self.assertEqual(mb['parent'], sha_a)
                ledger.finish(write_training_artifacts(root, mb, status='completed', outcome='win'))
                sha_b = digest(c_b)
                win_count_by_sha[sha_b] = 6
                evaluate_candidate(ledger, sha_b, bundle, runner_fn=panel_runner)
                self.assertEqual(ledger.champion, sha_b)
                self.assertEqual(ledger.working_candidate, sha_b)

                # Change C has a runtime participant_error -> working_candidate advances to C for repair, but C cannot be champion!
                c_c = b'class BotAI:\n def on_step(self, o): raise RuntimeError("bug") # C\n'
                mc = ledger.submit(c_c, None, 'change')
                self.assertEqual(mc['parent'], sha_b)
                ledger.finish(write_training_artifacts(root, mc, status='participant_error', outcome='loss', game_loop=320))
                sha_c = digest(c_c)
                self.assertEqual(ledger.working_candidate, sha_c)
                self.assertFalse(ledger.state['snapshots'][sha_c]['admitted'])
                self.assertEqual(ledger.champion, sha_b)
                with self.assertRaisesRegex(ValueError, 'admitted'):
                    evaluate_candidate(ledger, sha_c, bundle, runner_fn=panel_runner)

                # Change D repairs C (parent == C) and ties B (6.0/8 == 6.0/8) -> tie keeps B as champion, working_candidate == D!
                c_d = b'class BotAI:\n def on_step(self, o): return [] # D_fixed_C\n'
                md = ledger.submit(c_d, None, 'change')
                self.assertEqual(md['parent'], sha_c)
                ledger.finish(write_training_artifacts(root, md, status='completed', outcome='win'))
                sha_d = digest(c_d)
                win_count_by_sha[sha_d] = 6
                decision = evaluate_candidate(ledger, sha_d, bundle, runner_fn=panel_runner)
                self.assertFalse(decision['promoted'])
                self.assertEqual(decision['reason'], 'tie_keeps_champion')
                self.assertEqual(ledger.champion, sha_b)
                self.assertEqual(ledger.working_candidate, sha_d)

                # Explicit return to earlier snapshot sha_v0 moves only working_candidate, keeping champion == B and budget spent
                spent_before = dict(ledger.state['usage'])
                ledger.checkout(sha_v0, reason='branch from baseline')
                self.assertEqual(ledger.working_candidate, sha_v0)
                self.assertEqual(ledger.champion, sha_b)
                self.assertEqual(ledger.state['usage'], spent_before)

    def test_restart_incomplete_panel_infra_retry_and_cache_invalidation(self):
        bundle = load_panel()
        fixtures = bundle['fixtures']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with exclusive(root):
                ledger = Ledger(root)
                # Startup failure before v0 -> free repair does not spend 'changes'
                m_bad = ledger.submit(b'syntax_err', None, 'initial')
                ledger.finish(write_training_artifacts(root, m_bad, status='participant_error', outcome='loss', game_loop=None))
                self.assertIsNone(ledger.v0)
                self.assertEqual(ledger.left()['changes'], 10)

                m_rep = ledger.submit(b'class BotAI:\n def on_step(self, o): return [] # repaired_v0\n', None, 'repair')
                # Simulate crash while pending -> restart recovers arena_error and retries unchanged hash!
                self.assertIsNotNone(ledger.state['pending'])

            # Restart 1: recover interrupted reservation -> retry unchanged hash -> v0 established, still 10 changes left!
            with exclusive(root):
                restarted = Ledger(root)
                p = restarted.state['pending']
                restarted.finish(dict(match_id=p['match_id'], status='arena_error', outcome=None,
                                      game_loop=None, reason='interrupted', replay=None, samples=[]))
                self.assertIsNone(restarted.v0)
                retry_res = restarted.retry()
                self.assertEqual(retry_res['hash'], m_rep['hash'])
                restarted.finish(write_training_artifacts(root, retry_res, status='completed', outcome='loss'))
                sha_v0 = restarted.v0
                self.assertEqual(sha_v0, m_rep['hash'])
                self.assertEqual(restarted.left()['changes'], 10)

                # Evaluate v0 with 2 wins (2.0/8)
                evaluate_candidate(restarted, sha_v0, bundle, runner_fn=lambda d, c, o, s, meta: write_fake_panel_match(
                    d, digest(c), o, s, meta, outcome='win' if meta['fixture_id'] in (fixtures[0]['id'], fixtures[1]['id']) else 'loss'))
                self.assertEqual(restarted.champion, sha_v0)

                # Submit challenger X that wins every game, but interrupt panel after 5 of 8 fixtures!
                m_x = restarted.submit(b'class BotAI:\n def on_step(self, o): return [] # challenger_X\n', None, 'change')
                restarted.finish(write_training_artifacts(root, m_x, status='completed', outcome='win'))
                sha_x = restarted.working_candidate
                partial = evaluate_candidate(
                    restarted, sha_x, bundle, max_fixtures=5,
                    runner_fn=lambda d, c, o, s, meta: write_fake_panel_match(d, digest(c), o, s, meta, outcome='win'))
                # 5.0 partial points > 2.0 incumbent points, yet series is 5/8 incomplete -> champion MUST stay sha_v0!
                self.assertFalse(partial['promoted'])
                self.assertEqual(partial['reason'], 'incomplete_series')
                self.assertEqual(restarted.champion, sha_v0)
                self.assertEqual(restarted.working_candidate, sha_x)

            # Restart 2: verify persisted diverged pointers and remaining attempts, then resume panel using cache!
            with exclusive(root):
                resumed = Ledger(root)
                self.assertEqual((resumed.v0, resumed.working_candidate, resumed.champion, resumed.left()['changes']),
                                 (sha_v0, sha_x, sha_v0, 9))
                calls = []

                def counting_runner(d, c, o, s, meta):
                    calls.append((meta['fixture_id'], meta['attempt']))
                    # Inject one transient arena_error on fixture 6 attempt 1 -> must NOT count as result, auto-retries!
                    if meta['fixture_id'] == fixtures[5]['id'] and meta['attempt'] == 1:
                        return write_fake_panel_match(d, digest(c), o, s, meta, status='arena_error', outcome=None)
                    return write_fake_panel_match(d, digest(c), o, s, meta, outcome='win')

                completed = evaluate_candidate(resumed, sha_x, bundle, runner_fn=counting_runner)
                self.assertEqual(completed['cache_hits'], 5)
                self.assertEqual(completed['played_new'], 4)  # 3 missing fixtures + 1 retry after arena_error
                self.assertTrue(completed['promoted'])
                self.assertEqual(resumed.champion, sha_x)

                # Re-evaluating hits all 8 cached fixtures (0 new games)
                cached = evaluate_candidate(resumed, sha_x, bundle, runner_fn=counting_runner)
                self.assertEqual((cached['cache_hits'], cached['played_new']), (8, 0))

                # Changing seed in one cached manifest invalidates ONLY that cached fixture!
                slot_manifests = list((root / 'panel' / sha_x / fixtures[0]['id']).glob('*/manifest.json'))
                tampered = json.loads(slot_manifests[0].read_text(encoding='utf-8'))
                tampered['scenario']['seed'] = 999999
                save(slot_manifests[0], tampered)
                rechecked = evaluate_candidate(
                    resumed, sha_x, bundle,
                    runner_fn=lambda d, c, o, s, meta: write_fake_panel_match(d, digest(c), o, s, meta, outcome='win'))
                self.assertEqual((rechecked['cache_hits'], rechecked['played_new']), (7, 1))

    @unittest.skipUnless(
        (ROOT / 'runs/league-sol-low-01/entrant-gpt-6-2-sol-low/developer-state.json').exists(),
        'requires local historical run archive',
    )
    def test_metrics_independent_of_rejected_version_and_historical_runs_untouched(self):
        sol_dir = ROOT / 'runs/league-sol-low-01/entrant-gpt-6-2-sol-low'
        state_file = sol_dir / 'developer-state.json'
        before_bytes = state_file.read_bytes()
        before_mtime = state_file.stat().st_mtime_ns

        # Historical v1 run reads cleanly with champion == None and rejects v2 mutations
        hist = Ledger(sol_dir)
        self.assertEqual(hist.protocol_version, 1)
        self.assertIsNone(hist.champion)
        self.assertIsNotNone(hist.state['frozen'])
        st = status_payload(sol_dir)
        self.assertEqual((st['protocol_version'], st['champion']), (1, None))
        with self.assertRaisesRegex(ValueError, 'protocol v1|retroactively'):
            hist.submit(b'class BotAI:\n def on_step(self, o): return []\n', hist.v0, 'change')

        sha_v0 = '8a4cf3b8e49629ba5c3cc3af47c08fdd7b4dc2c447e366f81d23f2c6e7a74b13'
        sha_07 = 'e0f9f0c534c93c13c184a6da28f7746f16e6027f9cd41367c038414aa936ef41'
        sha_10 = 'b6ac055ae6b48ff0a37afc5972e02fc3a52983f2f58e8b4de308e3686f2cf151'
        bundle = load_panel()

        with tempfile.TemporaryDirectory() as tmp:
            without_10 = Path(tmp) / 'audit-without-10'
            with_10 = Path(tmp) / 'audit-with-10'
            s_a = audit_snapshots(without_10, sol_dir, snapshot_hashes=[sha_v0, sha_07], panel_bundle=bundle, run_panel=False)
            s_b = audit_snapshots(with_10, sol_dir, snapshot_hashes=[sha_v0, sha_07, sha_10], panel_bundle=bundle, run_panel=False)
            # Neither audit assigns champion before panel series runs ("Не присваивать №7 этот статус заранее")
            self.assertIsNone(s_a['champion'])
            self.assertIsNone(s_b['champion'])

            # Intrinsic diagnostics and parent-child comparison for v0 and #7 are identical with or without #10!
            for target_sha in (sha_v0, sha_07):
                ma = next(m for m in s_a['matches'] if m['hash'] == target_sha)
                mb = next(m for m in s_b['matches'] if m['hash'] == target_sha)
                self.assertEqual(ma['diagnostics'], mb['diagnostics'])
                self.assertEqual(ma['patch_effect'], mb['patch_effect'])

            # Compare v0 vs champion when #7 wins panel and #10 loses panel -> identical comparison metrics!
            for root_dir in (without_10, with_10):
                with exclusive(root_dir):
                    l = Ledger(root_dir)
                    for sha in ([sha_v0, sha_07] if root_dir == without_10 else [sha_v0, sha_07, sha_10]):
                        evaluate_candidate(
                            l, sha, bundle,
                            runner_fn=lambda d, c, o, s, meta: write_fake_panel_match(
                                d, digest(c), o, s, meta, outcome='win' if digest(c) == sha_07 else 'loss'))
                    cmp_out = compare(l, panel_bundle=bundle)
                    self.assertEqual(l.champion, sha_07)
                    save(root_dir / 'cmp-check.json', cmp_out['rows'])

            def strip_uuids(rows):
                cleaned = []
                for r in rows:
                    r_copy = dict(r)
                    r_copy['pairs'] = [
                        dict(p, games=[{k: v for k, v in g.items() if k != 'artifact'} for g in p['games']])
                        for p in r['pairs']
                    ]
                    r_copy['fixtures'] = {
                        fid: {k: v for k, v in frec.items() if k not in ('match_id', 'artifact', 'replay_sha256')}
                        for fid, frec in r['fixtures'].items()
                    }
                    cleaned.append(r_copy)
                return cleaned

            self.assertEqual(
                strip_uuids(json.loads((without_10 / 'cmp-check.json').read_text(encoding='utf-8'))),
                strip_uuids(json.loads((with_10 / 'cmp-check.json').read_text(encoding='utf-8'))),
            )

        # Verify zero bytes or timestamps changed on historical runs/!
        self.assertEqual(state_file.read_bytes(), before_bytes)
        self.assertEqual(state_file.stat().st_mtime_ns, before_mtime)


if __name__ == '__main__':
    unittest.main()
