"""One participant, one clean conversation, single-cycle Developer v2 loop and panel selection."""
import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from sc2.ids.ability_id import AbilityId
from sc2.ids.unit_typeid import UnitTypeId

from arena.league import series_summary
from arena.runner import LOCK, ROOT, digest, save, settings, utc
from .ledger import LIMITS, PROTOCOL_VERSION, Ledger, exclusive
from .panel import (PANEL_CONFIG, analyze_match, compare_parent_child, diff_stats, evaluate_candidate,
                    evaluate_nominated, load_panel, nominated_hashes, scan_candidate_series, scenario_identity,
                    developer_player_name)
from .training_opponents import opponent_info, play as play_training, validate_pool
from .version_git import GitHistory, snapshot_files, write_immutable

HERE = Path(__file__).resolve().parent


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


OMP_SYSTEM = ('Ты участник эксперимента SC2 Developer. Цель — написать автономного Python-бота, побеждающего '
              'в матчах StarCraft II. Отвечай одним JSON-объектом по формату текущего запроса.')

PUBLIC_NOTE_PROMPT = (
    'Во всех ответах добавь "note": краткое публичное резюме решения (1–3 предложения) — что меняешь/выбираешь '
    'и почему, на какие факты из доступного отчёта или ID матча опираешься. Если игровых данных ещё нет, '
    'скажи это прямо; не придумывай наблюдения. Это итог для журнала оператора, а не скрытые рассуждения: '
    'не раскрывай цепочку мыслей, приватные сессии, ключи или внутренние данные провайдера.\n'
)
OMP_FLAGS = ['--no-tools', '--no-extensions', '--no-skills', '--no-rules', '--no-context-files', '--no-prewalk',
             '--no-judge', '--no-spotlight', '--no-lsp', '--no-pty', '--offline', '--no-title']
OMP_CONFIG = ROOT / 'configs/omp-developer.yml'


def check_dry_run(root):
    root = Path(root)
    scenario, lock, _, _ = settings()
    want_scenario = scenario_identity(scenario)
    found = {}
    for path in sorted(root.glob('calibration-*/result.json')):
        result, manifest = load(path), load(path.parent / 'manifest.json')
        if scenario_identity(manifest['scenario']) != want_scenario or manifest['environment'] != lock:
            continue
        fault = manifest['fault']
        if fault is None and result['status'] == 'completed':
            found[f"start-{manifest['participant_start']}"] = result
        elif fault == 'worker' and result['status'] == 'participant_error' and result['game_loop'] >= 128:
            found[fault] = result
        elif (fault == 'client' and result['status'] == 'arena_error' and (result['game_loop'] or 0) >= 128
              and 'SC2 client exited' in result['reason']):
            found[fault] = result
        elif fault in ('fog-move', 'fog-hold') and result['status'] == 'probe_completed' and not result['visible_opponents']:
            found[fault] = result
    # Older calibration manifests can have a null data version; recorded replay metadata locks it.
    recordings = []
    for path in root.glob('recording-*/recording.json'):
        r = load(path)
        if (r['replay_game_version'] == lock['client']['game_version'] and r['replay_data_version'] == lock['client']['data_version']
                and (path.parent / r['clip']).is_file() and (path.parent / r['frame']).is_file()):
            parent = root / r['match_id']
            manifest, result = load(parent / 'manifest.json'), load(parent / 'result.json')
            if (scenario_identity(manifest['scenario']) == want_scenario and result['status'] == 'completed'
                    and digest((parent / result['replay']).read_bytes()) == r['replay_sha256'] == result['replay_sha256']):
                recordings.append(r)
                found.setdefault(f"start-{manifest['participant_start']}", result)
    needed = {'start-0', 'start-1', 'worker', 'client', 'fog-move', 'fog-hold'}
    if missing := needed - found.keys():
        raise RuntimeError(f'calibration missing: {sorted(missing)}')
    hold, move = found['fog-hold'], found['fog-move']
    if hold['worker_view_sha256'] != move['worker_view_sha256'] or hold['opponent_scv'] == move['opponent_scv']:
        raise RuntimeError('hidden-movement experiment did not prove equal inputs')
    if not recordings:
        raise RuntimeError('no validated replay window recording')
    return dict(matches={k: v['match_id'] for k, v in found.items()}, recordings=[r['match_id'] for r in recordings])


class Model:
    def __init__(self, ledger):
        self.ledger = ledger
        lock = load(LOCK)
        self.model = lock['model']
        self.omp = shutil.which('omp.exe') or shutil.which('omp')
        if not self.omp:
            raise RuntimeError('omp not found')
        self.public = ledger.root / 'visible'
        self.public.mkdir(exist_ok=True)
        home = Path(tempfile.gettempdir()) / 'sc2-pilot-omp'
        home.mkdir(exist_ok=True)
        init = next((e for e in ledger.state['events'] if e['event'] == 'session_created'), None)
        if init and not init.get('isolated_profile'):
            raise RuntimeError('refusing to resume historical OMP run: MCP isolation failed; do not replay its conversation')
        profile = Path(os.environ['SC2_OMP_AGENT_DIR']).resolve() if 'SC2_OMP_AGENT_DIR' in os.environ else None
        if (not profile or not profile.is_dir() or profile == Path(os.environ.get('PI_CODING_AGENT_DIR', '.')).resolve()
                or profile == Path.home() / '.omp/agent' or profile.is_relative_to(ROOT)
                or any((profile / p).exists() for p in ('mcp.json', '.mcp.json', 'mcp-packages'))):
            raise RuntimeError('SC2_OMP_AGENT_DIR must be a dedicated pre-authorized profile outside the workspace, without MCP')
        self.env = dict(os.environ, PI_CODING_AGENT_DIR=str(profile))
        for key in ('PI_SESSION_FILE', 'PI_SESSION_ID', 'PI_TOOL_CALL_ID', 'OMPCODE'):
            self.env.pop(key, None)
        if init:
            self.private = home / init['session_scope']
            if not self.private.is_dir():
                raise RuntimeError('private participant session is missing; cannot resume as the same session')
        else:
            installed = subprocess.check_output([self.omp, '--version'], encoding='utf-8').strip()
            if installed != f"omp/{lock['omp']}":
                raise RuntimeError(f'OMP version mismatch: {installed}')
            self.private = Path(tempfile.mkdtemp(prefix='participant-', dir=home))
            (self.private / 'work').mkdir()
            (self.private / 'sessions').mkdir()
        self.flags = ['--model', self.model['selector'], '--models', self.model['selector'],
                      '--thinking', self.model['effort'], *OMP_FLAGS, '--config', str(OMP_CONFIG),
                      '--system-prompt', OMP_SYSTEM]
        self.preflight()
        if not init:
            ledger.event('session_created', session_scope=self.private.name, model=self.model,
                         isolated_profile=True, tokens=None, cost=None)

    def preflight(self):
        dry = subprocess.run([self.omp, *self.flags, '--mode', 'rpc', '--no-ui', '--no-session'],
                             input='{"type":"get_state"}\n', cwd=self.private / 'work', env=self.env,
                             encoding='utf-8', errors='replace', capture_output=True, timeout=20)
        rows = [json.loads(line) for line in dry.stdout.splitlines() if line.startswith('{')]
        result = next((r['data'] for r in rows if r.get('command') == 'get_state' and r.get('success')), {})
        if (dry.returncode or result.get('dumpTools') != [] or result.get('messageCount') != 0
                or result.get('systemPrompt') != [OMP_SYSTEM]):
            self.ledger.event('omp_isolation_failed', exit=dry.returncode,
                              exposed_tools=[t['name'] for t in result.get('dumpTools', [])],
                              message_count=result.get('messageCount'), system_prompt_match=result.get('systemPrompt') == [OMP_SYSTEM])
            raise RuntimeError('OMP failed zero-tool, empty-session, exact-system-prompt preflight; no model request sent')

    def ask(self, phase, prompt):
        if self.ledger.left()['requests'] <= 0:
            raise ValueError('model request budget exhausted')
        number = self.ledger.state['usage']['requests'] + 1
        request = self.public / f'{number:03d}-{phase}.prompt.txt'
        answer = self.public / f'{number:03d}-{phase}.answer.txt'
        request.write_text(prompt + '\n', encoding='utf-8', newline='\n')
        resume = next((e['session_id'] for e in reversed(self.ledger.state['events']) if e.get('session_id')), None)
        flags = [*self.flags, '--print', '--session-dir', str(self.private / 'sessions')]
        if resume:
            flags.extend(['--resume', resume])
        audit_flags = flags.copy()
        audit_flags[audit_flags.index('--session-dir') + 1] = '<private-session>'
        audit_flags[audit_flags.index('--config') + 1] = 'configs/omp-developer.yml'
        self.ledger.request(phase, request.relative_to(self.ledger.root).as_posix(), self.model,
                            ['omp', *audit_flags, '@' + request.relative_to(self.ledger.root).as_posix()])
        try:
            done = subprocess.run([self.omp, *flags, '@' + str(request.resolve())], cwd=self.private / 'work', env=self.env,
                                  capture_output=True, encoding='utf-8', errors='replace', timeout=420)
            session_id = resume
            for p in (self.private / 'sessions').rglob('*.jsonl'):
                with p.open(encoding='utf-8') as raw:
                    entries = [json.loads(line) for line in raw]
                if any(e.get('message', {}).get('role') == 'toolResult' for e in entries):
                    self.ledger.event('omp_isolation_failed', request=number, reason='unexpected tool activity')
                    raise RuntimeError('OMP used tools despite preflight; answer discarded')
                session_id = next((e['id'] for e in entries if e.get('type') == 'session'), None) or session_id
            answer.write_text(done.stdout, encoding='utf-8', newline='\n')
            self.ledger.event('model_response', phase=phase, request=number, session_id=session_id, exit_code=done.returncode,
                              response=answer.relative_to(self.ledger.root).as_posix(), tokens=None, cost=None)
            if done.returncode or not session_id:
                raise RuntimeError(f'OMP exit={done.returncode}, session ID present={bool(session_id)}; see visible answer')
            text = re.sub(r'\A```(?:json)?\s*|\s*```\Z', '', done.stdout.strip())
            value = json.loads(text)
            if not isinstance(value, dict):
                raise ValueError('participant answer is not a JSON object')
            return value
        except subprocess.TimeoutExpired as e:
            self.ledger.event('model_timeout', phase=phase, request=number, tokens=None, cost=None)
            raise RuntimeError('OMP request timed out') from e


def pick_text(obj, field):
    value = obj.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'expected nonempty {field}')
    return value


def optional_note(obj):
    for key in ('note', 'explanation'):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def is_stop_response(obj):
    if 'stop' not in obj:
        return False
    val = obj['stop']
    return val is True or (isinstance(val, str) and bool(val.strip())) or val == ''


def stop_reason(obj):
    val = obj.get('stop')
    if isinstance(val, str) and val.strip():
        return val.strip()
    return 'participant_stopped'


def code(obj):
    return pick_text(obj, 'code').encode('utf-8')


def play(ledger, reservation, scenario=None):
    opponent_id = reservation.get('training_opponent', {}).get('id', 'trusted_pressure')
    result = asyncio.run(play_training(ledger.root / reservation['match_id'], ledger.read(reservation['hash']),
                                       opponent_id, metadata=reservation, scenario=scenario,
                                       participant_name=developer_player_name(ledger, reservation['hash'])))
    return ledger.finish(result), result


def training(ledger, reservation, scenario=None, play_fn=play):
    report, result = play_fn(ledger, reservation, scenario)
    if report['status'] == 'arena_error' and ledger.left()['training'] > 0:
        report, result = play_fn(ledger, ledger.retry(), scenario)
    if report['status'] == 'arena_error':
        raise RuntimeError(f'arena error, not sent to participant: {report["reason"]}')
    return report, result, training_report(ledger, report, result)


def training_report(ledger, report, result):
    """Build participant-visible training report with whole-match commands/milestones and zero panel data."""
    folder = ledger.root / report['match_id']
    folder.mkdir(parents=True, exist_ok=True)
    diagnostics = report.get('diagnostics') or analyze_match(folder, result)
    summary = dict(
        match_id=report['match_id'],
        hash=report['hash'],
        parent=report.get('parent'),
        kind=report['kind'],
        attempt=report.get('attempt'),
        outcome=report['outcome'],
        status=report['status'],
        reason=report['reason'],
        game_loop=report['game_loop'],
        training_opponent=report.get('training_opponent') or opponent_info('trusted_pressure'),
        samples=result.get('samples', []),
        mechanics=diagnostics['mechanics'],
        commands=diagnostics['commands'],
        milestones=diagnostics['milestones'],
        action_log_excerpt=diagnostics['action_log_excerpt'],
        patch_effect=report.get('patch_effect'),
    )
    if 'enemy_sightings' in result:
        summary['enemy_sightings'] = result['enemy_sightings']
        summary['scouting_note'] = (
            'Только вид со своей стороны: первое и последнее наблюдение типа, максимум одновременно видимых. '
            'Для строений координаты — один пример при последнем контакте, не доказательство, что строение ещё там. '
            'Отсутствие контакта не означает уничтожение. Исход определяет SC2; чат gg не завершает игру.'
        )
    save(folder / 'participant-report.json', summary)
    return summary


def participant_history(ledger):
    """Summarize participant's own training trajectory without exposing selection-panel results."""
    rows = []
    for m in ledger.state['matches']:
        if m.get('phase') != 'training' or m.get('status') == 'arena_error':
            continue
        diag = m.get('diagnostics') or {}
        rows.append(dict(
            match_id=m['match_id'],
            hash=m['hash'],
            parent=m.get('parent'),
            kind=m['kind'],
            attempt=m.get('attempt'),
            status=m['status'],
            outcome=m['outcome'],
            game_loop=m['game_loop'],
            training_opponent=m.get('training_opponent') or opponent_info('trusted_pressure'),
            milestones=diag.get('milestones'),
        ))
    return rows


def develop(ledger, max_cycles=LIMITS['changes'], model_factory=Model, calibration=None,
            training_scenario=None, panel=None, run_panel=True, play_fn=play, panel_runner=None,
            training_opponents=None, iteration_limit=None):
    ledger._require_v2()
    if ledger.state.get('mode') == 'offline_snapshot_audit':
        raise ValueError('offline snapshot audit workspace does not accept live model development')
    # Legacy repeats counted accepted strategy changes, not repair or checkout requests.
    def iterations_left():
        if iteration_limit is None:
            return max_cycles - ledger.state['usage']['changes']
        used = sum(e['event'] == 'model_request' and e.get('phase') in ('startup-repair', 'change')
                   for e in ledger.state['events'])
        return iteration_limit - used

    locked_pool = ledger.state.get('training_opponents')
    pool = validate_pool(training_opponents if training_opponents is not None else locked_pool)
    if locked_pool is not None and pool != locked_pool:
        raise ValueError('training opponent pool differs from the locked development run')
    if locked_pool is None and (ledger.state['matches'] or ledger.state['pending']) and pool != ['trusted_pressure']:
        raise ValueError('legacy development runs retain the trusted_pressure training opponent')
    if ledger.state['pending']:
        m = ledger.state['pending']
        path = ledger.root / m['match_id'] / 'result.json'
        ledger.finish(load(path) if path.exists() else dict(
            match_id=m['match_id'], status='arena_error', outcome=None,
            game_loop=None, reason='referee interrupted after reservation', replay=None, samples=[]))

    panel_bundle = panel if panel is not None else (load_panel() if run_panel else None)

    def sync_panel(final=False):
        if not run_panel or panel_bundle is None:
            return
        nomination = panel_bundle['config'].get('nomination', 'all_admitted')
        if nomination != 'all_admitted' and not final:
            return
        done = {h['candidate'] for h in ledger.state.get('champion_history', []) if h.get('challenger_complete')}
        hashes, scope = nominated_hashes(ledger.state, nomination)
        ledger.bind_panel(panel_bundle, selection_scope=scope)
        for sha in hashes:
            if sha not in done:
                evaluate_candidate(ledger, sha, panel_bundle=panel_bundle, runner_fn=panel_runner, selection_scope=scope)

    if ledger.state['stop'] is not None:
        sync_panel(final=True)
        return

    if locked_pool is None:
        ledger.state['training_opponents'] = pool
        ledger.event('training_pool_locked', training_opponents=pool)
    if calibration is not False:
        ledger.event('calibration_accepted', **check_dry_run(calibration or ledger.root))
    model = model_factory(ledger)
    scenario = training_scenario or settings()[0]

    opponents = {opponent_id: opponent_info(opponent_id) for opponent_id in pool}

    def next_opponent():
        return opponents[pool[len(ledger.state['snapshots']) % len(pool)]]

    def opponent_prompt():
        return ('Тренировочный пул (по кругу, одна игра на новую версию): '
                + json.dumps([opponents[opponent_id] for opponent_id in pool], ensure_ascii=False)
                + '\nСледующий тренировочный соперник: '
                + json.dumps(next_opponent(), ensure_ascii=False) + '.\n')

    def run_training(reservation):
        snapshot_index = list(ledger.state['snapshots']).index(reservation['hash'])
        opponent = opponents[pool[snapshot_index % len(pool)]]
        effective = dict(scenario, opponent=opponent['id'], race=f"Terran vs {opponent['race']}")

        def selected_play(ledger, current, scenario):
            current['training_opponent'] = opponent
            ledger.event('training_opponent_assigned', match_id=current['match_id'], training_opponent=opponent)
            return play_fn(ledger, current, scenario)

        return training(ledger, reservation, scenario=effective, play_fn=selected_play)

    training_matches = [m for m in ledger.state['matches'] if m['phase'] == 'training']
    if not training_matches:
        ids = '\n'.join(f'{label}: ' + ' '.join(f'{m.name}={m.value}' for m in enum)
                        for label, enum in [('UnitTypeId', UnitTypeId), ('AbilityId', AbilityId)])
        prompt = (
            'Напиши автономного Terran-бота (`bot.py`), побеждающего в матчах StarCraft II.\n'
            + opponent_prompt()
            + f'Тренировочный сценарий: {scenario["id"]}, точки старта {scenario["starts"]}; '
            'фактический свой старт доступен в observation.start; код соперника закрыт.\n'
            'Гипотезы, прогнозы и целевые метрики не требуются.\n'
            'Верни JSON: {"code": "полный UTF-8 Python исходник bot.py", "note": "<публичное резюме>"}.\n'
            + PUBLIC_NOTE_PROMPT + '\n'
            + (HERE / 'bot.py').read_text(encoding='utf-8') + '\n'
            + (HERE / 'protocol.md').read_text(encoding='utf-8') + '\n' + ids
        )
        initial_resp = model.ask('initial', prompt)
        report, result, summary = run_training(
            ledger.submit(code(initial_resp), None, 'initial', author_note=optional_note(initial_resp)))
    else:
        report = training_matches[-1]
        folder = ledger.root / report['match_id']
        if report['status'] == 'arena_error':
            report, result, summary = run_training(ledger.retry())
        else:
            result = load(folder / 'result.json') if (folder / 'result.json').is_file() else dict(samples=[], **report)
            summary = (load(folder / 'participant-report.json')
                       if (folder / 'participant-report.json').is_file() else training_report(ledger, report, result))
            summary.setdefault('training_opponent', report.get('training_opponent') or opponent_info('trusted_pressure'))

    while ledger.v0 is None and report['game_loop'] is None and report['status'] == 'participant_error':
        if iteration_limit is not None and iterations_left() <= 0:
            ledger.stop_run('iteration_limit')
            sync_panel(final=True)
            return
        if ledger.left()['training'] <= 0 or ledger.left()['requests'] <= 0:
            ledger.stop_run('budget before v0')
            sync_panel(final=True)
            return
        broken_src = ledger.read(ledger.working_candidate).decode('utf-8')
        repair_prompt = (
            'Матч не запустился (ошибка старта до игрового цикла 0). '
            'Верни исправленный полный JSON {"code": "полный UTF-8 Python bot.py", "note": "<публичное резюме>"} '
            'либо {"stop": true, "note": "<публичное резюме>"}.\n'
            + PUBLIC_NOTE_PROMPT
            + opponent_prompt()
            + 'Отчёт об ошибке: ' + json.dumps(summary, ensure_ascii=False)
            + '\nТекущий код:\n' + broken_src
        )
        response = model.ask('startup-repair', repair_prompt)
        if is_stop_response(response):
            ledger.stop_run(stop_reason(response), author_note=optional_note(response))
            sync_panel(final=True)
            return
        report, result, summary = run_training(
            ledger.submit(code(response), ledger.working_candidate, 'repair', author_note=optional_note(response)))

    if ledger.v0 is None and report['status'] == 'arena_error':
        raise RuntimeError('environment did not complete the first training match')

    if ledger.v0 and not any(e['event'] == 'first_working_snapshot' for e in ledger.state['events']):
        v0_match = next(m['match_id'] for m in ledger.state['matches']
                        if m['phase'] == 'training' and m['hash'] == ledger.v0 and m['status'] == 'completed')
        ledger.event('first_working_snapshot', hash=ledger.v0, match_id=v0_match)

    sync_panel(final=False)

    while (iterations_left() > 0
           and ledger.left()['changes'] > 0
           and ledger.left()['training'] > 0
           and ledger.left()['requests'] > 0):
        current_sha = ledger.working_candidate
        current_code = ledger.read(current_sha).decode('utf-8')
        step_prompt = (
            'Рабочий цикл разработки Terran-бота. Цель — выигрывать матчи.\n'
            + opponent_prompt()
            + f'Остаток бюджета: итераций={iterations_left()}, изменений до защитного лимита={ledger.left()["changes"]}, '
            f'тренировок={ledger.left()["training"]}, запросов={ledger.left()["requests"]}.\n'
            'Разрешены полный переписанный bot.py, одновременная смена открытия/экономики/состава армии/микроконтроля '
            'и развитие идеи через несколько версий подряд. Гипотеза, прогноз и метрика не требуются.\n'
            'Ответь одним JSON-объектом:\n'
            '- следующая версия: {"code": "полный UTF-8 Python bot.py", "note": "<публичное резюме>"} '
            '(необязательно: "parent": "<sha256 любого своего снимка>");\n'
            '- возврат рабочей основы без новой правки: {"checkout": "<sha256 своего снимка>", "note": "<публичное резюме>"};\n'
            '- завершение разработки: {"stop": true, "note": "<публичное резюме>"}.\n'
            + PUBLIC_NOTE_PROMPT + '\n'
            f'Текущий working_candidate: {current_sha}\n'
            'История своих тренировок: ' + json.dumps(participant_history(ledger), ensure_ascii=False)
            + '\nПоследний тренировочный отчёт: ' + json.dumps(summary, ensure_ascii=False)
            + '\nКод текущего working_candidate:\n' + current_code
        )
        choice = model.ask('change', step_prompt)
        if is_stop_response(choice):
            if choice.get('working_candidate'):
                ledger.checkout(pick_text(choice, 'working_candidate'), reason=optional_note(choice) or 'selected_before_stop')
            ledger.stop_run(stop_reason(choice), author_note=optional_note(choice))
            sync_panel(final=True)
            return
        if 'checkout' in choice and 'code' not in choice:
            target_sha = pick_text(choice, 'checkout')
            ledger.checkout(target_sha, reason=optional_note(choice))
            prior_match = next((m for m in reversed(ledger.state['matches'])
                                if m['phase'] == 'training' and m['hash'] == target_sha and m['status'] != 'arena_error'), None)
            if prior_match:
                pdir = ledger.root / prior_match['match_id']
                if (pdir / 'participant-report.json').is_file():
                    summary = load(pdir / 'participant-report.json')
                    summary.setdefault('training_opponent', prior_match.get('training_opponent') or opponent_info('trusted_pressure'))
            continue

        chosen_parent = pick_text(choice, 'parent') if choice.get('parent') is not None else ledger.working_candidate
        reservation = ledger.submit(code(choice), chosen_parent, 'change', author_note=optional_note(choice))
        report, result, summary = run_training(reservation)
        if ledger.v0 and not any(e['event'] == 'first_working_snapshot' for e in ledger.state['events']):
            ledger.event('first_working_snapshot', hash=ledger.v0, match_id=report['match_id'])
        sync_panel(final=False)

    ledger.stop_run('iteration_limit' if iteration_limit is not None and iterations_left() <= 0
                    else 'configured cycle limit or protective budget reached')
    sync_panel(final=True)


def select(ledger, panel_bundle=None, runner_fn=None):
    """Run or resume judge-owned selection panel without any LLM calls."""
    panel_bundle = panel_bundle or load_panel()
    summary, decisions = evaluate_nominated(ledger, panel_bundle=panel_bundle, runner_fn=runner_fn)
    return summary


def compare(ledger, panel_bundle=None, runner_fn=None):
    """Compare v0 and panel-selected champion using only each version's own panel matches and intrinsic metrics."""
    ledger._require_v2()
    v0, champ = ledger.v0, ledger.champion
    if not v0:
        raise RuntimeError('no working v0 snapshot to compare')
    panel_bundle = panel_bundle or load_panel()
    if champ is None:
        evaluate_nominated(ledger, panel_bundle=panel_bundle, runner_fn=runner_fn)
        champ = ledger.champion
    if not champ:
        raise RuntimeError('no qualified champion from a completed selection panel')

    roles = []
    for role, sha in (('v0', v0), ('champion', champ)):
        verified = scan_candidate_series(ledger.root, sha, panel_bundle)
        summary = series_summary(panel_bundle['fixtures'], verified)
        if not summary['complete']:
            evaluate_candidate(ledger, sha, panel_bundle=panel_bundle, runner_fn=runner_fn)
            verified = scan_candidate_series(ledger.root, sha, panel_bundle)
            summary = series_summary(panel_bundle['fixtures'], verified)
        if not summary['complete']:
            raise RuntimeError(f'incomplete selection panel series for {role} ({sha})')
        per_fixture = {}
        for fid, rec in verified.items():
            mdir = ledger.root / rec['artifact']
            res = load(mdir / 'result.json')
            diag = analyze_match(mdir, res)
            per_fixture[fid] = dict(**rec, milestones=diag['milestones'], commands=diag['commands'])
        roles.append(dict(role=role, hash=sha, **summary, fixtures=per_fixture))

    payload = dict(
        protocol_version=PROTOCOL_VERSION,
        panel_id=panel_bundle['config']['id'],
        panel_signature=panel_bundle['signature'],
        same_hash=(v0 == champ),
        rows=roles,
        remaining=ledger.left(),
    )
    save(ledger.root / 'comparison.json', payload)
    ledger.event('comparison', result='comparison.json', v0=v0, champion=champ, same_hash=(v0 == champ))
    return payload


def audit_snapshots(target_root, source_root, snapshot_hashes=None, panel_bundle=None, run_panel=False, runner_fn=None):
    """Import saved snapshots read-only into an offline v2 audit directory without touching source_root or assigning prior champion."""
    source_root = Path(source_root)
    target_root = Path(target_root)
    if target_root.resolve().is_relative_to(source_root.resolve()):
        raise ValueError('target_root must be outside source_root')
    source_ledger = Ledger(source_root)
    src_state = source_ledger.state

    if snapshot_hashes is None:
        snapshot_hashes = []
        for m in src_state.get('matches', []):
            if m.get('phase') == 'training' and m.get('status') == 'completed' and m['hash'] not in snapshot_hashes:
                snapshot_hashes.append(m['hash'])

    if not snapshot_hashes:
        raise ValueError('no saved snapshots specified for offline audit')

    with exclusive(target_root):
        ledger = Ledger(target_root)
        if ledger.path.exists() and ledger.state.get('mode') != 'offline_snapshot_audit':
            raise ValueError('target_root already contains a non-audit run')
        if ledger.state.get('source_run') and Path(ledger.state['source_run']).resolve() != source_root.resolve():
            raise ValueError('offline audit is already bound to a different source run')
        ledger.state['mode'] = 'offline_snapshot_audit'
        ledger.state['non_rating'] = True
        ledger.state['source_run'] = source_root.as_posix()
        # Retain all ancestry in Git even when this audit selects only a few snapshots.
        GitHistory(target_root).sync(src_state, evidence_root=source_root)

        for idx, sha in enumerate(snapshot_hashes):
            code_bytes, patch_bytes = snapshot_files(source_root, sha)
            if sha in ledger.state['snapshots']:
                if snapshot_files(target_root, sha) != (code_bytes, patch_bytes):
                    raise ValueError(f'offline audit evidence conflicts with source: {sha}')
                continue
            src_snap = src_state['snapshots'][sha]
            raw_parent = src_snap.get('parent')
            parent_bytes = source_ledger.read(raw_parent) if raw_parent else b''
            folder = ledger.snapshots / sha
            folder.mkdir(parents=True, exist_ok=True)
            for name, data in (('bot.py', code_bytes), ('change.diff', patch_bytes)):
                write_immutable(folder / name, data)
            _, stats = diff_stats(parent_bytes, code_bytes, parent=raw_parent)

            src_match = next((m for m in src_state.get('matches', [])
                              if m.get('phase') == 'training' and m['hash'] == sha and m.get('status') != 'arena_error'), None)
            admitted = bool(src_match and src_match.get('status') == 'completed')
            ledger.state['snapshots'][sha] = dict(
                parent=raw_parent,
                parent_in_source=raw_parent,
                kind=src_snap.get('kind', 'initial' if idx == 0 else 'change'),
                attempt=src_snap.get('attempt'),
                author_note=None,
                diff_stats=stats,
                admitted=admitted,
                created_at=src_snap.get('created_at') or utc(),
                path=f'snapshots/{sha}/bot.py',
                diff=f'snapshots/{sha}/change.diff',
            )
            if src_match:
                src_mdir = source_root / src_match['match_id']
                src_res = load(src_mdir / 'result.json') if (src_mdir / 'result.json').is_file() else dict(samples=[], **src_match)
                diag = analyze_match(src_mdir, src_res)
                parent_effect = None
                if raw_parent:
                    p_match = next((m for m in src_state.get('matches', [])
                                    if m.get('phase') == 'training' and m['hash'] == raw_parent and m.get('status') != 'arena_error'), None)
                    if p_match:
                        p_mdir = source_root / p_match['match_id']
                        p_res = load(p_mdir / 'result.json') if (p_mdir / 'result.json').is_file() else dict(samples=[], **p_match)
                        p_row = dict(hash=raw_parent, match_id=p_match['match_id'], status=p_match['status'],
                                     outcome=p_match.get('outcome'), diagnostics=analyze_match(p_mdir, p_res))
                        cur_row = dict(hash=sha, match_id=src_match['match_id'], status=src_match['status'],
                                       outcome=src_match.get('outcome'), diagnostics=diag)
                        p_man = load(p_mdir / 'manifest.json') if (p_mdir / 'manifest.json').is_file() else None
                        c_man = load(src_mdir / 'manifest.json') if (src_mdir / 'manifest.json').is_file() else None
                        parent_effect = compare_parent_child(p_row, cur_row, p_man, c_man, stats)
                local_mdir = target_root / src_match['match_id']
                local_mdir.mkdir(parents=True, exist_ok=True)
                for fname in ('manifest.json', 'result.json', 'events.jsonl', 'player-1.jsonl', 'player-2.jsonl', 'match.SC2Replay'):
                    if (src_mdir / fname).is_file() and not (local_mdir / fname).exists():
                        shutil.copy2(src_mdir / fname, local_mdir / fname)
                row = dict(
                    match_id=src_match['match_id'],
                    hash=sha,
                    phase='training',
                    **ledger.state['snapshots'][sha],
                    status=src_match['status'],
                    outcome=src_match.get('outcome'),
                    game_loop=src_match.get('game_loop'),
                    reason=src_match.get('reason'),
                    replay=src_match.get('replay'),
                    diagnostics=diag,
                    patch_effect=parent_effect,
                )
                src_reserved = next((e for e in src_state.get('events', [])
                                     if e.get('event') == 'match_reserved' and e.get('match_id') == src_match['match_id']), {})
                src_finished = next((e for e in src_state.get('events', [])
                                     if e.get('event') == 'match_result' and e.get('match_id') == src_match['match_id']), {})
                ledger.state['matches'].append(row)
                ledger.event('match_reserved', at=src_reserved.get('at') or ledger.state['snapshots'][sha]['created_at'],
                             match_id=row['match_id'], hash=sha, phase='training',
                             **ledger.state['snapshots'][sha])
                if admitted and ledger.state['v0'] is None:
                    ledger.state['v0'] = sha
                ledger.state['working_candidate'] = sha
                ledger.event('match_result', at=src_finished.get('at') or src_res.get('finished_at'),
                             **{k: v for k, v in row.items() if k != 'diagnostics'},
                             v0=ledger.state['v0'], working_candidate=ledger.state['working_candidate'],
                             champion=ledger.state['champion'])

        if ledger.state['stop'] is None:
            ledger.stop_run('offline_snapshot_audit_imported')
        if run_panel:
            select(ledger, panel_bundle=panel_bundle, runner_fn=runner_fn)
        return ledger.state


def status_payload(root):
    """Read-only status summary; never creates lock files or mutates historical runs."""
    ledger = Ledger(root)
    if ledger.protocol_version != PROTOCOL_VERSION:
        return dict(
            protocol_version=ledger.protocol_version,
            v0=ledger.state.get('v0'),
            active=ledger.state.get('active'),
            frozen=ledger.state.get('frozen'),
            champion=None,
            stop=ledger.state.get('stop'),
            remaining=ledger.left(),
        )
    return dict(
        protocol_version=PROTOCOL_VERSION,
        v0=ledger.v0,
        working_candidate=ledger.working_candidate,
        champion=ledger.champion,
        stop=ledger.state.get('stop'),
        remaining=ledger.left(),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('run', type=Path)
    parser.add_argument('command', choices=['check', 'develop', 'select', 'compare', 'audit-snapshots', 'status'])
    parser.add_argument('--cycles', type=int, choices=range(1, LIMITS['changes'] + 1), default=LIMITS['changes'])
    parser.add_argument('--calibration', type=Path)
    parser.add_argument('--panel', type=Path, default=PANEL_CONFIG)
    parser.add_argument('--skip-panel', action='store_true')
    parser.add_argument('--from-run', type=Path, help='read-only source run for audit-snapshots')
    parser.add_argument('--snapshots', nargs='*', help='explicit snapshot SHA-256 list for audit-snapshots')
    parser.add_argument('--run-panel', action='store_true', help='evaluate panel during audit-snapshots')
    args = parser.parse_args()
    if args.command == 'check':
        print(json.dumps(check_dry_run(args.run), ensure_ascii=False))
        return
    if args.command == 'status':
        print(json.dumps(status_payload(args.run), ensure_ascii=False))
        return
    panel_bundle = load_panel(args.panel)
    if args.command == 'audit-snapshots':
        if args.from_run is None:
            parser.error('audit-snapshots requires --from-run')
        audit_snapshots(args.run, args.from_run, snapshot_hashes=args.snapshots or None,
                        panel_bundle=panel_bundle, run_panel=args.run_panel)
        print(json.dumps(status_payload(args.run), ensure_ascii=False))
        return
    with exclusive(args.run):
        ledger = Ledger(args.run)
        if args.command == 'develop':
            develop(ledger, args.cycles, calibration=args.calibration, panel=panel_bundle, run_panel=not args.skip_panel)
        elif args.command == 'select':
            select(ledger, panel_bundle=panel_bundle)
        elif args.command == 'compare':
            compare(ledger, panel_bundle=panel_bundle)
        print(json.dumps(status_payload(args.run), ensure_ascii=False))


if __name__ == '__main__':
    main()
