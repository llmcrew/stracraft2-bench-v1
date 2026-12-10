"""Referee-owned Developer v2 state. Callers hold the exclusive per-run OS lock for writes."""
from contextlib import contextmanager
import json
import os
import re
import uuid
from pathlib import Path
from types import MappingProxyType

from arena.league import select_champion
from arena.runner import digest, save, utc
from arena.workers import SOURCE_LIMIT
from .panel import analyze_match, compare_parent_child, diff_stats, load_json
from .version_git import GitHistory, write_immutable

PROTOCOL_VERSION = 2
LIMITS = {'requests': 150, 'training': 16, 'feedback_matches': 24, 'changes': 10}
CAMPAIGN_PROFILE = 'campaign-27'
CAMPAIGN_LIMITS = MappingProxyType({**LIMITS, 'training': 27, 'feedback_matches': 27, 'changes': 26})


@contextmanager
def exclusive(root):
    import msvcrt

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.developer.lock').open('a+b') as lock:
        if not lock.seek(0, os.SEEK_END):
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        yield


class Ledger:
    def __init__(self, root, *, campaign=False):
        self.root = Path(root)
        self.path = self.root / 'developer-state.json'
        self.snapshots = self.root / 'snapshots'
        if self.path.exists():
            # Preserve historical protocol v1 state verbatim; never assign champion retroactively.
            self.state: dict = json.loads(self.path.read_text(encoding='utf-8'))
        else:
            self.state = dict(
                protocol_version=PROTOCOL_VERSION,
                run_id=self.root.name,
                created_at=utc(),
                usage=dict.fromkeys(LIMITS, 0),
                events=[],
                snapshots={},
                matches=[],
                v0=None,
                working_candidate=None,
                champion=None,
                champion_history=[],
                panel=None,
                stop=None,
                pending=None,
            )
            if campaign:
                self.state['budget_profile'] = CAMPAIGN_PROFILE
        profile = self.state.get('budget_profile')
        if profile not in (None, CAMPAIGN_PROFILE):
            raise ValueError(f'unknown immutable budget profile: {profile}')
        if campaign and profile != CAMPAIGN_PROFILE:
            raise ValueError('cannot convert an existing default ledger to a campaign')
        self._campaign = profile == CAMPAIGN_PROFILE
        self._limits = CAMPAIGN_LIMITS if self._campaign else LIMITS

    @property
    def protocol_version(self):
        return int(self.state.get('protocol_version', 1))

    @property
    def v0(self):
        return self.state.get('v0')

    @property
    def working_candidate(self):
        return self.state.get('working_candidate')

    @property
    def champion(self):
        if self.protocol_version != PROTOCOL_VERSION:
            return None
        return self.state.get('champion')

    def _require_v2(self):
        if self.protocol_version != PROTOCOL_VERSION:
            raise ValueError('historical protocol v1 state is immutable under Developer v2; championship cannot be assigned retroactively')

    def left(self):
        return {k: cap - self.state['usage'][k] for k, cap in self._limits.items()}

    def event(self, name, /, **fields):
        self._require_v2()
        self.root.mkdir(parents=True, exist_ok=True)
        stamp = fields.pop('at', None) or utc()
        self.state['events'].append(dict(at=stamp, event=name, **fields, remaining=self.left()))
        save(self.path, self.state)

    def debit(self, *keys):
        self._require_v2()
        remaining = self.left()
        if any(remaining[k] <= 0 for k in keys):
            raise ValueError(f'budget exhausted: {keys}; remaining {remaining}')
        for k in keys:
            self.state['usage'][k] += 1

    def request(self, phase, prompt_path, model, command):
        self._require_v2()
        if self.state['pending'] or self.state['stop'] is not None:
            raise ValueError('model calls disabled during a match and after stop')
        self.debit('requests')
        n = self.state['usage']['requests']
        self.event('model_request', request=n, phase=phase, prompt=prompt_path, model=model, command=command,
                   tokens=None, cost=None)
        return n

    def read(self, sha):
        if not re.fullmatch('[0-9a-f]{64}', sha or ''):
            raise ValueError('invalid snapshot hash')
        data = (self.snapshots / sha / 'bot.py').read_bytes()
        if digest(data) != sha:
            raise ValueError(f'snapshot verification failed: {sha}')
        return data

    def submit(self, code, parent=None, kind='change', author_note=None):
        self._require_v2()
        if self.state['pending'] or self.state['stop'] is not None:
            raise ValueError('development already has a pending match or is stopped')
        if not isinstance(code, (bytes, bytearray)):
            raise ValueError('code must be UTF-8 bytes')
        code = bytes(code)
        if kind not in ('initial', 'repair', 'change') or not 0 < len(code) <= SOURCE_LIMIT:
            raise ValueError('invalid submission kind or source empty / exceeds 128 KiB')
        code.decode('utf-8')
        if author_note is not None:
            if not isinstance(author_note, str):
                raise ValueError('author_note must be a string or None')
            author_note = author_note.strip() or None
        sha = digest(code)
        if sha in self.state['snapshots']:
            raise ValueError('unchanged or previously submitted hash; select parent or checkout existing snapshot instead')

        training_matches = [m for m in self.state['matches'] if m['phase'] == 'training']
        prior = training_matches[-1] if training_matches else None
        if prior and prior['status'] == 'arena_error':
            raise ValueError('retry unresolved arena_error before submitting new code')

        if kind == 'initial':
            if self.state['snapshots'] or parent is not None:
                raise ValueError('initial snapshot can only be submitted once without parent')
            old = b''
        elif kind == 'repair':
            if (self.state['v0'] is not None or not prior or prior['status'] != 'participant_error'
                    or prior['game_loop'] is not None):
                raise ValueError('free repair only after startup failure before game feedback and v0')
            parent = parent if parent is not None else (self.state['working_candidate'] or prior['hash'])
            if parent != prior['hash']:
                raise ValueError('startup repair must descend from the failed startup snapshot')
            old = self.read(parent)
        else:
            if not prior:
                raise ValueError('change requires a prior training match')
            parent = parent if parent is not None else (self.state['working_candidate'] or prior['hash'])
            if parent not in self.state['snapshots']:
                raise ValueError('parent must name an existing own snapshot')
            old = self.read(parent)

        keys = ('training', 'feedback_matches') + (('changes',) if kind == 'change' else ())
        if any(self.left()[k] <= 0 for k in keys):
            self.event('submission_rejected', hash=sha, parent=parent, reason='budget_exhausted', kind=kind)
            raise ValueError(f'budget exhausted: {keys}')

        self.snapshots.mkdir(parents=True, exist_ok=True)
        folder = self.snapshots / sha
        folder.mkdir(exist_ok=True)
        # Source bytes enter the match only through read(), never from an editable work copy.
        write_immutable(folder / 'bot.py', code)
        diff_text, stats = diff_stats(old, code, parent=parent)
        diff_text = diff_text.replace('+++ candidate', f'+++ {sha}', 1)
        patch = diff_text.encode('utf-8')
        write_immutable(folder / 'change.diff', patch)
        history = GitHistory(self.root)
        commits = history.sync(self.state)
        # Publish before reserving the match; retry after a crash reuses the same commit.
        history.record(sha, parent, code, patch, parent_commit=commits.get(parent))
        self.debit(*keys)
        self.state['snapshots'][sha] = dict(
            parent=parent,
            kind=kind,
            attempt=self.state['usage']['changes'] if kind == 'change' else None,
            author_note=author_note,
            diff_stats=stats,
            admitted=None,
            created_at=utc(),
            path=f'snapshots/{sha}/bot.py',
            diff=f'snapshots/{sha}/change.diff',
        )
        return self.begin(sha, 'training')

    def checkout(self, sha, reason=None):
        """Explicitly return working_candidate to any own snapshot without touching champion or budget."""
        self._require_v2()
        if self.state['pending'] or self.state['stop'] is not None:
            raise ValueError('cannot change working_candidate during a match or after stop')
        if sha not in self.state['snapshots']:
            raise ValueError('working_candidate must be an existing own snapshot')
        self.read(sha)
        previous = self.state['working_candidate']
        self.state['working_candidate'] = sha
        self.event('working_candidate_selected', previous=previous, working_candidate=sha,
                   champion=self.state['champion'], reason=reason)
        return sha

    def begin(self, sha, phase, debit=False):
        self._require_v2()
        if self.state['pending']:
            raise ValueError('a match is already pending')
        self.read(sha)
        if phase != 'training':
            raise ValueError('ledger.begin only reserves training matches in Developer v2')
        if self.state['stop'] is not None:
            raise ValueError('training cannot continue after stop')
        if debit:
            self.debit('training', 'feedback_matches')
        m = dict(match_id=f'{phase}-{uuid.uuid4().hex[:12]}', hash=sha, phase=phase,
                 **self.state['snapshots'][sha])
        self.state['pending'] = m
        self.event('match_reserved', **m)
        return m

    def reserve_training(self, sha=None):
        """Reserve the next campaign game for an own snapshot without resubmitting it."""
        self._require_v2()
        if not self._campaign:
            raise ValueError('reserving an unchanged snapshot requires a campaign ledger')
        prior = next((m for m in reversed(self.state['matches']) if m['phase'] == 'training'), None)
        if prior is None:
            raise ValueError('unchanged training requires a prior training match')
        if prior['status'] == 'arena_error':
            raise ValueError('retry unresolved arena_error before reserving another game')
        sha = self.working_candidate if sha is None else sha
        if sha not in self.state['snapshots']:
            raise ValueError('training must use an existing own snapshot')
        return self.begin(sha, 'training', debit=True)

    def retry(self):
        self._require_v2()
        if self.state['pending']:
            raise ValueError('a match is already pending')
        training_matches = [m for m in self.state['matches'] if m['phase'] == 'training']
        if not training_matches:
            raise ValueError('no prior training match to retry')
        prior = training_matches[-1]
        if prior['status'] != 'arena_error':
            raise ValueError('retry only repeats the unchanged hash after an arena error')
        # Campaign arena failures retry the same reserved slot, including at the cap.
        return self.begin(prior['hash'], 'training', debit=not self._campaign)

    def finish(self, result):
        self._require_v2()
        pending = self.state['pending']
        if not pending or pending['match_id'] != result['match_id']:
            raise ValueError('match does not match the reserved ID')
        sha = pending['hash']
        match_dir = self.root / pending['match_id']
        diagnostics = analyze_match(match_dir, result)
        row = {
            **pending,
            'status': result['status'],
            'outcome': result['outcome'],
            'game_loop': result['game_loop'],
            'reason': result['reason'],
            'replay': result['replay'],
            'replay_error': result.get('replay_error'),
            'diagnostics': diagnostics,
        }
        parent_sha = pending.get('parent')
        if parent_sha:
            parent_row = next((m for m in reversed(self.state['matches'])
                               if m['phase'] == 'training' and m['hash'] == parent_sha and m['status'] != 'arena_error'), None)
            parent_manifest = (load_json(self.root / parent_row['match_id'] / 'manifest.json')
                               if parent_row and (self.root / parent_row['match_id'] / 'manifest.json').is_file() else None)
            child_manifest = load_json(match_dir / 'manifest.json') if (match_dir / 'manifest.json').is_file() else None
            row['patch_effect'] = compare_parent_child(parent_row, row, parent_manifest, child_manifest,
                                                       pending.get('diff_stats'))
        else:
            row['patch_effect'] = None

        self.state['matches'].append(row)
        self.state['pending'] = None

        if row['status'] != 'arena_error':
            # working_candidate advances even after defeat or participant_error so multi-version plans can continue.
            self.state['working_candidate'] = sha
            if row['status'] == 'completed':
                self.state['snapshots'][sha]['admitted'] = True
                if self.state['v0'] is None:
                    self.state['v0'] = sha
            else:
                self.state['snapshots'][sha]['admitted'] = False
            row['admitted'] = self.state['snapshots'][sha]['admitted']

        self.event('match_result', **{k: v for k, v in row.items() if k != 'diagnostics'},
                   v0=self.state['v0'], working_candidate=self.state['working_candidate'],
                   champion=self.state['champion'])
        return row

    def stop_run(self, reason='participant_stopped', author_note=None):
        self._require_v2()
        if self.state['pending'] or self.state['stop'] is not None:
            raise ValueError('can only stop once, without a pending match')
        if author_note is not None and not isinstance(author_note, str):
            raise ValueError('author_note must be a string or None')
        note = author_note.strip() if author_note else None
        self.state['stop'] = str(reason).strip() or 'participant_stopped'
        self.event('development_stopped', v0=self.state['v0'],
                   working_candidate=self.state['working_candidate'],
                   champion=self.state['champion'], reason=self.state['stop'],
                   **({'author_note': note} if note else {}))

    def bind_panel(self, panel_bundle, selection_scope='all_admitted'):
        self._require_v2()
        existing = self.state.get('panel')
        if existing and existing['panel_signature'] != panel_bundle['signature']:
            raise RuntimeError('panel configuration changed mid-run; refusing to mix incomparable selection series')
        if not existing or existing.get('selection_scope') != selection_scope:
            self.state['panel'] = dict(
                panel_id=panel_bundle['config']['id'],
                panel_signature=panel_bundle['signature'],
                selection_scope=selection_scope,
                opponents=[dict(id=o['id'], style=o.get('style'), sha256=o['sha256'])
                           for o in panel_bundle['config']['opponents']],
                seeds=list(panel_bundle['config']['seeds']),
                starts=list(panel_bundle['config']['starts']),
                fixture_ids=[f['id'] for f in panel_bundle['fixtures']],
            )
            self.event('panel_bound', **self.state['panel'])

    def record_panel_evaluation(self, candidate_sha, panel_bundle, series_by_hash, cache_hits=0, played_new=0):
        self._require_v2()
        if candidate_sha not in self.state['snapshots'] or self.state['snapshots'][candidate_sha].get('admitted') is not True:
            raise ValueError('cannot evaluate an unadmitted snapshot for champion')
        previous = self.state['champion']
        decision = select_champion(previous, candidate_sha, panel_bundle['fixtures'], series_by_hash)
        cs = decision['challenger_summary']
        inc = decision['champion_summary']
        cand_map = {fid: rec['artifact'] for fid, rec in series_by_hash.get(candidate_sha, {}).items() if rec.get('artifact')}
        inc_map = ({fid: rec['artifact'] for fid, rec in series_by_hash.get(previous, {}).items() if rec.get('artifact')}
                   if previous else None)
        record = dict(
            at=utc(),
            panel_id=panel_bundle['config']['id'],
            panel_signature=panel_bundle['signature'],
            candidate=candidate_sha,
            previous_champion=previous,
            champion=decision['champion'],
            promoted=decision['promoted'],
            reason=decision['reason'],
            challenger_points=cs['points'],
            challenger_half_points=cs['half_points'],
            challenger_wins=cs['wins'],
            challenger_draws=cs['draws'],
            challenger_losses=cs['losses'],
            challenger_technical_losses=cs['technical_losses'],
            challenger_played=cs['played'],
            total_fixtures=cs['total'],
            challenger_complete=cs['complete'],
            incumbent_points=inc['points'] if inc else None,
            incumbent_half_points=inc['half_points'] if inc else None,
            challenger_fixtures=cand_map,
            incumbent_fixtures=inc_map,
            cache_hits=cache_hits,
            played_new=played_new,
        )
        self.state['champion'] = decision['champion']
        self.state['champion_history'].append(record)
        event_name = 'champion_updated' if decision['promoted'] else 'panel_evaluated'
        self.event(event_name, **record, working_candidate=self.state['working_candidate'], v0=self.state['v0'])
        return record
