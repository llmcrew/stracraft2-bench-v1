"""Local, evidence-only Git history; never stages files from the project workspace."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


REPOSITORY = 'version-history.git'
HASH = re.compile(r'[0-9a-f]{64}')


def snapshot_files(root, sha):
    if not isinstance(sha, str) or not HASH.fullmatch(sha):
        raise ValueError(f'invalid snapshot hash: {sha!r}')
    root = Path(root).resolve()
    folder = root / 'snapshots' / sha
    paths = [folder / 'bot.py', folder / 'change.diff']
    for path in paths:
        if not path.resolve().is_relative_to(root):
            raise ValueError(f'snapshot escapes entrant directory: {path}')
    code, patch = (path.read_bytes() for path in paths)
    if hashlib.sha256(code).hexdigest() != sha:
        raise ValueError(f'snapshot verification failed: {sha}')
    return code, patch


def write_immutable(path, data):
    """Caller holds the run lock; publish complete evidence or reject a conflict."""
    path = Path(path)
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f'persisted snapshot conflicts with evidence: {path}')
        return
    fd, temporary = tempfile.mkstemp(prefix='.snapshot-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class GitHistory:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.path = self.root / REPOSITORY
        if self.path.is_symlink() or self.path.resolve() != self.path:
            raise ValueError('Git history must be local to the entrant directory')
        # Ignore inherited Git paths, identities, signing, templates, and global Windows settings.
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        self.env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_TERMINAL_PROMPT='0', GIT_NO_REPLACE_OBJECTS='1',
                        GIT_AUTHOR_NAME='Developer referee', GIT_AUTHOR_EMAIL='referee@localhost',
                        GIT_COMMITTER_NAME='Developer referee', GIT_COMMITTER_EMAIL='referee@localhost',
                        GIT_AUTHOR_DATE='946684800 +0000', GIT_COMMITTER_DATE='946684800 +0000')

    def git(self, *args, data=None):
        result = subprocess.run(
            ['git', '-c', 'core.autocrlf=false', '-c', 'core.hooksPath=' + os.devnull,
             '-c', 'commit.gpgsign=false', '-c', 'gc.auto=0', '--git-dir=' + str(self.path), *args],
            cwd=self.root, env=self.env, input=data, capture_output=True)
        if result.returncode:
            raise RuntimeError(f'Git {args[0]} failed: {result.stderr.decode("utf-8", errors="replace").strip()}')
        return result.stdout

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        if not (self.path / 'HEAD').exists():
            self.git('init', '--bare', '--object-format=sha1', '--template=', str(self.path))
        self.check_repository()

    def check_repository(self):
        if self.git('rev-parse', '--is-bare-repository').strip() != b'true':
            raise ValueError('version history is not a bare repository')
        if (self.path / 'objects' / 'info' / 'alternates').exists():
            raise ValueError('version history must not borrow objects from another repository')

    @staticmethod
    def ref(sha):
        if not isinstance(sha, str) or not HASH.fullmatch(sha):
            raise ValueError(f'invalid snapshot hash: {sha!r}')
        return 'refs/snapshots/' + sha

    def record(self, sha, parent, code, patch, parent_commit=None, verify=False):
        """CAS-publish a deterministic commit, or compare it without changing any refs."""
        ref = self.ref(sha)
        if hashlib.sha256(code).hexdigest() != sha:
            raise ValueError(f'snapshot verification failed: {sha}')
        if parent is not None:
            self.ref(parent)
            if parent_commit is None:
                raise ValueError(f'missing Git parent for {sha}: {parent}')
        elif parent_commit is not None:
            raise ValueError('root snapshot cannot have a Git parent')
        if verify:
            commit = self.git('rev-parse', '--verify', ref).decode('ascii').strip()
            actual = self.git('cat-file', 'commit', commit)
            header, message = actual.split(b'\n\n', 1)
            parents = [line[7:].decode('ascii') for line in header.splitlines() if line.startswith(b'parent ')]
            if parents != ([parent_commit] if parent_commit else []):
                raise ValueError(f'Git parent mismatch: {sha}')
            if message != self.message(sha, parent):
                raise ValueError(f'Git snapshot identity mismatch: {sha}')
            if self.git('ls-tree', '--name-only', commit).splitlines() != [b'bot.py', b'change.diff']:
                raise ValueError(f'unexpected files in Git snapshot: {sha}')
            for name, expected in (('bot.py', code), ('change.diff', patch)):
                if self.git('show', f'{commit}:{name}') != expected:
                    raise ValueError(f'Git evidence mismatch: {sha}/{name}')
            return commit
        blobs = [self.git('hash-object', '-w', '--no-filters', '--stdin', data=value).strip()
                 for value in (code, patch)]
        tree = self.git('mktree', data=b''.join(b'100644 blob ' + blob + b'\t' + name + b'\n'
                                              for blob, name in zip(blobs, (b'bot.py', b'change.diff')))).strip()
        args = ['commit-tree', tree.decode('ascii')]
        if parent_commit:
            args += ['-p', parent_commit]
        commit = self.git(*args, data=self.message(sha, parent)).decode('ascii').strip()
        existing = self.git('for-each-ref', '--format=%(objectname)', ref).decode('ascii').strip()
        if existing and existing != commit:
            raise ValueError(f'Git history conflicts with immutable evidence: {sha}')
        if not existing:
            self.git('update-ref', ref, commit, '0' * 40)
        return commit

    @staticmethod
    def message(sha, parent):
        return f'Developer snapshot {sha}\n\nsource-sha256: {sha}\nparent-sha256: {parent or "none"}\n'.encode('ascii')

    def ancestor(self, sha, visiting):
        """Validate ancestry retained only in Git by a subset offline audit."""
        ref = self.ref(sha)
        if sha in visiting:
            raise ValueError(f'snapshot parent cycle: {sha}')
        visiting.add(sha)
        commit = self.git('rev-parse', '--verify', ref).decode('ascii').strip()
        message = self.git('cat-file', 'commit', commit).partition(b'\n\n')[2]
        match = re.search(rb'\nparent-sha256: (none|[0-9a-f]{64})\n$', message)
        if not match:
            raise ValueError(f'Git snapshot identity mismatch: {sha}')
        parent = match[1].decode('ascii')
        parent = None if parent == 'none' else parent
        parent_commit = self.ancestor(parent, visiting) if parent else None
        code = self.git('show', f'{commit}:bot.py')
        patch = self.git('show', f'{commit}:change.diff')
        self.record(sha, parent, code, patch, parent_commit=parent_commit, verify=True)
        visiting.remove(sha)
        return commit

    def sync(self, state, evidence_root=None, verify=False):
        """Topologically import all declared snapshots, including failed and pending versions."""
        snapshots = state['snapshots']
        evidence_root = self.root if evidence_root is None else Path(evidence_root)
        # Read and validate all evidence before creating a repository or publishing any refs.
        files = {sha: snapshot_files(evidence_root, sha) for sha in snapshots}
        ordered, visiting, visited, ancestors = [], set(), set(), {}

        def visit(sha):
            self.ref(sha)
            if sha in visiting:
                raise ValueError(f'snapshot parent cycle: {sha}')
            if sha in visited:
                return
            if sha not in snapshots:
                if state.get('mode') != 'offline_snapshot_audit':
                    raise ValueError(f'parent snapshot missing from ledger: {sha}')
                ancestors[sha] = self.ancestor(sha, set())
                visited.add(sha)
                return
            visiting.add(sha)
            parent = snapshots[sha].get('parent')
            if parent is not None:
                visit(parent)
            visiting.remove(sha)
            visited.add(sha)
            ordered.append(sha)

        for sha in snapshots:
            visit(sha)
        if verify:
            if not (self.path / 'HEAD').is_file():
                raise ValueError(f'Git history missing: {self.path}')
            self.check_repository()
        else:
            self.initialize()
        commits = dict(ancestors)
        for sha in ordered:
            parent = snapshots[sha].get('parent')
            commits[sha] = self.record(sha, parent, *files[sha], parent_commit=commits.get(parent), verify=verify)
        return commits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('backfill', 'verify'))
    parser.add_argument('roots', nargs='+', type=Path, help='entrant directories, or search roots with --recursive')
    parser.add_argument('--recursive', action='store_true', help='find developer-state.json beneath each root')
    args = parser.parse_args()
    # Reuse the live writer lock; an active development cannot be backfilled concurrently.
    from .ledger import exclusive

    states = set()
    for root in args.roots:
        states.update(root.rglob('developer-state.json') if args.recursive else [root / 'developer-state.json'])
    if not states:
        parser.error('no developer-state.json found')
    failures = 0
    for path in sorted(states):
        try:
            with exclusive(path.parent):
                state = json.loads(path.read_text(encoding='utf-8'))
                history = GitHistory(path.parent)
                if (args.command == 'backfill' and state.get('mode') == 'offline_snapshot_audit'
                        and not (history.path / 'HEAD').exists()):
                    source = Path(state['source_run'])
                    if source.resolve() == path.parent.resolve():
                        raise ValueError('offline audit source must be a different entrant directory')
                    source_state = json.loads((source / 'developer-state.json').read_text(encoding='utf-8'))
                    history.sync(source_state, evidence_root=source)
                commits = history.sync(state, verify=args.command == 'verify')
            print(json.dumps(dict(run=str(path.parent), repository=str(path.parent / REPOSITORY),
                                  command=args.command, commits=commits)))
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            failures += 1
            print(json.dumps(dict(run=str(path.parent), error=str(exc))))
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
