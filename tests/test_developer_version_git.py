import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tracks.developer.version_git import GitHistory, REPOSITORY, snapshot_files, write_immutable


def snapshot(root, code, parent=None, patch=None):
    sha = hashlib.sha256(code).hexdigest()
    folder = root / 'snapshots' / sha
    folder.mkdir(parents=True)
    (folder / 'bot.py').write_bytes(code)
    (folder / 'change.diff').write_bytes(patch if patch is not None else b'persisted diff\r\n' + sha.encode())
    return sha, dict(parent=parent, path=f'snapshots/{sha}/bot.py', diff=f'snapshots/{sha}/change.diff')


class VersionGit(unittest.TestCase):
    def test_empty_entrant_has_an_idempotent_repository_before_first_response(self):
        with tempfile.TemporaryDirectory() as directory:
            history = GitHistory(directory)
            self.assertEqual(history.sync(dict(snapshots={})), {})
            self.assertTrue((history.path / 'HEAD').is_file())
            self.assertEqual(history.sync(dict(snapshots={}), verify=True), {})

    def test_exact_bytes_rollback_parent_allowlist_and_idempotent_v1_v2_backfill(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a, sa = snapshot(root, b'print("first")\r\n')
            b, sb = snapshot(root, b'print("second")\n', a)
            c, sc = snapshot(root, b'print("rollback branch")\n', a)
            (root / 'auth.json').write_text('secret', encoding='utf-8')
            (root / 'match.SC2Replay').write_bytes(b'not for Git')
            state_path = root / 'developer-state.json'
            state = dict(protocol_version=1, snapshots={c: sc, b: sb, a: sa}, frozen=b)
            state_path.write_text(json.dumps(state), encoding='utf-8')
            before = {p: (p.read_bytes(), p.stat().st_mtime_ns)
                      for p in root.rglob('*') if p.is_file()}
            history = GitHistory(root)
            commits = history.sync(state)
            self.assertEqual(history.git('rev-parse', commits[c] + '^').strip().decode(), commits[a])
            self.assertEqual(history.git('rev-parse', commits[b] + '^').strip().decode(), commits[a])
            for sha, commit in commits.items():
                self.assertEqual(history.git('ls-tree', '--name-only', commit), b'bot.py\nchange.diff\n')
                self.assertEqual(history.git('show', commit + ':bot.py'), snapshot_files(root, sha)[0])
                self.assertEqual(history.git('show', commit + ':change.diff'), snapshot_files(root, sha)[1])
            refs = history.git('show-ref')
            self.assertEqual(history.sync(state), commits)
            self.assertEqual(history.sync(state, verify=True), commits)
            # Admission, stop, and active/pending state are not retroactively rewritten into commits.
            state.update(protocol_version=2, pending=dict(hash=c), champion=None)
            self.assertEqual(history.sync(state), commits)
            self.assertEqual(history.git('show-ref'), refs)
            for path, evidence in before.items():
                self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), evidence)
            self.assertFalse((root / '.git').exists())

    def test_bad_global_windows_git_configuration_and_inherited_repository_are_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            global_config = root / 'bad.gitconfig'
            global_config.write_text('[invalid configuration', encoding='utf-8')
            a, sa = snapshot(root, b'first\r\n')
            with mock.patch.dict(os.environ, dict(GIT_CONFIG_GLOBAL=str(global_config),
                                                  GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='commit.gpgsign',
                                                  GIT_CONFIG_VALUE_0='true', GIT_DIR=str(root / 'wrong.git'),
                                                  GIT_WORK_TREE=str(root / 'workspace'),
                                                  GIT_OBJECT_DIRECTORY=str(root / 'wrong-objects'),
                                                  GIT_DEFAULT_HASH='sha256', GIT_AUTHOR_NAME='Wrong')):
                history = GitHistory(root)
                commits = history.sync(dict(snapshots={a: sa}))
                self.assertEqual(history.git('show', commits[a] + ':bot.py'), b'first\r\n')
                self.assertEqual(len(commits[a]), 40)
            self.assertFalse((root / 'wrong.git').exists())
            self.assertFalse((root / 'wrong-objects').exists())

    def test_crash_before_ref_publication_recovers_without_rewriting_commits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a, sa = snapshot(root, b'first\n')
            b, sb = snapshot(root, b'second\n', a)
            history = GitHistory(root)
            original = history.git
            interrupted = False

            def crash(*args, **kwargs):
                nonlocal interrupted
                if args[:2] == ('update-ref', history.ref(b)) and not interrupted:
                    interrupted = True
                    raise RuntimeError('interrupted before ref publication')
                return original(*args, **kwargs)

            state = dict(snapshots={a: sa, b: sb})
            with mock.patch.object(history, 'git', side_effect=crash):
                with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                    history.sync(state)
            parent_before = history.git('rev-parse', history.ref(a))
            commits = history.sync(state)
            self.assertEqual(parent_before.strip().decode(), commits[a])
            self.assertEqual(history.sync(state, verify=True), commits)

    def test_tampered_source_diff_parent_and_missing_parent_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a, sa = snapshot(root, b'first\n')
            b, sb = snapshot(root, b'second\n', a)
            state = dict(snapshots={a: sa, b: sb})
            history = GitHistory(root)
            history.sync(state)
            source = root / sa['path']
            source.write_bytes(b'corrupted')
            with self.assertRaisesRegex(ValueError, 'snapshot verification failed'):
                history.sync(state)
            source.write_bytes(b'first\n')
            patch = root / sb['diff']
            original_patch = patch.read_bytes()
            patch.write_bytes(b'changed evidence')
            with self.assertRaisesRegex(ValueError, 'Git evidence mismatch'):
                history.sync(state, verify=True)
            with self.assertRaisesRegex(ValueError, 'conflicts with immutable evidence'):
                history.sync(state)
            patch.write_bytes(original_patch)
            sb['parent'] = None
            with self.assertRaisesRegex(ValueError, 'Git parent mismatch'):
                history.sync(state, verify=True)
            sb['parent'] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'parent snapshot missing'):
                history.sync(state)
            sb['parent'] = b
            with self.assertRaisesRegex(ValueError, 'cycle'):
                history.sync(state)

    def test_partial_evidence_is_not_published_and_existing_evidence_is_immutable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'bot.py'
            with mock.patch('tracks.developer.version_git.os.replace', side_effect=OSError('interrupted')):
                with self.assertRaisesRegex(OSError, 'interrupted'):
                    write_immutable(path, b'complete')
            self.assertFalse(path.exists())
            self.assertEqual(list(root.iterdir()), [])
            write_immutable(path, b'complete')
            before = path.stat().st_mtime_ns
            write_immutable(path, b'complete')
            self.assertEqual(path.stat().st_mtime_ns, before)
            with self.assertRaisesRegex(ValueError, 'conflicts'):
                write_immutable(path, b'different')
            self.assertEqual(path.read_bytes(), b'complete')

    def test_subset_audit_retains_git_ancestors_without_source_workspace(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, target = root / 'source', root / 'audit'
            a, sa = snapshot(source, b'first\n')
            b, sb = snapshot(source, b'second\n', a)
            history = GitHistory(target)
            commits = history.sync(dict(snapshots={a: sa, b: sb}), evidence_root=source)
            snapshot(target, b'second\n', a)
            state = dict(mode='offline_snapshot_audit', snapshots={b: sb})
            self.assertEqual(history.sync(state, verify=True), commits)
            self.assertFalse((source / REPOSITORY).exists())

    def test_ledger_snapshot_publication_recovers_before_state_save(self):
        from tracks.developer.ledger import Ledger

        with tempfile.TemporaryDirectory() as directory:
            code = b'class BotAI: pass\n'
            ledger = Ledger(directory)
            with mock.patch.object(ledger, 'begin', side_effect=RuntimeError('before state save')):
                with self.assertRaisesRegex(RuntimeError, 'before state save'):
                    ledger.submit(code, kind='initial')
            history = GitHistory(directory)
            refs = history.git('show-ref')
            resumed = Ledger(directory)
            reservation = resumed.submit(code, kind='initial')
            self.assertEqual(reservation['hash'], hashlib.sha256(code).hexdigest())
            self.assertEqual(history.git('show-ref'), refs)
            self.assertEqual(len(history.sync(resumed.state, verify=True)), 1)

    def test_recursive_cli_backfill_keeps_historical_state_and_handles_pending_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            states = []
            for name, version in (('historical', 1), ('active-kimi', 2)):
                entrant = root / name
                sha, record = snapshot(entrant, name.encode() + b'\n')
                path = entrant / 'developer-state.json'
                path.write_text(json.dumps(dict(protocol_version=version, snapshots={sha: record},
                                                pending=dict(hash=sha), stop=None)), encoding='utf-8')
                states.append((path, path.read_bytes(), path.stat().st_mtime_ns))
            command = [sys.executable, '-m', 'tracks.developer.version_git']
            for action in ('backfill', 'backfill', 'verify'):
                result = subprocess.run(command + [action, str(root), '--recursive'], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(len(result.stdout.splitlines()), 2)
            for path, data, mtime in states:
                self.assertEqual(path.read_bytes(), data)
                self.assertEqual(path.stat().st_mtime_ns, mtime)


    def test_offline_audit_copies_persisted_diff_and_does_not_rewrite_source(self):
        from tracks.developer.pilot import audit_snapshots

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, target = root / 'source', root / 'audit'
            a, sa = snapshot(source, b'first\n')
            b, sb = snapshot(source, b'second\n', a, patch=b'original persisted diff\r\n')
            state_path = source / 'developer-state.json'
            state_path.write_text(json.dumps(dict(protocol_version=1, snapshots={a: sa, b: sb},
                                                 matches=[], events=[])), encoding='utf-8')
            before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in source.rglob('*') if p.is_file()}
            state = audit_snapshots(target, source, snapshot_hashes=[b])
            self.assertEqual(set(state['snapshots']), {b})
            self.assertEqual((target / sb['diff']).read_bytes(), b'original persisted diff\r\n')
            self.assertEqual(len(GitHistory(target).sync(state, verify=True)), 2)
            self.assertEqual(audit_snapshots(target, source, snapshot_hashes=[b]), state)
            for path, evidence in before.items():
                self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), evidence)
            self.assertFalse((source / REPOSITORY).exists())


if __name__ == '__main__':
    unittest.main()
