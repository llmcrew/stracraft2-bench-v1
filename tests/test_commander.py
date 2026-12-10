import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from s2clientprotocol import raw_pb2 as raw, sc2api_pb2 as sc

from arena.gateway import ParticipantError, actions, view
from tracks.commander import (
    CommanderController,
    OpenAICompatibleCommander,
    ScriptedBaselineCommander,
    parse_decision_payload,
    validate_dataset_row,
)


def _make_shown(
    game_loop=0,
    *,
    minerals=200,
    vespene=100,
    food_used=12,
    food_cap=15,
    food_workers=12,
    food_army=0,
    units=(),
    start=(20.5, 20.5),
    starts=((20.5, 20.5), (120.5, 120.5)),
    bounds=(0.0, 0.0, 144.0, 144.0),
):
    return {
        'game_loop': game_loop,
        'start': list(start),
        'starts': [list(s) for s in starts],
        'bounds': list(bounds),
        'minerals': minerals,
        'vespene': vespene,
        'food_used': food_used,
        'food_cap': food_cap,
        'food_workers': food_workers,
        'food_army': food_army,
        'units': list(units),
    }


def _own(tag, utype, x=20.5, y=20.5, *, health=45.0, build=1.0, orders=(), energy=0.0, addon=0, assigned=0, ideal=0):
    return {
        'tag': tag, 'type': utype, 'alliance': 'Self', 'x': x, 'y': y,
        'health': health, 'build': build, 'orders': list(orders),
        'energy': energy, 'addon': addon, 'assigned': assigned, 'ideal': ideal,
    }


def _enemy(tag, utype, x=80.0, y=80.0, *, health=45.0, build=1.0):
    return {'tag': tag, 'type': utype, 'alliance': 'Enemy', 'x': x, 'y': y, 'health': health, 'build': build}


def _patch(tag, x=14.0, y=20.5, contents=1500):
    return {
        'tag': tag, 'type': 341, 'alliance': 'Neutral', 'x': x, 'y': y,
        'health': 10000.0, 'build': 1.0, 'mineral_contents': contents, 'vespene_contents': 0,
    }


class StubPolicy:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def manifest_info(self):
        return {'kind': 'scripted_baseline', 'model': 'stub_policy', 'prompt_sha256': None}

    async def decide(self, request):
        self.calls.append(request)
        if not self.responses:
            return {'orders': []}
        nxt = self.responses.pop(0)
        if callable(nxt):
            res = nxt(request)
            return (await res) if asyncio.iscoroutine(res) else res
        return nxt


class CommanderStabilizationTest(unittest.IsolatedAsyncioTestCase):
    async def test_fog_isolation_and_contact_memory_without_live_health(self):
        policy = StubPolicy([{'orders': []}, {'orders': []}])
        ctrl = CommanderController(policy)
        ctrl.bind(
            match_id='m-fog', directory=None, side='a', player_id=1,
            start=[20.5, 20.5], starts=[[20.5, 20.5], [120.5, 120.5]], bounds=[0, 0, 144, 144],
        )

        # Hidden enemy movement in raw SC2 observation must not alter Commander observation.
        obs1 = sc.Observation(game_loop=0)
        obs1.raw_data.units.add(alliance=raw.Self, tag=1, unit_type=18, display_type=raw.Visible, build_progress=1.0, health=1500)
        hidden = obs1.raw_data.units.add(alliance=raw.Enemy, tag=99, unit_type=27, display_type=raw.Hidden, build_progress=1.0, health=1250)
        hidden.pos.x, hidden.pos.y = 90.0, 90.0
        s1 = view(obs1, [20.5, 20.5], [[20.5, 20.5], [120.5, 120.5]], [0, 0, 144, 144])

        hidden.pos.x, hidden.pos.y = 110.0, 115.0
        s2 = view(obs1, [20.5, 20.5], [[20.5, 20.5], [120.5, 120.5]], [0, 0, 144, 144])

        c1 = ctrl.build_observation(s1, *_unpack_sync(ctrl, s1))
        c2 = ctrl.build_observation(s2, *_unpack_sync(ctrl, s2))
        self.assertEqual(c1, c2)
        self.assertEqual(c1['visible_enemies'], [])
        self.assertEqual(c1['remembered_contacts'], [])

        # Enemy Factory spotted at loop 16, then lost in fog at loop 336: remembered without live health.
        seen_step = _make_shown(16, units=[_own(1, 18), _own(2, 45, 75.0, 75.0), _enemy(99, 27, 80.0, 80.0, health=1250.0)])
        await ctrl.step(seen_step)

        fog_step = _make_shown(336, units=[_own(1, 18)])  # Scout left / died; Factory no longer visible.
        await ctrl.step(fog_step)
        round1_obs = policy.calls[-1]['observation']
        self.assertEqual(round1_obs['visible_enemies'], [])
        self.assertEqual(len(round1_obs['remembered_contacts']), 1)
        mem = round1_obs['remembered_contacts'][0]
        self.assertEqual(mem['tag'], 99)
        self.assertEqual(mem['unit_type'], 'factory')
        self.assertEqual(mem['last_seen_pos'], [80.0, 80.0])
        self.assertEqual(mem['last_seen_loop'], 16)
        self.assertEqual(mem['age_loops'], 320)
        self.assertNotIn('health', mem)

        # Re-scouting [80, 80] when Factory lifted away clears stale contact memory.
        clear_step = _make_shown(672, units=[_own(1, 18), _own(3, 48, 80.0, 80.0)])
        await ctrl.step(clear_step)
        round2_obs = policy.calls[-1]['observation']
        self.assertEqual(round2_obs['remembered_contacts'], [])

    async def test_deduplication_shared_budget_and_priority_reservation(self):
        policy = StubPolicy([
            {
                'orders': [
                    {'order_id': 'rax-1', 'type': 'build', 'item': 'barracks', 'count': 1, 'priority': 80},
                    {'order_id': 'mar-1', 'type': 'train', 'item': 'marine', 'count': 2, 'priority': 50},
                ]
            },
            {
                'orders': [
                    # Exact repeat of rax-1 -> deduplicated
                    {'order_id': 'rax-1', 'type': 'build', 'item': 'barracks', 'count': 1, 'priority': 80},
                    # Conflicting reuse of mar-1 with different count -> rejected
                    {'order_id': 'mar-1', 'type': 'train', 'item': 'marine', 'count': 5, 'priority': 50},
                    # High-priority expansion reserves minerals from lower-priority marine production
                    {'order_id': 'cc-nat', 'type': 'build', 'item': 'command_center', 'target': [60.5, 60.5], 'priority': 90},
                ]
            },
        ])
        ctrl = CommanderController(policy)
        ctrl.bind(
            match_id='m-budget', directory=None, side='a', player_id=1,
            start=[20.5, 20.5], starts=[[20.5, 20.5], [120.5, 120.5]], bounds=[0, 0, 144, 144],
        )

        # Only 150 minerals available: Barracks (150m) + Marine (50m) cannot spend the same 150m twice!
        units0 = [_own(1, 18), _own(2, 19, 25.0, 20.0), _own(3, 21, 26.5, 24.5), _own(4, 45, 21.0, 21.0)]
        cmds = await ctrl.step(_make_shown(0, minerals=150, vespene=0, food_used=12, food_cap=23, units=units0))
        abilities = [c['ability'] for c in cmds]
        self.assertIn(321, abilities)      # Barracks build issued
        self.assertNotIn(560, abilities)   # Marine NOT issued from already-spent 150m
        ctrl.on_action_results(0, [1 for _ in cmds])
        self.assertEqual(ctrl.orders_by_id['rax-1']['status'], 'dispatched')
        self.assertEqual(ctrl.orders_by_id['mar-1']['status'], 'waiting')

        # Round 1 at loop 336 with 250 minerals (and rax-1 foundation placed at tag 50):
        # rax-1 repeat is deduplicated, mar-1 conflict is rejected, cc-nat (400m, priority 90) reserves 250m so mar-1 waits!
        units336 = units0 + [_own(50, 21, 28.5, 24.5, build=0.5)]
        cmds2 = await ctrl.step(_make_shown(336, minerals=250, vespene=0, food_used=12, food_cap=23, units=units336))
        self.assertNotIn(560, [c['ability'] for c in cmds2])
        entries = {e['order_id']: e for e in ctrl.round_records[-1]['order_entries']}
        self.assertEqual(entries['rax-1']['initial_status'], 'deduplicated')
        self.assertEqual(entries['mar-1']['initial_status'], 'rejected')
        self.assertEqual(entries['mar-1']['reason'], 'order_id_conflict')
        self.assertEqual(entries['cc-nat']['initial_status'], 'accepted')
        self.assertEqual(ctrl.orders_by_id['cc-nat']['status'], 'waiting')

    async def test_dispatched_not_completed_builder_death_and_orphan_resume(self):
        policy = StubPolicy([
            {'orders': [{'order_id': 'sd-1', 'type': 'build', 'item': 'supply_depot', 'priority': 80}]},
            {'orders': [{'order_id': 'sd-2', 'type': 'build', 'item': 'supply_depot', 'priority': 80}]},
        ])
        ctrl = CommanderController(policy)
        ctrl.bind(
            match_id='m-builder', directory=None, side='a', player_id=1,
            start=[20.5, 20.5], starts=[[20.5, 20.5], [120.5, 120.5]], bounds=[0, 0, 144, 144],
        )

        s0 = _make_shown(0, minerals=150, units=[_own(1, 18), _own(10, 45, 22.0, 22.0), _own(11, 45, 22.0, 23.0)])
        cmds = await ctrl.step(s0)
        build_cmd = next(c for c in cmds if c['ability'] == 319)
        target_pt = build_cmd['point']
        builder_tag = build_cmd['units'][0]
        ctrl.on_action_results(0, [1 for _ in cmds])

        # Dispatched != completed
        self.assertEqual(ctrl.orders_by_id['sd-1']['status'], 'dispatched')

        # Foundation appears at build=0.4
        s8 = _make_shown(8, minerals=50, units=[
            _own(1, 18),
            _own(10, 45, target_pt[0], target_pt[1], orders=[319]),
            _own(11, 45, 22.0, 23.0),
            _own(77, 19, target_pt[0], target_pt[1], build=0.4),
        ])
        await ctrl.step(s8)
        self.assertEqual(ctrl.orders_by_id['sd-1']['status'], 'dispatched')

        # Builder killed mid-construction -> explicit failure with reason 'builder_killed'
        survivors = [u for u in s8['units'] if u['tag'] != builder_tag]
        await ctrl.step(_make_shown(16, minerals=50, units=survivors))
        self.assertEqual(ctrl.orders_by_id['sd-1']['status'], 'failed')
        self.assertEqual(ctrl.orders_by_id['sd-1']['reason'], 'builder_killed')

        # Next round: sd-2 resumes the orphaned unfinished depot (SMART=1 on tag 77) and completes at build=1.0
        cmds_r1 = await ctrl.step(_make_shown(336, minerals=0, units=survivors))
        resume_cmd = next(c for c in cmds_r1 if c['ability'] == 1 and c.get('target') == 77)
        self.assertIsNotNone(resume_cmd)
        ctrl.on_action_results(336, [1 for _ in cmds_r1])
        self.assertEqual(ctrl.orders_by_id['sd-2']['status'], 'dispatched')

        done_units = [_own(1, 18), _own(11, 45, target_pt[0], target_pt[1]), _own(77, 19, target_pt[0], target_pt[1], build=1.0)]
        await ctrl.step(_make_shown(344, minerals=0, units=done_units))
        self.assertEqual(ctrl.orders_by_id['sd-2']['status'], 'completed')

    async def test_supply_block_missing_dependency_and_target_in_fog(self):
        policy = StubPolicy([
            {
                'orders': [
                    # Starport without Factory -> rejected immediately, never auto-builds Factory
                    {'order_id': 'sp-bad', 'type': 'build', 'item': 'starport'},
                    # Valid Marine train while supply blocked (15/15) -> waits without auto-building depot
                    {'order_id': 'mar-blk', 'type': 'train', 'item': 'marine', 'count': 1},
                    # Attack visible enemy tag 500
                    {'order_id': 'atk-vis', 'type': 'attack', 'group': 'main_army', 'target_tag': 500},
                ]
            },
        ])
        ctrl = CommanderController(policy)
        ctrl.bind(
            match_id='m-rules', directory=None, side='a', player_id=1,
            start=[20.5, 20.5], starts=[[20.5, 20.5], [120.5, 120.5]], bounds=[0, 0, 144, 144],
        )

        units0 = [
            _own(1, 18), _own(2, 19, 24.0, 20.0), _own(3, 21, 26.5, 24.5),
            _own(4, 45, 21.0, 21.0), _own(5, 48, 50.0, 50.0),
            _enemy(500, 48, 58.0, 50.0), _enemy(501, 48, 57.0, 52.0),
        ]
        cmds = await ctrl.step(_make_shown(0, minerals=500, vespene=300, food_used=15, food_cap=15, units=units0))
        abilities = [c['ability'] for c in cmds]
        self.assertNotIn(328, abilities)  # No autonomous Factory
        self.assertNotIn(319, abilities)  # No autonomous Supply Depot
        self.assertNotIn(560, abilities)  # Marine supply-blocked
        self.assertIn(3674, abilities)    # Attack on tag 500 issued
        ctrl.on_action_results(0, [1 for _ in cmds])

        entries = {e['order_id']: e for e in ctrl.round_records[0]['order_entries']}
        self.assertEqual(entries['sp-bad']['initial_status'], 'rejected')
        self.assertEqual(entries['sp-bad']['reason'], 'missing_dependency:factory')
        self.assertEqual(ctrl.orders_by_id['mar-blk']['status'], 'waiting')
        self.assertEqual(ctrl.orders_by_id['mar-blk']['reason'], 'supply_blocked')
        self.assertEqual(ctrl.orders_by_id['atk-vis']['status'], 'dispatched')

        # Target 500 retreats into fog (> 7 tiles away from friendly Marine at [50, 50]); enemy 501 still visible!
        # Executor must fail atk-vis with 'target_in_fog' and MUST NOT retarget onto 501!
        units8 = [
            _own(1, 18), _own(2, 19, 24.0, 20.0), _own(3, 21, 26.5, 24.5),
            _own(4, 45, 21.0, 21.0), _own(5, 48, 50.0, 50.0),
            _enemy(501, 48, 57.0, 52.0),
        ]
        cmds8 = await ctrl.step(_make_shown(8, minerals=500, vespene=300, food_used=15, food_cap=15, units=units8))
        self.assertEqual(ctrl.orders_by_id['atk-vis']['status'], 'failed')
        self.assertEqual(ctrl.orders_by_id['atk-vis']['reason'], 'target_in_fog')
        self.assertFalse(any(c['ability'] == 3674 for c in cmds8))

    async def test_pause_timeout_stale_rejection_and_three_consecutive_failures(self):
        sim_clock = {'loop': 0}

        async def slow_then_timeout(_req):
            # Simulation clock stays frozen while policy is awaited
            self.assertEqual(sim_clock['loop'], 336)
            await asyncio.sleep(0.08)
            return {'orders': [{'order_id': 'late-order', 'type': 'build', 'item': 'supply_depot'}]}

        policy = StubPolicy([
            {'orders': [{'order_id': 'econ-0', 'type': 'set_economy', 'target_scvs': 15, 'gas_workers': 0}]},
            slow_then_timeout,   # Round 1 @ 336 -> timeout #1
            'not-json{{{',       # Round 2 @ 672 -> invalid_response #2
            slow_then_timeout,   # Round 3 @ 1008 -> timeout #3 -> ParticipantError!
        ])
        ctrl = CommanderController(policy, decision_deadline_seconds=0.02)
        ctrl.bind(
            match_id='m-timeout', directory=None, side='a', player_id=1,
            start=[20.5, 20.5], starts=[[20.5, 20.5], [120.5, 120.5]], bounds=[0, 0, 144, 144],
        )

        # Round 0 succeeds and activates econ-0
        cmds0 = await ctrl.step(_make_shown(0, minerals=100, units=[_own(1, 18)]))
        ctrl.on_action_results(0, [1 for _ in cmds0])
        self.assertEqual(ctrl.orders_by_id['econ-0']['status'], 'dispatched')

        # Round 1 times out, keeps econ-0 active (trains SCV!), and rejects stale late delivery
        sim_clock['loop'] = 336
        cmds1 = await ctrl.step(_make_shown(336, minerals=100, units=[_own(1, 18)]))
        self.assertEqual(ctrl.consecutive_failures, 1)
        self.assertNotIn('late-order', ctrl.orders_by_id)
        self.assertIn(524, [c['ability'] for c in cmds1])  # Prior economy task stayed in force!
        accepted_late = ctrl.receive_external_decision('m-timeout:p1:r1:l336', 336, {'orders': []})
        self.assertFalse(accepted_late)

        # Round 2 invalid JSON (#2 failure)
        await ctrl.step(_make_shown(672, minerals=100, units=[_own(1, 18)]))
        self.assertEqual(ctrl.consecutive_failures, 2)

        # Round 3 (#3 consecutive failure) -> technical loss via ParticipantError
        sim_clock['loop'] = 336
        with self.assertRaises(ParticipantError):
            await ctrl.step(_make_shown(1008, minerals=100, units=[_own(1, 18)]))

    def test_rationale_is_bounded_and_comment_is_no_longer_accepted(self):
        parsed, error = parse_decision_payload({'orders': [], 'rationale': '  ' + 'x' * 1201})
        self.assertIsNone(error)
        self.assertEqual(parsed['rationale'], 'x' * 1200)
        for invalid in ({'comment': 'legacy'}, {'rationale': 123}):
            with self.subTest(invalid=invalid):
                self.assertIsNotNone(parse_decision_payload({'orders': [], **invalid})[1])

    async def test_openai_compatible_http_journals_reasoning_without_reusing_it(self):
        received_requests = []
        secret = 'super-secret-token-999'
        rationale = 'Opening depot and SCVs.'
        provider_text = 'PROVIDER_ONLY: scale production'
        content = json.dumps({
            'reasoning': 'ALSO_STRIP_ME ' + secret + ' ' * 8000,
            'rationale': rationale,
            'orders': [
                {'order_id': 'llm-econ', 'type': 'set_economy', 'target_scvs': 16, 'gas_workers': 0},
                {'order_id': 'llm-sd', 'type': 'build', 'item': 'supply_depot', 'thinking': 'ORDER_REASONING'},
                {'order_id': 'llm-bad', 'type': 'build', 'item': 'battlecruiser'},
            ],
        })
        reasoning_parts = 'PART_REASONING\n' + 'x' * 20000
        messages = [
            {'content': content, 'reasoning_content': f'{provider_text} {secret}'},
            {'content': [
                {'type': 'reasoning', 'text': 'PART_REASONING'},
                {'type': 'thinking', 'thinking': 'x' * 20000},
                {'type': 'text', 'text': 'not-json{{{'},
            ]},
        ]

        async def handle_completions(request):
            auth = request.headers.get('Authorization', '')
            body = await request.json()
            message = messages[len(received_requests)]
            received_requests.append((auth, body))
            return web.json_response({
                'id': 'chatcmpl-test',
                'choices': [{
                    'index': 0,
                    'message': {'role': 'assistant', **message},
                }],
                'usage': {'prompt_tokens': 400, 'completion_tokens': 60, 'total_tokens': 460},
            })

        app = web.Application()
        app.router.add_post('/v1/chat/completions', handle_completions)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]

        try:
            # Raw secret string in api_key_env must be rejected
            with self.assertRaises(ValueError):
                OpenAICompatibleCommander(
                    model='test-terran-llm',
                    base_url=f'http://127.0.0.1:{port}/v1',
                    api_key_env='sk-raw-secret-not-allowed',
                )

            with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(os.environ, {'TEST_SC2_LLM_KEY': secret}):
                root = Path(tmpdir)
                llm = OpenAICompatibleCommander(
                    model='test-terran-llm',
                    base_url=f'http://127.0.0.1:{port}/v1',
                    api_key_env='TEST_SC2_LLM_KEY',
                    input_cost_per_million=1.0,
                    output_cost_per_million=2.0,
                )
                ctrl = CommanderController(llm)
                ctrl.bind(
                    match_id='m-llm-01', directory=root, side='a', player_id=1,
                    start=[20.5, 20.5], starts=[[20.5, 20.5], [120.5, 120.5]], bounds=[0, 0, 144, 144],
                )
                shown0 = _make_shown(0, minerals=150, units=[_own(1, 18), _own(10, 45, 22.0, 22.0), _patch(900)])
                cmds = await ctrl.step(shown0)
                for c in cmds:
                    actions([c], shown0)  # Every emitted command satisfies arena.gateway!
                ctrl.on_action_results(0, [1 for _ in cmds])
                await ctrl.step({**shown0, 'game_loop': 336})
                ctrl.finalize(game_loop=336, status='completed', outcome='win', reason='game_result', shown=shown0, upgrades=[])

                self.assertEqual(len(received_requests), 2)
                self.assertEqual(received_requests[0][0], f'Bearer {secret}')
                next_history = json.loads(received_requests[1][1]['messages'][1]['content'])['history']
                self.assertEqual(next_history[0]['round_index'], 0)

                journal_text = (root / 'commander-player-1.jsonl').read_text(encoding='utf-8')
                dataset_text = (root / 'commander-dataset-player-1.jsonl').read_text(encoding='utf-8')

                self.assertNotIn(secret, journal_text)
                for forbidden in ('provider_reasoning', 'raw_payload', provider_text, 'ALSO_STRIP_ME', 'ORDER_REASONING', secret):
                    self.assertNotIn(forbidden, json.dumps(next_history))
                    self.assertNotIn(forbidden, dataset_text)

                events = [json.loads(line) for line in journal_text.splitlines()]
                event_names = [e['event'] for e in events]
                # Decision recorded strictly BEFORE action_dispatched!
                self.assertLess(event_names.index('decision_recorded'), event_names.index('action_dispatched'))
                for ev in events:
                    self.assertEqual(ev['match_id'], 'm-llm-01')
                    self.assertIsInstance(ev['game_loop'], int)

                decision, invalid_decision = [e for e in events if e['event'] == 'decision_recorded']
                self.assertEqual(decision['rationale'], rationale)
                self.assertEqual(decision['provider_reasoning'], {
                    'source': 'reasoning_content', 'text': f'{provider_text} <REDACTED>', 'truncated': False,
                })
                self.assertEqual(decision['raw_payload'], content.replace(secret, '<REDACTED>')[:8000])
                self.assertNotIn('ORDER_REASONING', json.dumps(decision['orders']))
                self.assertNotIn('comment', decision)
                self.assertEqual(invalid_decision['round_status'], 'invalid_response')
                self.assertIsNone(invalid_decision['rationale'])
                self.assertEqual(invalid_decision['raw_payload'], 'not-json{{{')
                self.assertEqual(invalid_decision['provider_reasoning'], {
                    'source': 'content', 'text': reasoning_parts[:20000], 'truncated': True,
                })

                rows = [json.loads(line) for line in dataset_text.splitlines()]
                self.assertEqual(len(rows), 2)
                self.assertTrue(validate_dataset_row(rows[0]))
                self.assertEqual(rows[0]['schema_version'], 'commander_decision_row.v2')
                self.assertEqual(rows[0]['commander_decision']['rationale'], rationale)
                self.assertNotIn('comment', rows[0]['commander_decision'])
                self.assertFalse(rows[1]['match_outcome']['dataset_eligible'])
                self.assertTrue(rows[0]['match_outcome']['dataset_eligible'])
                # Invalid individual order 'battlecruiser' was rejected while valid orders executed!
                statuses = {o['order_id']: o['final_status'] for o in rows[0]['execution']['orders']}
                self.assertEqual(statuses['llm-bad'], 'rejected')
                self.assertEqual(statuses['llm-econ'], 'dispatched')
                self.assertEqual(statuses['llm-sd'], 'dispatched')
        finally:
            await runner.cleanup()

    async def test_scripted_baseline_obeys_schema_and_order_cap(self):
        baseline = ScriptedBaselineCommander()
        ctrl = CommanderController(baseline)
        ctrl.bind(
            match_id='m-base', directory=None, side='a', player_id=1,
            start=[114.5, 25.5], starts=[[114.5, 25.5], [29.5, 134.5]], bounds=[8, 8, 136, 152],
        )
        shown0 = _make_shown(
            0, minerals=50, vespene=0, food_used=12, food_cap=15,
            start=(114.5, 25.5), starts=((114.5, 25.5), (29.5, 134.5)), bounds=(8, 8, 136, 152),
            units=[_own(1, 18, 114.5, 25.5)] + [_own(10 + i, 45, 112.0, 24.0 + i * 0.3) for i in range(12)] + [_patch(900, 120.0, 25.5)],
        )
        cmds = await ctrl.step(shown0)
        for c in cmds:
            actions([c], shown0)
        self.assertEqual(ctrl.round_records[0]['round_status'], 'ok')
        self.assertLessEqual(len(ctrl.round_records[0]['orders']), 8)
        self.assertEqual([e for e in ctrl.round_records[0]['order_entries'] if e['initial_status'] == 'rejected'], [])
        self.assertIn('Supply Depot', ctrl.round_records[0]['rationale'])


def _unpack_sync(ctrl, shown):
    own_units, own_by_tag, own_by_type, enemy_units, _ = ctrl._sync_world(shown, upgrades=[])
    return own_units, own_by_tag, own_by_type, enemy_units


if __name__ == '__main__':
    unittest.main()
