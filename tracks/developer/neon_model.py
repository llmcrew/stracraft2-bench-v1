"""Antigravity print-mode entrant, driven from an Orca terminal outside the judge workspace."""
import json
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .pi_session import SYSTEM

MODEL = 'gemini-4-neon-high'
HYDROGEN = 'gemini-4-hydrogen-high'
AGENT = 'sc2-author'
DENY = 'echo {"decision":"deny","reason":"No tools in SC2 league"}'


class QuotaExhausted(Exception):
    def __init__(self, reset=None):
        self.reset = reset
        super().__init__(f'Gemini quota exhausted; reset: {reset or "unknown"}')


def quota_reset(usage):
    buckets = next(g['buckets'] for g in usage['groups'] if g['name'] == 'Gemini Models')
    return max((datetime.fromisoformat(b['reset_time']) for b in buckets
                if b['remaining_fraction'] == 0), default=None)


def public_result(events, exit_code, model=MODEL):
    inits = [e['init'] for e in events if e.get('event') == 'init']
    results = [e['result'] for e in events if e.get('event') == 'result']
    if len(inits) != 1 or (inits[0].get('agent'), inits[0].get('model')) != (AGENT, model):
        raise RuntimeError('Antigravity did not confirm the requested agent and model')
    if any(e['step_update']['step_type'] not in ('user_input', 'agent_response')
           for e in events if e.get('event') == 'step_update'):
        raise RuntimeError('unexpected tool or extra agent step in Antigravity turn')
    if exit_code or len(results) != 1 or results[0].get('status') != 'SUCCESS' or results[0].get('finished_reason'):
        result = results[-1] if results else {}
        raise RuntimeError(f'Antigravity turn failed: exit={exit_code}, status={result.get("status")}, '
                           f'finished_reason={result.get("finished_reason")}')
    return results[0]


class AntigravityModel:
    def __init__(self, ledger, entry, budget, *, api_key=None):
        self.model = entry['model'].removeprefix('antigravity/')
        if (self.model not in (MODEL, HYDROGEN) or entry['model'] != 'antigravity/' + self.model
                or entry['thinking'] != 'high' or budget is not None or api_key is not None):
            raise ValueError('expected a signed-in Antigravity High entrant')
        self.ledger, self.entry = ledger, entry
        self.exe = shutil.which('agy')
        if not self.exe:
            raise RuntimeError('Antigravity CLI agy not installed')
        self.visible = ledger.root / 'visible'
        self.visible.mkdir(exist_ok=True)

    def ask(self, phase, prompt, *, fresh=False):
        if not fresh:
            raise ValueError('Antigravity campaign requires independent turns')
        with tempfile.TemporaryDirectory(prefix='sc2-agy-') as folder:
            work = Path(folder)
            agents = work / '.agents' / 'agents'
            agents.mkdir(parents=True)
            (agents / (AGENT+'.md')).write_text('---\nname: sc2-author\ndescription: SC2 tournament entrant\n'
                'mainAgent: true\nsubagent: false\ntools: []\nenable_mcp_tools: false\n---\n' + SYSTEM + '\n', encoding='utf-8')
            gate = {'event':'PreToolUse', 'matcher':'*', 'type':'command', 'command':DENY}
            (agents.parent/'hooks.json').write_text(json.dumps({'sc2-no-tools': {'PreToolUse': [
                {'matcher':'*','hooks':[{'type':'command','command':DENY}]}]}}), encoding='utf-8')
            args = [self.exe, '--settings', json.dumps({'trustedWorkspaces':[folder]}), '--agent', AGENT,
                    '--model', self.model, '--effort', 'high', '--sandbox']
            def inspect(command):
                p = subprocess.run([*args, '--output-format', 'json', '-p', command], check=True,
                                   stdin=subprocess.DEVNULL, timeout=30, cwd=folder, capture_output=True, encoding='utf-8')
                return json.loads(p.stdout)['command']['data']
            selected = inspect('/model')
            hooks = inspect('/hooks')['hooks']
            if (selected.get('id'), selected.get('effort')) != (self.model, 'high') or not any(
                    h['name'] == 'sc2-no-tools' and h['enabled'] and gate in h['actions'] and
                    Path(h['source']) == agents.parent/'hooks.json' for h in hooks):
                raise RuntimeError('Antigravity model, effort, or no-tools hook preflight failed')
            reset = quota_reset(inspect('/usage'))
            if reset is not None:
                raise QuotaExhausted(reset)
            n = self.ledger.state['usage']['requests'] + 1
            request = self.visible/f'{n:03d}-{phase}.prompt.txt'
            answer = self.visible/f'{n:03d}-{phase}.answer.txt'
            request.write_text(prompt, encoding='utf-8')
            self.ledger.request(phase, request.relative_to(self.ledger.root).as_posix(), self.entry,
                                ['agy','--agent',AGENT,'--model',self.model,'--effort','high','--sandbox','--input-format','stream-json'])
            cli_log = work / 'transport.log'
            try:
                proc = subprocess.run([*args, '--log-file', str(cli_log), '--disable-slash-commands','--input-format','stream-json',
                    '--output-format','stream-json','--print-timeout','20m','-p',''],
                    input=json.dumps({'event':'user','message':{'content':prompt}})+'\n',
                    timeout=1230, cwd=folder, capture_output=True, encoding='utf-8')
                result = public_result([json.loads(line) for line in proc.stdout.splitlines() if line.strip()], proc.returncode, self.model)
            except (ValueError, KeyError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                diagnostic = cli_log.read_text(encoding='utf-8', errors='replace') if cli_log.is_file() else ''
                quota = re.search(r'transport error \(ResourceExhausted, HTTP 429\)[^\n]*', diagnostic)
                if quota:
                    self.ledger.event('model_response', phase=phase, request=n, stop_reason='quota_exhausted', tokens=None, cost=None)
                    delay = re.search(r'Resets in (?:(\d+)h)?(?:(\d+)m)?(\d+)s\b', quota[0])
                    reset = (datetime.now(timezone.utc) + timedelta(seconds=sum(int(n or 0)*s for n, s in
                             zip(delay.groups(), (3600, 60, 1))) + 1)) if delay else quota_reset(inspect('/usage'))
                    raise QuotaExhausted(reset) from exc
                self.ledger.event('model_response', phase=phase, request=n, stop_reason='error', error=str(exc)[:300], tokens=None, cost=None)
                raise RuntimeError('Antigravity did not produce a verified response: '+str(exc)[:300]) from exc
            text = result['response']
            answer.write_text(text, encoding='utf-8')
            self.ledger.event('model_response', phase=phase, request=n, session_id=result['conversation_id'],
                model=selected['id'], effort=selected['effort'], response=answer.relative_to(self.ledger.root).as_posix(),
                tokens=result.get('usage', {}).get('total_tokens'), cost=None, stop_reason='completed')
            output = json.loads(re.sub(r'\A```(?:json)?\s*|\s*```\Z', '', text.strip()))
            if not isinstance(output, dict):
                raise ValueError('Antigravity answer is not a JSON object')
            return output
