"""Campaign-only sporting statistics and bounded, action-backed replay highlights.

refresh(root) never starts SC2. record_pending(root) attempts one six-second clip;
call it outside the scheduler's async loop. Both return a report/error, not raise.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from sc2.ids.ability_id import AbilityId

from arena.runner import log, save, utc

CLIP_SECONDS = 6
MAX_CASES_PER_AUTHOR = 5
MAX_CASES = 30
MAX_VIDEO_BYTES = 512 * 1024 * 1024
ABILITY_NAMES = {a.value: a.name for a in AbilityId}
RECORD_TIMEOUT = 240


def _load(path, default=None):
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else default


def _inside(root, path):
    path = path.resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f'artifact outside campaign: {path}')
    return path


def _sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@contextmanager
def _locked(root):
    video = root / 'video'
    video.mkdir(parents=True, exist_ok=True)
    with (video / '.lock').open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            if not lock.seek(0, os.SEEK_END):
                lock.write(b'0')
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _failure(root, event, exc):
    error = f'{type(exc).__name__}: {exc}'
    try:
        log(root / 'video' / 'events.jsonl', event, error=error)
    except OSError:
        pass
    return {'error': error}


def _accepted(folder, manifest, diagnostics):
    """Read the full log when available; diagnostic excerpts can omit late actions."""
    path = folder / f'player-{manifest.get("participant_id", 1)}.jsonl'
    batches = diagnostics.get('action_log_excerpt') or []
    if path.is_file():
        with path.open(encoding='utf-8') as stream:
            batches = (json.loads(line) for line in stream if line.strip())
            return _action_rows(batches)
    return _action_rows(batches)


def _action_rows(batches):
    rows = []
    for batch in batches:
        if batch.get('event', 'actions') != 'actions':
            continue
        for command, code in zip(batch.get('commands', []), batch.get('results', [])):
            if code == 1:
                rows.append({'game_loop': batch['game_loop'], 'command': command, 'result': code})
    return rows


def _case_candidates(row, diagnostics, actions, previous):
    milestones = diagnostics.get('milestones') or {}
    abilities = ABILITY_NAMES | {a['ability']: a.get('name', '') for a in (diagnostics.get('commands') or {}).get('by_ability', [])}
    # Worker training and mining are not video milestones.
    meaningful = [a for a in actions if any(word in abilities.get(a['command'].get('ability'), '')
                  for word in ('BUILD_', 'TRAIN_', 'ATTACK'))
                  and not any(word in abilities.get(a['command'].get('ability'), '')
                              for word in ('SCV', 'DRONE', 'PROBE', 'MULE'))]
    for key, command_kind in (('first_new_structure_loop', 'BUILD_'), ('first_army_loop', 'TRAIN_')):
        loop = milestones.get(key)
        before = [a for a in meaningful if isinstance(loop, int) and a['game_loop'] <= loop
                  and command_kind in abilities.get(a['command'].get('ability'), '')]
        if before:
            yield key, loop, before[-1]
    attacks = [a for a in meaningful if 'ATTACK' in abilities.get(a['command'].get('ability'), '')]
    if attacks:
        yield 'first_attack', attacks[0]['game_loop'], attacks[0]
    if previous and previous['outcome'] == 'loss' and row['outcome'] == 'win' and not row['technical']:
        if meaningful:
            yield 'loss_to_win_reversal', meaningful[-1]['game_loop'], meaningful[-1]
    peak = milestones.get('peak_food_army', 0)
    if meaningful and (row['technical'] or (row['outcome'] == 'win' and (row['game_loop'] or 0) <= 4032) or peak >= 80):
        yield 'exceptional_game', meaningful[-1]['game_loop'], meaningful[-1]


def _scan(root, config, cases):
    authors, matches, errors = [], [], []
    selected = {(c['author'], kind) for c in cases for kind in c.get('kinds', [c['kind']])}
    known = {c['id'] for c in cases}
    for author in config['authors']:
        name = author['name']
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name):
            raise ValueError(f'unsafe entrant name: {name}')
        entrant = root / f'entrant-{name}'
        totals = {opponent: dict(wins=0, draws=0, losses=0, technical=0, arena_errors=0)
                  for opponent in config['opponents']}
        authors.append({**author, 'opponents': totals})
        previous = {}
        try:
            state = _load(entrant / 'developer-state.json', {})
        except (OSError, ValueError) as exc:
            errors.append(f'{name}: {exc}')
            continue
        result_times = {e.get('match_id'): e.get('at') for e in state.get('events', []) if e.get('event') == 'match_result'}
        for match in state.get('matches', []):
            if match.get('phase') != 'training':
                continue
            try:
                folder = _inside(root, entrant / match['match_id'])
                manifest = _load(folder / 'manifest.json', {})
                result = _load(folder / 'result.json', {})
                opponent = (match.get('training_opponent') or manifest.get('development', {}).get('training_opponent') or {}).get('id')
                if opponent not in totals:
                    errors.append(f'{name}/{match["match_id"]}: unknown opponent {opponent!r}; not scored')
                    continue
                status = result.get('status', match.get('status'))
                outcome = result.get('outcome', match.get('outcome'))
                technical = status == 'participant_error' or bool(result.get('technical_side') or match.get('technical_side'))
                score = totals[opponent]
                if status == 'arena_error':
                    score['arena_errors'] += 1
                elif technical:
                    score['technical'] += 1
                elif status == 'completed' and outcome in ('win', 'draw', 'loss'):
                    score[{'win': 'wins', 'draw': 'draws', 'loss': 'losses'}[outcome]] += 1
                else:
                    errors.append(f'{name}/{match["match_id"]}: unscored status/outcome {status}/{outcome}')
                sha = match.get('hash')
                snapshot = state.get('snapshots', {}).get(sha, {})
                artifacts = {}
                slot = match.get('campaign_slot')
                decision = entrant / f'game-{slot:02d}-decision.json' if isinstance(slot, int) else None
                note = match.get('author_note') or snapshot.get('author_note')
                if decision and decision.is_file():
                    choice = _load(decision)
                    note = choice.get('note') or choice.get('explanation')
                    if choice.get('carry_previous') is True:
                        note = '[Судья] ' + choice['referee_note']
                    artifacts['decision'] = _inside(root, decision).relative_to(root.resolve()).as_posix()
                for label, path in (('report', folder / 'participant-report.json'), ('result', folder / 'result.json'),
                                    ('manifest', folder / 'manifest.json'),
                                    ('source', entrant / 'snapshots' / str(sha) / 'bot.py'),
                                    ('diff', entrant / 'snapshots' / str(sha) / 'change.diff')):
                    if path.is_file():
                        artifacts[label] = _inside(root, path).relative_to(root.resolve()).as_posix()
                if replay_name := result.get('replay'):
                    replay_path = _inside(root, folder / replay_name)
                    if replay_path.is_file():
                        artifacts['replay'] = replay_path.relative_to(root.resolve()).as_posix()
                row = dict(author=name, opponent=opponent, match_id=match['match_id'], source_sha256=sha,
                           parent=match.get('parent'), status=status, outcome=outcome, technical=technical,
                           technical_side=result.get('technical_side', match.get('technical_side')),
                           reason=result.get('reason', match.get('reason')), game_loop=result.get('game_loop', match.get('game_loop')),
                           finished_at=result.get('finished_at') or result_times.get(match['match_id']),
                           author_note=note, artifacts=artifacts)
                matches.append(row)
                if status == 'arena_error':
                    continue
                diagnostics = match.get('diagnostics') or _load(folder / 'participant-report.json', {})
                actions = _accepted(folder, manifest, diagnostics)
                replay_name = result.get('replay') or match.get('replay')
                replay = _inside(root, folder / replay_name) if replay_name else None
                if replay and replay.is_file() and isinstance(row['game_loop'], int):
                    for kind, loop, action in _case_candidates(row, diagnostics, actions, previous.get(opponent)):
                        if ((name, kind) in selected or len(cases) >= MAX_CASES
                                or sum(c['author'] == name for c in cases) >= MAX_CASES_PER_AUTHOR):
                            continue
                        # Starting on the event avoids an empty worker-only pre-roll before the first army.
                        duration = row['game_loop']
                        if not isinstance(duration, int) or duration < round(CLIP_SECONDS * 22.4) + 1:
                            continue
                        start = max(0, min(loop, duration - round(CLIP_SECONDS * 22.4) - 1))
                        duplicate = next((c for c in cases if c['replay'] == replay.relative_to(root.resolve()).as_posix()
                                          and c['game_loop'] == start), None)
                        if duplicate is not None:
                            duplicate.setdefault('kinds', [duplicate['kind']]).append(kind)
                            selected.add((name, kind))
                            continue
                        identity = f'{name}:{match["match_id"]}:{kind}:{loop}:{sha}'
                        case_id = hashlib.sha256(identity.encode()).hexdigest()[:20]
                        if case_id not in known:
                            cases.append({**row, 'id': case_id, 'kind': kind, 'kinds': [kind],
                                          'milestone_loop': loop, 'game_loop': start, 'seconds': CLIP_SECONDS,
                                          'action': action, 'replay': replay.relative_to(root.resolve()).as_posix(),
                                          'replay_sha256': result.get('replay_sha256') or _sha(replay),
                                          'selected_at': utc(), 'recording_status': 'pending'})
                            selected.add((name, kind))
                            known.add(case_id)
                if not technical and status == 'completed':
                    previous[opponent] = row
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append(f'{name}/{match.get("match_id")}: {type(exc).__name__}: {exc}')
    return authors, matches, errors


def _report(root, config, cases):
    authors, matches, errors = _scan(root, config, cases)
    report = dict(updated_at=utc(), expected_games=len(config['authors']) * len(config['opponents']) * config['games_per_opponent'],
                  sporting_games=sum(a['wins'] + a['draws'] + a['losses'] for author in authors for a in author['opponents'].values()),
                  authors=authors, matches=matches, cases=cases, errors=errors,
                  video_limits=dict(seconds=CLIP_SECONDS, cases=MAX_CASES, bytes=MAX_VIDEO_BYTES, timeout_seconds=RECORD_TIMEOUT))
    save(root / 'video' / 'cases.json', cases)
    save(root / 'campaign-report.json', report)
    lines = ['# Campaign operator / video report', '', f'Updated: {report["updated_at"]}', '',
             f'Expected games: {report["expected_games"]}; sporting games: {report["sporting_games"]}.',
             'Technical games (either side) are separate; arena errors are excluded from W/D/L.', '',
             '| Author / model / thinking | Opponent | W | D | L | Technical | Arena errors (excluded) |',
             '|---|---|---:|---:|---:|---:|---:|']
    for author in authors:
        for opponent, score in author['opponents'].items():
            lines.append(f'| {author["name"]} / {author["model"]} / {author["thinking"]} | {opponent} | '
                         + ' | '.join(str(score[k]) for k in ('wins', 'draws', 'losses', 'technical', 'arena_errors')) + ' |')
    lines += ['', '## Automatic video cases', '', 'Only accepted action-backed cases; no mining/worker-only clips. Pending is not rendered.', '']
    for case in cases:
        lines.append(f'- **{case["recording_status"]}** {case["author"]} / {case["opponent"]}: '
                     f'{", ".join(case.get("kinds", [case["kind"]]))}; '
                     f'{case["match_id"]}, event loop {case["milestone_loop"]}, seek {case["game_loop"]}, '
                     f'source `{case["source_sha256"]}`, replay `{case["replay_sha256"]}`.')
        if case.get('clip'):
            lines.append(f'  [clip]({case["clip"]}) — SHA-256 `{case["clip_sha256"]}`; actual loops '
                         f'{case["recording"]["game_loop"]}–{case["recording"]["through_game_loop"]}.')
        if case.get('error'):
            lines.append(f'  Failure: {case["error"]}')
    lines += ['', '## Match evidence / author notes', '']
    for row in matches:
        lines.append(f'### {row["author"]} / {row["opponent"]} / {row["match_id"]}')
        lines.append(f'{row["status"]} / {row["outcome"]}; technical side: {row["technical_side"]}; '
                     f'finished: {row["finished_at"]}; source: `{row["source_sha256"]}`.')
        lines.append(' · '.join(f'[{label}]({path})' for label, path in row['artifacts'].items()))
        if row.get('author_note'):
            lines.extend('> ' + line for line in str(row['author_note']).splitlines())
        lines.append('')
    if errors:
        lines += ['## Report warnings', ''] + [f'- {error}' for error in errors]
    (root / 'campaign-report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return report


def refresh(root) -> dict:
    """Rebuild campaign-report.{json,md}, discovering cases without launching a client."""
    root = Path(root).resolve()
    try:
        with _locked(root):
            return _report(root, _load(root / 'campaign.json'), _load(root / 'video' / 'cases.json', []))
    except Exception as exc:
        return _failure(root, 'refresh_failed', exc)


def _log_tail(path, size=2048):
    if not path.is_file():
        return ''
    with path.open('rb') as stream:
        stream.seek(max(0, path.stat().st_size - size))
        return stream.read(size).decode('utf-8', errors='replace')


def _trim_logs(directory):
    for path in directory.rglob('*.log'):
        if path.stat().st_size > 1024 * 1024:
            tail = _log_tail(path, 1024 * 1024)
            path.write_text(tail, encoding='utf-8')


def _record(root, case, directory):
    if shutil.which('ffmpeg') is None:
        raise RuntimeError('ffmpeg not found; clip not recorded')
    replay = _inside(root, root / case['replay'])
    source = _inside(root, root / case['artifacts']['source'])
    if _sha(replay) != case['replay_sha256'] or _sha(source) != case['source_sha256']:
        raise RuntimeError('pinned replay/source SHA-256 mismatch')
    manifest = _load(replay.parent / 'manifest.json', {})
    if manifest.get('source_sha256') != case['source_sha256']:
        raise RuntimeError('match manifest does not pin this source version')
    with (directory / 'recorder.log').open('wb') as output:
        argv = [sys.executable, '-m', 'arena.replay', str(replay), str(directory / 'capture'),
                '--game-loop', str(case['game_loop']), '--seconds', str(CLIP_SECONDS), '--active-camera']
        process = subprocess.Popen(argv, cwd=Path(__file__).resolve().parents[2], stdout=output, stderr=subprocess.STDOUT)
        try:
            code = process.wait(timeout=RECORD_TIMEOUT)
        except subprocess.TimeoutExpired:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], stdout=output, stderr=output, timeout=20)
            else:
                process.kill()
            process.wait(timeout=20)
            raise RuntimeError(f'recorder exceeded {RECORD_TIMEOUT}s; process tree terminated')
    if code:
        details = _log_tail(directory / 'recorder.log') + _log_tail(directory / 'capture' / 'capture.log')
        raise RuntimeError(f'recorder exited {code}: {details}')
    recording = _load(directory / 'capture' / 'recording.json', {})
    if not recording.get('activity_verified'):
        raise RuntimeError('recorder did not verify meaningful game activity')
    clip = directory / 'capture' / 'replay.mp4'
    if not clip.is_file() or not clip.stat().st_size:
        raise RuntimeError('recorder produced no clip')
    return recording, clip


def record_pending(root) -> dict:
    """Synchronously attempt at most one case once; failures never stop the campaign."""
    root = Path(root).resolve()
    try:
        with _locked(root):
            cases = _load(root / 'video' / 'cases.json', [])
            case = next((c for c in cases if c['recording_status'] == 'pending'), None)
            if case is None:
                return {'recording_status': 'idle'}
            case.update(recording_status='recording', attempted_at=utc())
            save(root / 'video' / 'cases.json', cases)
            if not re.fullmatch('[0-9a-f]{20}', case['id']):
                raise ValueError('invalid video case ID')
            directory = root / 'video' / case['id']
            created = False
            try:
                used = sum(p.stat().st_size for p in (root / 'video').rglob('*') if p.is_file())
                if used >= MAX_VIDEO_BYTES - 32 * 1024 * 1024:
                    raise RuntimeError('video disk budget exhausted; recording skipped')
                directory.mkdir(exist_ok=False)
                created = True
                save(directory / 'case.json', case)
                log(root / 'video' / 'events.jsonl', 'recording_started', case_id=case['id'], replay=case['replay'],
                    replay_sha256=case['replay_sha256'], source_sha256=case['source_sha256'], game_loop=case['game_loop'])
                recording, clip = _record(root, case, directory)
                _trim_logs(directory)
                if sum(p.stat().st_size for p in directory.rglob('*') if p.is_file()) > 32 * 1024 * 1024:
                    raise RuntimeError('clip exceeded its 32 MiB disk budget')
                case.update(recording_status='rendered', recorded_at=utc(), recording=recording,
                            clip=clip.relative_to(root).as_posix(), clip_sha256=_sha(clip))
                log(root / 'video' / 'events.jsonl', 'clip_rendered', case_id=case['id'],
                    clip=case['clip'], clip_sha256=case['clip_sha256'], recording=recording)
            except Exception as exc:
                case.update(recording_status='failed', error=f'{type(exc).__name__}: {exc}', failed_at=utc())
                # Failed media is not evidence and must not accumulate between games.
                if created:
                    for pattern in ('*.mp4', '*.png'):
                        for path in directory.rglob(pattern):
                            path.unlink(missing_ok=True)
                log(root / 'video' / 'events.jsonl', 'recording_failed', case_id=case['id'], error=case['error'])
            finally:
                if created:
                    _trim_logs(directory)
                    save(directory / 'case.json', case)
                save(root / 'video' / 'cases.json', cases)
            _report(root, _load(root / 'campaign.json'), cases)
            return case
    except Exception as exc:
        return _failure(root, 'record_pending_failed', exc)
