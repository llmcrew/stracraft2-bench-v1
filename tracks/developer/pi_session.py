"""Fixed Pi transport. Only visible assistant text crosses into judge artifacts."""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PI_VERSION = '1.5.2'
ISOLATION = ['--no-tools', '--no-extensions', '--no-mcp', '--no-skills', '--no-context-files',
             '--no-prompt-templates', '--no-themes', '--no-approve', '--offline']
SYSTEM = ('Ты участник эксперимента SC2 Developer. Цель — написать автономного Python-бота, побеждающего '
          'в матчах StarCraft II. Отвечай одним JSON-объектом по формату текущего запроса.')


def executable():
    shim = shutil.which('pi.cmd')
    if not shim:
        raise RuntimeError('Pi shim pi.cmd not found')
    base = Path(shim).parent
    argv = [str(base / 'node.exe'), str(base / 'node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js')]
    if not all(Path(p).is_file() for p in argv):
        raise RuntimeError('installed Pi distribution is not the pinned @earendil-works Windows layout')
    installed = subprocess.check_output([*argv, '--version'], encoding='utf-8').strip()
    if installed != PI_VERSION:
        raise RuntimeError(f'Pi version mismatch: expected {PI_VERSION}, got {installed}')
    return argv


def _operator_profile():
    location = os.environ.get('SC2_PI_AUTH_DIR')
    return Path(location).resolve() if location else Path.home() / '.pi/agent'


def profile(root, provider, *, api_key=None):
    agent, work = root / 'agent', root / 'work'
    if not agent.exists():
        agent.mkdir()
        work.mkdir()
        # The operator may supply only the selected provider's credentials/catalog; never sessions/extensions.
        source = _operator_profile()
        for name, field in (('auth.json', None), ('models-store.json', None), ('models.json', 'providers')):
            if not (source / name).is_file():
                continue
            values = json.loads((source / name).read_text(encoding='utf-8'))
            values = values[field] if field else values
            if provider in values:
                subset = {provider: values[provider]}
                if name == 'auth.json' and api_key is not None:
                    subset[provider] = {'type': 'api_key', 'key': api_key}
                (agent / name).write_text(json.dumps({field: subset} if field else subset), encoding='utf-8')
        (agent / 'settings.json').write_text(json.dumps({'retry': {'enabled': False, 'maxRetries': 0},
                                                         'compaction': {'enabled': False}}), encoding='utf-8')
    env = dict(os.environ, PI_CODING_AGENT_DIR=str(agent), PI_OFFLINE='1', PI_TELEMETRY='0')
    for key in ('PI_CODING_AGENT_SESSION_DIR', 'NODE_OPTIONS', 'NODE_PATH'):
        env.pop(key, None)
    return work, env


def _rpc(argv, cwd, env, *commands):
    result = subprocess.run(
        [*argv, *ISOLATION, '--mode', 'rpc', '--no-session'], cwd=cwd, env=env,
        input=''.join(json.dumps({'type': cmd}) + '\n' for cmd in commands),
        encoding='utf-8', errors='replace', capture_output=True, timeout=30,
    )
    observed = {}
    for line in result.stdout.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and value.get('type') == 'response' and value.get('success'):
            observed[value['command']] = value['data']
    if result.returncode or not all(cmd in observed for cmd in commands):
        raise RuntimeError('Pi did not return the requested offline catalog/session data')
    return observed


def supported_efforts(model):
    # Pi 1.5.2 getSupportedThinkingLevels: null disables; extended levels require an explicit mapping.
    if not model.get('reasoning'):
        return ['off']
    mapping = model.get('thinkingLevelMap') or {}
    levels = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
    return [level for level in levels if (level in mapping and mapping[level] is not None)
            or (level not in mapping and level not in ('xhigh', 'max'))]


def available_models():
    env = dict(os.environ, PI_CODING_AGENT_DIR=str(_operator_profile()), PI_OFFLINE='1', PI_TELEMETRY='0')
    with tempfile.TemporaryDirectory(prefix='sc2-pi-catalog-') as work:
        data = _rpc(executable(), work, env, 'get_available_models')
    return sorted(({'model': f"{m['provider']}/{m['id']}", 'efforts': supported_efforts(m)}
                   for m in data['get_available_models']['models'] if m.get('type', 'chat') == 'chat'),
                  key=lambda m: m['model'])


def readiness(entry, argv, cwd, env):
    def pi(*args, input=None):
        return subprocess.run([*argv, *args], cwd=cwd, env=env, encoding='utf-8', errors='replace',
                              input=input, capture_output=True, timeout=30)
    auth = pi('auth', 'check', '--model', entry['model'], '--json', '--no-refresh')
    try:
        status = json.loads(auth.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f'Pi readiness did not return JSON (exit {auth.returncode})') from None
    observed = _rpc(argv, cwd, env, 'get_available_models', 'get_commands', 'get_messages')
    exact = next((m for m in observed['get_available_models']['models']
                  if f"{m['provider']}/{m['id']}" == entry['model']), None)
    thinking_ok = exact is not None and entry['thinking'] in supported_efforts(exact)
    clean = observed['get_commands'] == {'commands': []} and observed['get_messages'] == {'messages': []}
    return dict(name=entry['name'], model=entry['model'], thinking=entry['thinking'],
                ready=auth.returncode == 0 and status.get('status') == 'ready' and thinking_ok and exact is not None and clean,
                auth_status=status.get('status'), auth_reason=status.get('reason'), exact_model_available=exact is not None,
                model_limits=[exact['contextWindow'], exact['maxTokens']] if exact else None, thinking_supported=thinking_ok,
                empty_rpc_commands_and_context=clean)


def check(entry):
    with tempfile.TemporaryDirectory(prefix='sc2-pi-check-') as temp:
        work, env = profile(Path(temp), entry['model'].split('/', 1)[0])
        return readiness(entry, executable(), work, env)


class PiModel:
    def __init__(self, ledger, entry, budget, *, api_key=None):
        self.ledger, self.entry, self.budget = ledger, entry, budget
        self.argv = executable()
        self.visible = ledger.root / 'visible'
        self.visible.mkdir(exist_ok=True)
        home = Path(tempfile.gettempdir()) / 'sc2-league-pi'
        home.mkdir(exist_ok=True)
        first = next((e for e in ledger.state['events'] if e['event'] == 'session_created'), None)
        if first:
            if first['model'] != entry or first['harness_version'] != PI_VERSION:
                raise RuntimeError('cannot change an entrant or harness when resuming')
            self.private = home / first['session_scope']
            if not self.private.exists():
                raise RuntimeError('private Pi session is missing; refusing to start a replacement under the same run')
        else:
            self.private = Path(tempfile.mkdtemp(prefix='participant-', dir=home))
        self.work, self.env = profile(self.private, entry['model'].split('/', 1)[0], api_key=api_key)
        status = readiness(entry, self.argv, self.work, self.env)
        ledger.event('provider_check', **status)
        if not status['ready']:
            raise RuntimeError(f'Pi model unavailable: {status}')
        if not first:
            (self.private / 'sessions').mkdir()
            ledger.event('session_created', harness='pi', harness_version=PI_VERSION, model=entry,
                         session_scope=self.private.name, tokens=None, cost=None)

    def ask(self, phase, prompt, *, fresh=False):
        responses = [e for e in self.ledger.state['events'] if e['event'] == 'model_response']
        if self.budget is not None and (any(e.get('cost') is None for e in responses) or sum(e['cost'] for e in responses) >= self.budget):
            raise RuntimeError('Pi development spend limit reached or previous spend is unknown')
        if self.ledger.left()['requests'] <= 0:
            raise RuntimeError('model request budget exhausted')
        sessions = self.private / 'sessions'
        files = list(sessions.rglob('*.jsonl'))
        expected_id = next((e['session_id'] for e in reversed(responses) if e.get('session_id')), None)
        if len(files) > 1 or (expected_id and not files):
            raise RuntimeError('private session identity mismatch')
        args = [*ISOLATION, '--model', self.entry['model'], '--models', self.entry['model'], '--thinking', self.entry['thinking'],
                '--mode', 'json', '--print', '--system-prompt', SYSTEM, '--session-dir', str(sessions)]
        if fresh:
            # Campaign turns carry their own observation, source and history within a bounded context.
            if files:
                raise RuntimeError('cannot mix fresh campaign turns with a persistent Pi conversation')
            args[-2:] = ['--no-session']
        elif files:
            with files[0].open(encoding='utf-8') as fp:
                prior = json.loads(fp.readline())
            if prior.get('id') != expected_id:
                raise RuntimeError('private Pi session is not the saved session for this entrant')
            args += ['--session', str(files[0])]
        n = self.ledger.state['usage']['requests'] + 1
        request = self.visible / f'{n:03d}-{phase}.prompt.txt'
        answer = self.visible / f'{n:03d}-{phase}.answer.txt'
        request.write_text(prompt + '\n', encoding='utf-8', newline='\n')
        rel = request.relative_to(self.ledger.root).as_posix()
        safe_args = [a if not a.startswith(str(self.private)) else '<private-session>' for a in args]
        self.ledger.request(phase, rel, self.entry, ['pi', *safe_args, '@' + rel])
        try:
            result = subprocess.run([*self.argv, *args, '@' + str(request.resolve())], cwd=self.work, env=self.env,
                                    input='', encoding='utf-8', errors='replace', capture_output=True, timeout=420)
        except subprocess.TimeoutExpired:
            self.ledger.event('model_response', phase=phase, request=n, exit_code=None, tokens=None, cost=None,
                              error='Pi request timed out')
            raise RuntimeError('Pi request timed out') from None
        records = []
        for line in result.stdout.splitlines():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                records.append(entry)
        assistants = [e['message'] for e in records if e.get('type') == 'message_end'
                      and e.get('message', {}).get('role') == 'assistant']
        actual = assistants[-1] if assistants else {}
        text = '\n'.join(c['text'] for c in actual.get('content', []) if c['type'] == 'text')
        usage = actual.get('usage', {})
        total = usage.get('totalTokens')
        # Zero reported cost can mean the custom provider has no pricing metadata.
        amount = usage.get('cost', {}).get('total') or None
        answer.write_text(text, encoding='utf-8', newline='\n')
        files = list(sessions.rglob('*.jsonl'))
        session_id = None
        if len(files) == 1:
            with files[0].open(encoding='utf-8') as fp:
                session_id = json.loads(fp.readline()).get('id')
        self.ledger.event('model_response', phase=phase, request=n, session_id=session_id, exit_code=result.returncode,
                          response=answer.relative_to(self.ledger.root).as_posix(), tokens=total, cost=amount,
                          stop_reason=actual.get('stopReason'))
        selector = f"{actual.get('provider')}/{actual.get('model')}"
        if (result.returncode or (not fresh and not session_id) or len(assistants) != 1 or selector != self.entry['model']
                or actual.get('stopReason') in ('error', 'aborted', 'length')
                or any(c.get('type') == 'toolCall' for c in actual.get('content', []))):
            raise RuntimeError(f'Pi request incomplete or unexpected: exit={result.returncode}, model={selector}, turns={len(assistants)}')
        output = json.loads(re.sub(r'\A```(?:json)?\s*|\s*```\Z', '', text.strip()))
        if not isinstance(output, dict):
            raise ValueError('Pi answer is not a JSON object')
        return output
