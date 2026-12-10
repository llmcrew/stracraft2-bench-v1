"""Non-blocking realtime CommanderController wrapper with strict stale-response cutoff."""
import asyncio
from contextlib import suppress
import math
from time import monotonic

from arena.gateway import ParticipantError
from tracks.commander.controller import CommanderController
from tracks.commander.schema import (
    DECISION_INTERVAL_LOOPS,
    HISTORY_LIMIT,
    MAX_CONSECUTIVE_FAILURES,
    MAX_ORDERS_PER_ROUND,
    QUEUE_LIMIT,
    canonical_order_payload,
    order_summary,
    parse_decision_payload,
    validate_order,
)

DEFAULT_REALTIME_DECISION_DEADLINE_SECONDS = 10.0


def _consume_task_exception(task):
    if not task.cancelled():
        task.exception()


class RealtimeCommanderController(CommanderController):
    """CommanderController adapted for realtime=True human matches without touching tracks/commander/*.

    Key guarantees:
    - Never blocks the 8-loop deterministic SC2 executor waiting for slow LLM HTTP responses.
    - Enforces both a wall-clock deadline (`decision_deadline_seconds`) and a game-loop staleness
      ceiling (`max_stale_loops`) plus round_id/game_loop identity checks.
    - Any expired, stale, or superseded LLM response is cancelled/discarded and logged as
      `stale_decision_ignored`; previously active orders continue executing unchanged.
    - Explicitly marks manifest metadata as `realtime=True`, `league_eligible=False`, `ranked=False`.
    """

    def __init__(
        self,
        policy,
        *,
        decision_interval_loops=DECISION_INTERVAL_LOOPS,
        decision_deadline_seconds=DEFAULT_REALTIME_DECISION_DEADLINE_SECONDS,
        max_stale_loops=None,
        max_consecutive_failures=MAX_CONSECUTIVE_FAILURES,
    ):
        if decision_deadline_seconds is None or not 0 < float(decision_deadline_seconds) < math.inf:
            raise ValueError('decision_deadline_seconds must be a positive number')
        interval = int(decision_interval_loops)
        if interval <= 0:
            raise ValueError('decision_interval_loops must be positive')
        stale_limit = interval if max_stale_loops is None else int(max_stale_loops)
        if stale_limit <= 0:
            raise ValueError('max_stale_loops must be positive')

        super().__init__(
            policy,
            decision_interval_loops=interval,
            decision_deadline_seconds=float(decision_deadline_seconds),
        )
        self.max_stale_loops = stale_limit
        self.max_consecutive_failures = max_consecutive_failures
        self._inflight = None

        self._stats = {
            'rounds_started': 0,
            'rounds_completed': 0,
            'rounds_expired_wall_timeout': 0,
            'rounds_rejected_stale': 0,
            'rounds_superseded': 0,
            'rounds_failed': 0,
            'last_decision_loop': None,
            'last_round_status': None,
        }

    def manifest_info(self):
        info = super().manifest_info()
        info.update({
            'timing_mode': 'realtime',
            'realtime': True,
            'max_stale_loops': self.max_stale_loops,
            'max_consecutive_failures': self.max_consecutive_failures,
            'league_eligible': False,
            'ranked': False,
        })
        return info

    def realtime_stats(self):
        return {
            **self._stats,
            'inflight': self._inflight is not None,
            'decision_interval_loops': self.decision_interval_loops,
            'decision_deadline_seconds': self.decision_deadline_seconds,
            'max_stale_loops': self.max_stale_loops,
            'consecutive_failures': self.consecutive_failures,
        }

    def _start_round(self, state_before):
        game_loop = int(state_before['game_loop'])
        self._settle_previous_round_boundary(game_loop)

        round_index = self.round_index
        self.round_index += 1
        next_loop = ((game_loop // self.decision_interval_loops) + 1) * self.decision_interval_loops
        self.next_decision_loop = next_loop
        round_id = f'{self.match_id}:p{self.player_id}:r{round_index}:l{game_loop}'
        self.active_round_id = round_id
        history_before = [dict(h) for h in self.history[-HISTORY_LIMIT:]]

        request = {
            'match_id': self.match_id,
            'player_id': self.player_id,
            'side': self.side,
            'round_index': round_index,
            'round_id': round_id,
            'game_loop': game_loop,
            'max_orders': MAX_ORDERS_PER_ROUND,
            'observation': state_before,
            'history': history_before,
        }

        started = monotonic()
        task = asyncio.create_task(self.policy.decide(request))
        self._inflight = {
            'round_index': round_index,
            'round_id': round_id,
            'issued_game_loop': game_loop,
            'next_decision_loop': next_loop,
            'state_before': state_before,
            'history_before': history_before,
            'started_monotonic': started,
            'task': task,
        }
        self._stats['rounds_started'] += 1

    def _record_round_outcome(
        self,
        inflight,
        *,
        current_game_loop,
        round_status,
        round_error,
        parsed,
        metrics,
        own_units,
        enemy_units,
        raw_payload=None,
        provider_reasoning=None,
    ):
        round_index = inflight['round_index']
        round_id = inflight['round_id']
        issued_loop = inflight['issued_game_loop']
        state_before = inflight['state_before']
        history_before = inflight['history_before']

        admitted_entries = []
        canonical_orders = []
        rationale = None

        if round_status != 'ok':
            self.consecutive_failures += 1
            self._stats['rounds_failed'] += 1
        else:
            self.consecutive_failures = 0
            self._stats['rounds_completed'] += 1
            rationale = parsed['rationale']
            raw_orders = parsed['orders']
            batch_building_items = set()
            for idx, raw_order in enumerate(raw_orders):
                if idx >= MAX_ORDERS_PER_ROUND:
                    oid = raw_order.get('order_id', f'extra-{round_index}-{idx}') if isinstance(raw_order, dict) else f'extra-{round_index}-{idx}'
                    admitted_entries.append({
                        'order_id': str(oid)[:64],
                        'type': raw_order.get('type', 'unknown') if isinstance(raw_order, dict) else 'unknown',
                        'initial_status': 'rejected',
                        'reason': 'order_limit_exceeded',
                        'order': None,
                    })
                    continue
                norm_order, err = validate_order(raw_order)
                if err is not None:
                    oid = raw_order.get('order_id', f'invalid-{round_index}-{idx}') if isinstance(raw_order, dict) else f'invalid-{round_index}-{idx}'
                    admitted_entries.append({
                        'order_id': str(oid)[:64],
                        'type': raw_order.get('type', 'unknown') if isinstance(raw_order, dict) else 'unknown',
                        'initial_status': 'rejected',
                        'reason': err,
                        'order': None,
                    })
                    continue

                oid = norm_order['order_id']
                canon = canonical_order_payload(norm_order)
                if oid in self.orders_by_id:
                    existing = self.orders_by_id[oid]
                    if existing['canonical'] == canon:
                        admitted_entries.append({
                            'order_id': oid,
                            'type': norm_order['type'],
                            'initial_status': 'deduplicated',
                            'reason': f"existing_status:{existing['status']}",
                            'order': norm_order,
                        })
                        canonical_orders.append(norm_order)
                    else:
                        admitted_entries.append({
                            'order_id': oid,
                            'type': norm_order['type'],
                            'initial_status': 'rejected',
                            'reason': 'order_id_conflict',
                            'order': norm_order,
                        })
                    continue

                active_count = len(self._sorted_active_tasks())
                if active_count >= QUEUE_LIMIT and norm_order['type'] in ('build', 'train', 'research'):
                    admitted_entries.append({
                        'order_id': oid,
                        'type': norm_order['type'],
                        'initial_status': 'rejected',
                        'reason': 'queue_full',
                        'order': norm_order,
                    })
                    continue

                reject_reason = self._check_immediate_rejection(norm_order, own_units, enemy_units, batch_building_items)
                if reject_reason is not None:
                    admitted_entries.append({
                        'order_id': oid,
                        'type': norm_order['type'],
                        'initial_status': 'rejected',
                        'reason': reject_reason,
                        'order': norm_order,
                    })
                    continue

                if norm_order['type'] == 'build':
                    batch_building_items.add(norm_order['item'])
                canonical_orders.append(norm_order)
                admitted_entries.append({
                    'order_id': oid,
                    'type': norm_order['type'],
                    'initial_status': 'accepted',
                    'reason': None,
                    'order': norm_order,
                })

        self._stats['last_decision_loop'] = int(current_game_loop)
        self._stats['last_round_status'] = round_status

        # Record decision BEFORE mutating execution queue!
        self._log(
            'decision_recorded',
            current_game_loop,
            round_index=round_index,
            round_id=round_id,
            issued_game_loop=issued_loop,
            applied_game_loop=int(current_game_loop),
            policy=self.policy.manifest_info(),
            state_before=state_before,
            history_before=history_before,
            round_status=round_status,
            round_error=round_error,
            orders=canonical_orders,
            rationale=rationale,
            provider_reasoning=provider_reasoning,
            raw_payload=raw_payload,
            admissions=[
                {'order_id': e['order_id'], 'type': e['type'], 'status': e['initial_status'], 'reason': e['reason']}
                for e in admitted_entries
            ],
            consecutive_failures=self.consecutive_failures,
            metrics=metrics,
            realtime=True,
        )

        for entry in admitted_entries:
            if entry['initial_status'] in ('rejected', 'deduplicated'):
                self.recent_outcomes.append({
                    'order_id': entry['order_id'],
                    'type': entry['type'],
                    'summary': order_summary(entry['order']) if entry['order'] else entry['type'],
                    'status': entry['initial_status'],
                    'reason': entry['reason'],
                    'resolved_loop': int(current_game_loop),
                })
                self.recent_outcomes = self.recent_outcomes[-32:]
                self._log(
                    'order_status',
                    current_game_loop,
                    order_id=entry['order_id'],
                    order_type=entry['type'],
                    summary=order_summary(entry['order']) if entry['order'] else entry['type'],
                    from_status=None,
                    status=entry['initial_status'],
                    reason=entry['reason'],
                    progress='0/1',
                )
            else:
                self._admit_task(entry['order'], own_units, int(current_game_loop))

        self.round_records.append({
            'round_index': round_index,
            'round_id': round_id,
            'game_loop': issued_loop,
            'next_decision_game_loop': inflight['next_decision_loop'],
            'state_before': state_before,
            'history_before': history_before,
            'round_status': round_status,
            'orders': canonical_orders,
            'rationale': rationale,
            'order_entries': admitted_entries,
            'evaluated_through_game_loop': int(current_game_loop),
            'boundary_settled': False,
        })
        self.history.append({
            'round_index': round_index,
            'game_loop': issued_loop,
            'round_status': round_status,
            'orders': [order_summary(o) for o in canonical_orders],
            'rejected': [
                {'order_id': e['order_id'], 'reason': e['reason']}
                for e in admitted_entries if e['initial_status'] == 'rejected'
            ],
        })

        if self.max_consecutive_failures is not None and self.consecutive_failures >= self.max_consecutive_failures:
            raise ParticipantError(
                f'commander failed {self.consecutive_failures} consecutive realtime rounds ({round_status}: {round_error})'
            )

    def _expire_inflight(self, inflight, *, current_game_loop, elapsed_seconds, stale_reason, round_error, stat_key):
        task = inflight['task']
        task.add_done_callback(_consume_task_exception)
        task.cancel()

        self._inflight = None
        self.active_round_id = None
        self._stats[stat_key] += 1

        self._log(
            'stale_decision_ignored',
            current_game_loop,
            stale_round_id=inflight['round_id'],
            stale_game_loop=inflight['issued_game_loop'],
            current_game_loop=int(current_game_loop),
            elapsed_seconds=round(elapsed_seconds, 3),
            deadline_seconds=self.decision_deadline_seconds,
            max_stale_loops=self.max_stale_loops,
            stale_reason=stale_reason,
            active_round_id=None,
        )

        metrics = {
            'latency_ms': round(elapsed_seconds * 1000.0, 2),
            'prompt_tokens': None,
            'completion_tokens': None,
            'total_tokens': None,
            'cost_usd': None,
        }
        self._record_round_outcome(
            inflight,
            current_game_loop=current_game_loop,
            round_status='timeout',
            round_error=round_error,
            parsed=None,
            metrics=metrics,
            own_units=[],
            enemy_units=[],
        )

    def poll_inflight(self, current_game_loop, *, own_units=None, enemy_units=None, force_supersede=False):
        """Check in-flight LLM decision for completion, wall-clock timeout, or game-loop staleness."""
        inflight = self._inflight
        if inflight is None:
            return False

        now = monotonic()
        elapsed = now - inflight['started_monotonic']
        issued_loop = inflight['issued_game_loop']
        loop_delta = int(current_game_loop) - issued_loop
        task = inflight['task']

        # 1. Explicit superseding when a new decision boundary has arrived.
        if force_supersede or int(current_game_loop) >= inflight['next_decision_loop']:
            self._expire_inflight(
                inflight,
                current_game_loop=current_game_loop,
                elapsed_seconds=elapsed,
                stale_reason='superseded_by_next_round',
                round_error=f'superseded_at_loop_{current_game_loop}',
                stat_key='rounds_superseded',
            )
            return True

        # 2. Wall-clock deadline cutoff (even if task finished right after deadline).
        if elapsed > self.decision_deadline_seconds:
            self._expire_inflight(
                inflight,
                current_game_loop=current_game_loop,
                elapsed_seconds=elapsed,
                stale_reason='wall_deadline_exceeded',
                round_error=f'exceeded_realtime_deadline_{self.decision_deadline_seconds}s',
                stat_key='rounds_expired_wall_timeout',
            )
            return True

        # 3. Game-loop staleness ceiling (sim progressed too far since observation snapshot).
        if loop_delta > self.max_stale_loops:
            self._expire_inflight(
                inflight,
                current_game_loop=current_game_loop,
                elapsed_seconds=elapsed,
                stale_reason='game_loop_stale',
                round_error=f'stale_game_loop:{issued_loop}->{current_game_loop}',
                stat_key='rounds_rejected_stale',
            )
            return True

        if not task.done():
            return False

        # Task completed within both wall-clock and game-loop freshness bounds.
        self._inflight = None
        active_id = self.active_round_id
        self.active_round_id = None

        metrics = {
            'latency_ms': round(elapsed * 1000.0, 2),
            'prompt_tokens': None,
            'completion_tokens': None,
            'total_tokens': None,
            'cost_usd': None,
        }
        round_status = 'ok'
        round_error = None
        parsed = None
        raw_payload = None
        provider_reasoning = None

        try:
            reply = task.result()
        except asyncio.CancelledError:
            round_status = 'timeout'
            round_error = 'cancelled'
        except Exception as exc:
            round_status = 'transport_error'
            round_error = f'{type(exc).__name__}: {exc}'
        else:
            if active_id != inflight['round_id']:
                self._stats['rounds_rejected_stale'] += 1
                self._log(
                    'stale_decision_ignored',
                    current_game_loop,
                    stale_round_id=inflight['round_id'],
                    stale_game_loop=issued_loop,
                    current_game_loop=int(current_game_loop),
                    stale_reason='inactive_round_window',
                    active_round_id=active_id,
                )
                round_status = 'timeout'
                round_error = 'stale_round_window'
            elif isinstance(reply, dict) and 'raw_payload' in reply:
                reply_loop = reply.get('game_loop', issued_loop)
                reply_id = reply.get('round_id', inflight['round_id'])
                if reply_id != inflight['round_id'] or type(reply_loop) is not int or reply_loop != issued_loop:
                    self._stats['rounds_rejected_stale'] += 1
                    self._log(
                        'stale_decision_ignored',
                        current_game_loop,
                        stale_round_id=reply_id if isinstance(reply_id, str) else None,
                        stale_game_loop=reply_loop if type(reply_loop) is int else None,
                        current_game_loop=int(current_game_loop),
                        stale_reason='mismatched_round_identity',
                        active_round_id=inflight['round_id'],
                    )
                    round_status = 'timeout'
                    round_error = 'stale_round_response'
                else:
                    for k in ('prompt_tokens', 'completion_tokens', 'total_tokens', 'cost_usd', 'latency_ms'):
                        if reply.get(k) is not None:
                            metrics[k] = reply[k]
                    raw_payload = reply['raw_payload']
                    provider_reasoning = reply.get('provider_reasoning')
                    parsed, parse_err = parse_decision_payload(reply.get('decision_payload', raw_payload))
                    if parse_err is not None:
                        round_status = 'invalid_response'
                        round_error = parse_err
            else:
                parsed, parse_err = parse_decision_payload(reply)
                if parse_err is not None:
                    round_status = 'invalid_response'
                    round_error = parse_err

        self._record_round_outcome(
            inflight,
            current_game_loop=current_game_loop,
            round_status=round_status,
            round_error=round_error,
            parsed=parsed,
            metrics=metrics,
            raw_payload=raw_payload,
            provider_reasoning=provider_reasoning,
            own_units=own_units or [],
            enemy_units=enemy_units or [],
        )
        return True

    def poll_decision(self, shown, upgrades=None):
        """Check deadline and accept fresh replies between executor ticks."""
        if self._inflight is not None:
            own_units, _, _, enemy_units, _ = self._sync_world(shown, upgrades)
            self.poll_inflight(shown['game_loop'], own_units=own_units, enemy_units=enemy_units)

    async def step_realtime(self, shown, upgrades=None):
        """Non-blocking realtime tick: harvest/expire LLM reply, start new round if due, execute active tasks."""
        own_units, own_by_tag, own_by_type, enemy_units, neutral_units = self._sync_world(shown, upgrades)
        game_loop = int(shown['game_loop'])

        # First settle any in-flight round (completed, wall-expired, stale, or superseded by new boundary).
        self.poll_inflight(
            game_loop,
            own_units=own_units,
            enemy_units=enemy_units,
            force_supersede=(self._inflight is not None and game_loop >= self.next_decision_loop),
        )

        # Launch a new non-blocking decision round at 336-loop boundaries.
        if game_loop >= self.next_decision_loop and self._inflight is None:
            state_before = self.build_observation(shown, own_units, own_by_tag, own_by_type, enemy_units)
            self._start_round(state_before)
            # Yield once so fast/synchronous policies (e.g. scripted baseline) can apply on the same tick
            # without blocking slow remote LLM calls.
            await asyncio.sleep(0)
            self.poll_inflight(game_loop, own_units=own_units, enemy_units=enemy_units)

        return self._execute_step(shown, own_units, own_by_tag, own_by_type, enemy_units, neutral_units)

    async def step(self, shown, upgrades=None):
        """Alias `step` to `step_realtime` so callers using the controller interface never block in realtime."""
        return await self.step_realtime(shown, upgrades=upgrades)

    async def cancel_inflight(self):
        """Cancel and await any running background policy coroutine on match exit."""
        inflight = self._inflight
        self._inflight = None
        self.active_round_id = None
        if inflight is None:
            return
        task = inflight['task']
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
        else:
            with suppress(BaseException):
                task.exception()
