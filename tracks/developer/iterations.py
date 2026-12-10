"""Render the referee ledger as a chronological Markdown edit sheet (v1 read-only + Developer v2)."""
import argparse
import json
import re
from pathlib import Path

from arena.runner import digest
from .ledger import PROTOCOL_VERSION

LINK_RE = re.compile(r'\[[^\]]+\]\(([^)]+)\)')
SCOPE_LABELS = {
    'initial': 'начальный снимок с нуля',
    'patch': 'локальная правка родительской версии',
    'full_rewrite': 'широкое переписывание всей версии (вывод о поведении версии в целом, не отдельной строки)',
}
REASON_LABELS = {
    'initial_champion': 'первая завершённая полная серия панели',
    'higher_panel_score': 'строго больше очков на полной сопоставимой серии',
    'tie_keeps_champion': 'равенство очков — сохраняется действующий champion',
    'lower_panel_score': 'меньше очков, чем у действующего champion',
    'incomplete_series': 'незавершённая серия — претендент не повышается',
    'already_champion': 'снимок уже является действующим champion',
}


def collect_clips(root):
    root = Path(root)
    clips = {}
    video_dir = root / 'video'
    if not video_dir.is_dir():
        return clips
    for path in video_dir.glob('*/recording.json'):
        recording = json.loads(path.read_text(encoding='utf-8'))
        clip = path.parent / recording['clip']
        if clip.is_file():
            clips[recording['match_id']] = clip.relative_to(root).as_posix()
    return clips


def render_v1(state, clips=None):
    lines = [
        f"# Итерации разработки: {state['run_id']}",
        '',
        '**Протокол:** v1 (исторический прогон; статус `champion` Developer v2 задним числом не присваивается).',
        '',
    ]
    decisions = {e['match_id']: e for e in state['events'] if e['event'] == 'decision'}
    titles = {'initial': 'Исходная попытка', 'repair': 'Исправление запуска'}
    for event in state['events']:
        if event['event'] == 'submission_rejected':
            lines.extend([f"**Подача отклонена:** `{event['hash']}` — {event['reason']}. Матч не запущен.", ''])
            continue
        if event['event'] != 'match_reserved' or event['phase'] != 'training':
            continue
        sha, mid = event['hash'], event['match_id']
        snap = state['snapshots'][sha]
        h = snap.get('hypothesis') or {}
        title = titles.get(snap['kind'], f"Итерация {snap['attempt']}")
        lines.extend([f"## {title} · `{mid}`", '', f"**Зафиксировано до матча:** {event['at']}",
                      f"**Версии:** `{snap['parent'] or '∅'}` → `{sha}` · [патч]({snap['diff']}) · [код]({snap['path']})", ''])
        for label, key in [('Что заменено (было → стало)', 'change_summary'),
                           ('Отчёт, на который сослалась модель', 'evidence_match_id'),
                           ('Почему — объяснение модели', 'hypothesis'),
                           ('Что должно измениться', 'prediction')]:
            if key in h or snap['kind'] == 'change':
                value = str(h.get(key) or 'не записано')
                lines.extend([f'**{label}:**', *('> ' + line for line in value.splitlines()), ''])
        if 'metric' in h:
            lines.append(f"**Проверка прогноза:** `{h['metric']}` на первом замере начиная с `game_loop={h['at_loop']}`.")
        result = next((m for m in state['matches'] if m['match_id'] == mid), None)
        if result is None:
            lines.extend(['**Результат матча:** не записан.', ''])
            continue
        lines.append(f"**Результат матча:** {result['status']} · {result['outcome'] or 'нет исхода'} · {result['reason']}.")
        metric = result.get('metric')
        if metric and metric['observed_loop'] is not None:
            loop = metric['observed_loop']
            minutes, seconds = divmod(int(loop / 22.4), 60)
            lines.append(f"**Измерено:** `{metric['metric']} = {metric['value']}` · `game_loop={loop}` · игровое время {minutes}:{seconds:02d}.")
        elif metric:
            lines.append('**Измерено:** замера нет.')
        lines.append(f"**Реплей:** [скачать]({mid}/{result['replay']})" if result['replay'] else '**Реплей:** не сохранён.')
        if clips and mid in clips:
            lines.append(f"**Видео:** [эпизод матча]({clips[mid]})")
        decision = decisions.get(mid)
        lines.extend([f"**Решение модели:** {decision['decision']} — {decision['reason']}" if decision else '**Решение модели:** не записано.', ''])
    return '\n'.join(lines) + '\n'


def _fmt_loop(loop):
    if loop is None:
        return 'нет'
    minutes, seconds = divmod(int(loop / 22.4), 60)
    return f'`game_loop={loop}` ({minutes}:{seconds:02d})'


def render_v2(state, clips=None, root=None):
    root = Path(root) if root else None
    panel_meta = state.get('panel') or {}
    scope = panel_meta.get('selection_scope', 'all_admitted')
    scope_label = 'все допущенные снимки' if scope == 'all_admitted' else 'лучший среди номинированных'
    mode_suffix = ' (офлайн-аудит сохранённых снимков, вне рейтинга)' if state.get('mode') == 'offline_snapshot_audit' else ''

    lines = [
        f"# Итерации разработки: {state['run_id']}",
        '',
        f"**Протокол:** Developer v2{mode_suffix}",
        f"**Точка отсчёта (`v0`):** `{state.get('v0') or 'не зафиксирована'}`",
        f"**Рабочий кандидат (`working_candidate`):** `{state.get('working_candidate') or 'не зафиксирован'}`",
        f"**Чемпион отбора (`champion`):** `{state.get('champion') or 'не выбран'}` ({scope_label})",
        f"**Статус разработки:** {state.get('stop') or 'в процессе'}",
        '',
    ]

    titles = {'initial': 'Исходная попытка', 'repair': 'Исправление запуска'}
    matches_by_id = {m['match_id']: m for m in state.get('matches', [])}

    for event in state.get('events', []):
        if event['event'] == 'submission_rejected':
            lines.extend([f"**Подача отклонена:** `{event['hash']}` (родитель `{event.get('parent') or '∅'}`) — {event['reason']}. Матч не запущен.", ''])
            continue
        if event['event'] == 'working_candidate_selected':
            lines.extend([
                f"**Возврат рабочей основы (`working_candidate`):** `{event.get('previous') or '∅'}` → `{event['working_candidate']}` "
                f"(чемпион не изменён: `{event.get('champion') or 'не выбран'}`).",
                '',
            ])
            continue
        if event['event'] != 'match_reserved' or event.get('phase') != 'training':
            continue

        sha, mid = event['hash'], event['match_id']
        snap = state['snapshots'][sha]
        attempt = snap.get('attempt')
        title = titles.get(snap['kind'], f"Изменение {attempt if attempt is not None else '?'}")
        stats = snap.get('diff_stats') or {}
        scope_desc = SCOPE_LABELS.get(stats.get('scope', 'patch'), stats.get('scope', 'patch'))

        lines.extend([
            f"## {title} · `{mid}`",
            '',
            f"**Зафиксировано до матча:** {event['at']}",
            f"**Версии:** `{snap.get('parent') or '∅'}` → `{sha}` · [патч]({snap['diff']}) · [код]({snap['path']})",
        ])

        result = matches_by_id.get(mid)
        artifact_links = []
        if root is not None:
            if (root / mid / 'manifest.json').is_file():
                artifact_links.append(f'[манифест]({mid}/manifest.json)')
            if (root / mid / 'result.json').is_file():
                artifact_links.append(f'[результат]({mid}/result.json)')
        if result and result.get('replay'):
            if root is None or (root / mid / result['replay']).is_file():
                artifact_links.append(f"[реплей]({mid}/{result['replay']})")
        if clips and mid in clips:
            artifact_links.append(f'[видео]({clips[mid]})')
        if artifact_links:
            lines.append('**Артефакты матча:** ' + ' · '.join(artifact_links))
        lines.append('')

        lines.append(
            f"**В коде изменилось:** `+{stats.get('added_lines', 0)} / -{stats.get('removed_lines', 0)}` строк "
            f"(доля изменений `{stats.get('changed_ratio', 0)}`); {scope_desc}."
        )

        note = snap.get('author_note')
        if note:
            lines.append('**Пояснение автора:**')
            lines.extend('> ' + line for line in str(note).splitlines())
        else:
            lines.append('**Пояснение автора:** не указано (мотив автора неизвестен; скрытые рассуждения не собираются).')

        if result is None:
            lines.extend([
                '**В игре наблюдалось:** результат матча не записан.',
                '**Возможное объяснение редактора:** не заполнено (формируется после эксперимента и участнику не возвращается).',
                '',
            ])
            continue

        if result['status'] == 'completed':
            admit_text = 'допущен к панели отбора'
        elif result['status'] == 'participant_error':
            admit_text = 'ошибка программы (не квалифицируется в `champion`, остаётся в `working_candidate` для исправления)'
        else:
            admit_text = 'инфраструктурный сбой арены (не является спортивным результатом)'

        lines.append(
            f"**В игре наблюдалось:** `{result['status']}` · `{result.get('outcome') or 'нет исхода'}` · "
            f"{_fmt_loop(result.get('game_loop'))} · `{result.get('reason')}` — {admit_text}."
        )
        if not result.get('replay'):
            err = result.get('replay_error')
            lines.append(f"**Реплей:** не сохранён{f' (`{err}`)' if err else ''}.")

        diag = result.get('diagnostics') or {}
        cmds = diag.get('commands') or {}
        ms = diag.get('milestones') or {}
        if cmds or ms:
            lines.append(
                f"- Механика и вехи (весь матч без обрезки хвоста): команд отправлено `{cmds.get('total_commands', 0)}`, "
                f"принято движком `{cmds.get('accepted_commands', 0)}`, отклонено `{cmds.get('rejected_commands', 0)}`; "
                f"первое расширение лимита: {_fmt_loop(ms.get('first_supply_expansion_loop'))}; "
                f"первая боевая единица: {_fmt_loop(ms.get('first_army_loop'))}; "
                f"пик `food_army={ms.get('peak_food_army', 0)}`; "
                f"рабочие к 2:00: `{ms.get('workers_at_2688')}`; "
                f"замеров простоя производства: `{ms.get('production_idle_samples', 0)}`."
            )

        pe = result.get('patch_effect')
        if snap.get('parent') is None:
            lines.append('- Сопоставление с родителем: исходный снимок без родителя.')
        elif not pe or not pe.get('comparable'):
            lines.append('- Сопоставление с родителем: прямое сравнение на идентичных условиях отсутствует.')
        else:
            attr_note = (' (вывод относится к поведению целой версии, а не отдельной строки кода)'
                         if pe.get('attribution') == 'whole_version' else '')
            if pe.get('observable_effect'):
                parts = [f"`{k}`: `{v['parent']} → {v['child']}`" for k, v in pe['changes'].items()]
                lines.append(f"- Эффект относительно родителя `{pe['parent_hash'][:12]}`{attr_note}: " + ', '.join(parts) + '.')
            else:
                lines.append(f"- Эффект относительно родителя `{pe['parent_hash'][:12]}`{attr_note}: наблюдаемый эффект в замерах не выявлен.")

        lines.extend([
            '**Возможное объяснение редактора:** не заполнено (формируется после эксперимента отдельно от фактов арены и участнику не передаётся).',
            '',
        ])

    history = state.get('champion_history') or []
    if panel_meta or history:
        lines.extend(['## Панель отбора и история `champion`', ''])
        if panel_meta:
            opp_desc = ', '.join(f"`{o['id']}` (`{o['sha256'][:12]}…`)" for o in panel_meta.get('opponents', []))
            lines.append(f"**Панель:** `{panel_meta.get('panel_id')}` · соперники: {opp_desc} · seeds: `{panel_meta.get('seeds')}` · старты: `{panel_meta.get('starts')}`.")
            if root is not None and (root / 'panel.json').is_file():
                lines.append('**Сводка панели:** [panel.json](panel.json)')
            lines.append('')
        if not history:
            lines.extend(['Серии отбора ещё не завершены.', ''])
        else:
            for idx, item in enumerate(history, 1):
                verdict = 'НОВЫЙ CHAMPION' if item['promoted'] else 'champion сохранён'
                reason_ru = REASON_LABELS.get(item['reason'], item['reason'])
                inc_pts = f"{item['incumbent_points']}" if item.get('incumbent_points') is not None else '∅'
                lines.append(
                    f"{idx}. **{item['at']}** · претендент `{item['candidate']}`: "
                    f"`{item['challenger_points']}` очк. (`{item['challenger_played']}/{item['total_fixtures']}`, "
                    f"W/D/L `{item['challenger_wins']}/{item['challenger_draws']}/{item['challenger_losses']}`, "
                    f"тех. поражений `{item['challenger_technical_losses']}`) против действующего "
                    f"`{item.get('previous_champion') or '∅'}` (`{inc_pts}` очк.) → **{verdict}** (`{item.get('champion') or '∅'}`): {reason_ru}."
                )
                fixture_links = []
                for fid, rel in sorted((item.get('challenger_fixtures') or {}).items()):
                    if root is None or (root / rel / 'result.json').is_file():
                        entry_str = f"[{fid}]({rel}/result.json)"
                        if root is not None and (root / rel / 'match.SC2Replay').is_file():
                            entry_str += f" ([реплей]({rel}/match.SC2Replay))"
                        fixture_links.append(entry_str)
                if fixture_links:
                    lines.append('   Матчи серии: ' + ', '.join(fixture_links))
            lines.append('')

    return '\n'.join(lines) + '\n'


def render(state, clips=None, root=None):
    if int(state.get('protocol_version', 1)) != PROTOCOL_VERSION:
        return render_v1(state, clips=clips)
    return render_v2(state, clips=clips, root=root)


def verify_journal_sources(root):
    """Verify that iterations.md renders deterministically from saved artifacts and every link resolves to intact files."""
    root = Path(root)
    state = json.loads((root / 'developer-state.json').read_text(encoding='utf-8'))
    clips = collect_clips(root)
    sheet = render(state, clips=clips, root=root)
    targets = LINK_RE.findall(sheet)

    snapshots_verified = replays_verified = results_verified = 0
    for rel in targets:
        target = (root / rel).resolve()
        if not target.is_relative_to(root.resolve()) or not target.is_file():
            raise FileNotFoundError(f'broken journal link {rel!r} in {root}')
        parts = Path(rel).parts
        if len(parts) == 3 and parts[0] == 'snapshots' and parts[2] == 'bot.py':
            sha = parts[1]
            if digest(target.read_bytes()) != sha:
                raise ValueError(f'corrupt snapshot linked in journal: {rel}')
            snapshots_verified += 1
        elif target.name == 'result.json':
            res = json.loads(target.read_text(encoding='utf-8'))
            if res.get('match_id') != target.parent.name:
                raise ValueError(f'mismatched match_id in linked result: {rel}')
            results_verified += 1
        elif target.suffix == '.SC2Replay':
            res_path = target.parent / 'result.json'
            if res_path.is_file():
                res = json.loads(res_path.read_text(encoding='utf-8'))
                if res.get('replay_sha256') and digest(target.read_bytes()) != res['replay_sha256']:
                    raise ValueError(f'corrupt replay linked in journal: {rel}')
            replays_verified += 1

    transitions = state.get('champion_history') or []
    for item in transitions:
        if item.get('promoted'):
            if not item.get('challenger_complete') or item['challenger_played'] != item['total_fixtures']:
                raise ValueError('corrupt champion history: promoted incomplete series')
            if len(item.get('challenger_fixtures') or {}) != item['total_fixtures']:
                raise ValueError('corrupt champion history: missing fixture provenance links')
            for fid, rel_dir in item['challenger_fixtures'].items():
                if not (root / rel_dir / 'result.json').is_file() or not (root / rel_dir / 'manifest.json').is_file():
                    raise FileNotFoundError(f'missing champion provenance match files for {fid}: {rel_dir}')

    return dict(
        protocol_version=int(state.get('protocol_version', 1)),
        links_checked=len(targets),
        snapshots_verified=snapshots_verified,
        results_verified=results_verified,
        replays_verified=replays_verified,
        champion_transitions_verified=len(transitions),
        sheet=sheet,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path, help='directory containing developer-state.json')
    parser.add_argument('--verify', action='store_true', help='verify all linked source artifacts')
    args = parser.parse_args()
    root = args.run
    state = json.loads((root / 'developer-state.json').read_text(encoding='utf-8'))
    clips = collect_clips(root)
    target = root / 'iterations.md'
    target.write_text(render(state, clips=clips, root=root), encoding='utf-8')
    if args.verify:
        verify_journal_sources(root)
    print(target)


if __name__ == '__main__':
    main()
