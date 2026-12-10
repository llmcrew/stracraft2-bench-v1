"""Train the AnyModel trio or its independent Cloud.ru challenger (--gigachat)."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from getpass import getpass
import json
import os
import re
import subprocess
import sys
import time

from arena.league import canonical
from arena.oss_roster import qualification
from arena.runner import ROOT, digest, save, settings, utc
from .bo3 import check_stop, series
from .campaign import ROOT_RUN as BASE, load, run_author, training_rules
from .ledger import exclusive
from .neon_campaign import shared_lane
from .neon_finals import nominee
from .pi_session import SYSTEM
from .training_opponents import catalog
from .version_git import write_immutable

RUN = ROOT/'runs/developer-anymodel-three'
URL = 'https://anymodel.org/v1/chat/completions'
MODELS = {'cc/claude-opus-5-5':'high', 'cc/claude-sonnet-5-5':'high', 'gcli/grok-4.7':'high'}
GIGA_MODEL = 'GigaChat/GigaChat-4-708B-A41'
GIGA_URL = 'https://foundation-models.api.cloud.ru/v1/chat/completions'
GIGA_VERSION = 'GigaChat-4-708B-A41B:4.0.17.11'
GIGA_OPTIONS = dict(max_tokens=8192, temperature=0.5, presence_penalty=0, top_p=0.95)
GIGA_RUN = ROOT/'runs/developer-gigachat-8192'
SBER_MODEL = 'GigaChat-4-708B-A41B'
SBER_OPTIONS = dict(GIGA_OPTIONS, max_tokens=16384)
GIGA_GENERATION = {GIGA_MODEL:GIGA_OPTIONS, SBER_MODEL:SBER_OPTIONS}
SBER_RUN = ROOT/f"runs/developer-gigachat-sber-{SBER_OPTIONS['max_tokens']}"
GIGA_URLS = {GIGA_MODEL:GIGA_URL, SBER_MODEL:'https://gigachat.sberdevices.ru/v1/chat/completions'}


class ProviderError(Exception):
    """A provider failure is not an author's decision to retain a bot."""


class RetryableProviderError(ProviderError):
    """No complete decision received; retry the same slot after a delay."""


def complete(key, model, effort, prompt):
    if not re.fullmatch(r'[A-Za-z0-9._-]+', key):
        raise ValueError('invalid bearer token format')
    giga = model in GIGA_URLS
    url = GIGA_URLS.get(model, URL)
    options = GIGA_GENERATION[model] if giga else dict(reasoning_effort=effort, stream=True, stream_options={'include_usage':True})
    body = json.dumps(dict(model=model, **options, messages=[dict(role='system', content=SYSTEM),
                      dict(role='user', content=prompt)]), separators=(',', ':'))
    # Keep both the credential and the long prompt out of process arguments on Windows.
    config = f'url = "{url}"\nheader = "Authorization: Bearer {key}"\nheader = "Content-Type: application/json"\ndata-binary = {json.dumps(body)}\n'
    try:
        run = subprocess.run(['curl.exe','--disable','-sS','--connect-timeout','15','--max-time','1200',
                              '-w','\n%{http_code}','-K','-'], input=config.encode(), capture_output=True, timeout=1230)
    except subprocess.TimeoutExpired:
        raise RetryableProviderError('curl process timed out; no decision received') from None
    data, _, http = run.stdout.rpartition(b'\n')
    if run.returncode or http != b'200':
        temporary = http in (b'408', b'429') or http.startswith(b'5') or (
            http in (b'000', b'200') and run.returncode in (6, 7, 16, 18, 28, 52, 55, 56, 92))
        error = RetryableProviderError if temporary else ProviderError
        raise error(f'curl {run.returncode}; HTTP {http.decode("ascii", "replace")[:3]}')
    if giga:
        try:
            result = json.loads(data)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RetryableProviderError('incomplete GigaChat JSON envelope') from None
        if result.get('model') != GIGA_VERSION or len(result.get('choices', [])) != 1:
            raise ProviderError('unexpected GigaChat version or choice count; refusing substitution')
        choice = result['choices'][0]
        msg = choice.get('message') or {}
        if choice.get('finish_reason') != 'stop' or msg.get('tool_calls') or not isinstance(msg.get('content'), str):
            raise ValueError(f'incomplete GigaChat decision: {choice.get("finish_reason")}')
        return result['model'], msg['content'], result.get('usage') or {}
    return read_stream(data, model)


def read_stream(data, model):
    parts, usage, actual, finish = [], {}, None, None
    done = False
    for line in data.splitlines():
        if not line.startswith(b'data:'):
            continue
        payload = line[5:].strip()
        if payload == b'[DONE]':
            done = True
            if actual and finish == 'stop' and parts:
                return actual, ''.join(parts), usage
            break
        try:
            chunk = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RetryableProviderError('malformed SSE frame; no decision received') from None
        if not isinstance(chunk, dict):
            raise ProviderError('unexpected SSE frame type')
        if chunk.get('error'):
            err = chunk['error']
            code = str(err.get('code') or err.get('type') or '') if isinstance(err, dict) else ''
            transient = code.lower() in {'408','429','500','502','503','504','server_error','rate_limit_error',
                                         'overloaded_error','service_unavailable','upstream_timeout'}
            error = RetryableProviderError if transient else ProviderError
            raise error(f'upstream SSE error: {code if re.fullmatch("[A-Za-z0-9_-]{1,48}", code) else "unspecified"}')
        if chunk.get('model') not in (model, model.removeprefix('cc/')):
            raise ProviderError('unexpected upstream model')
        actual = chunk['model']
        usage = chunk.get('usage') or usage
        for choice in chunk.get('choices', []):
            delta = choice.get('delta') or {}
            if choice.get('index', 0) != 0 or delta.get('tool_calls'):
                raise ProviderError('unexpected choice or tool call')
            if content := delta.get('content'):
                if not isinstance(content, str):
                    raise ProviderError('unexpected SSE content type')
                parts.append(content)
            finish = choice.get('finish_reason') or finish
    detail = f'bytes={len(data)}, public_chars={sum(map(len, parts))}, done={done}, finish={finish!r}'
    if done and finish in ('length', 'content_filter'):
        raise ValueError(f'provider ended generation: {detail}')
    raise RetryableProviderError(f'incomplete SSE response: {detail}')


class AnyModel:
    def __init__(self, ledger, entry, budget, *, api_key=None):
        allowed = {**MODELS, **dict.fromkeys(GIGA_URLS, 'high')}
        if entry['model'] not in allowed or allowed[entry['model']] != entry['thinking'] or not api_key:
            raise ProviderError('missing key or invalid entrant')
        self.ledger, self.entry, self.key = ledger, entry, api_key

    def ask(self, phase, prompt, *, fresh=False):
        if not fresh:
            raise ValueError('campaign requires an independent turn')
        ledger = self.ledger
        visible = ledger.root/'visible'
        visible.mkdir(exist_ok=True)
        delay = 30
        while True:
            check_stop(BASE, ledger.root.parent)
            if ledger.left()['requests'] <= 0:
                raise ProviderError('request ledger exhausted; no further paid call')
            n = ledger.state['usage']['requests'] + 1
            prefix = f'{n:03d}-{phase}'
            request, answer = visible/(prefix+'.prompt.txt'), visible/(prefix+'.answer.txt')
            request.write_text(prompt, encoding='utf-8')
            url = GIGA_URLS.get(self.entry['model'], URL)
            ledger.request(phase, request.relative_to(ledger.root).as_posix(), self.entry, ['POST', url])
            try:
                actual, text, usage = complete(self.key, self.entry['model'], self.entry['thinking'], prompt)
                break
            except ProviderError as exc:
                retry = isinstance(exc, RetryableProviderError)
                ledger.event('model_response', request=n, phase=phase, stop_reason='provider_error',
                             error=str(exc), retry_seconds=delay if retry else None)
                if not retry:
                    raise
                print(f'API RETRY {self.entry["model"]} {phase} in {delay}s: {exc}', flush=True)
                time.sleep(delay)
                delay = min(600, delay * 2)
            except ValueError as exc:
                ledger.event('model_response', request=n, phase=phase, stop_reason='invalid_answer', error=str(exc))
                raise
        answer.write_text(text, encoding='utf-8')
        ledger.event('model_response', request=n, phase=phase, stop_reason='completed', model=actual,
                     reasoning_effort=self.entry['thinking'], response=answer.relative_to(ledger.root).as_posix(),
                     tokens=usage.get('total_tokens'), cost=usage.get('cost'))
        value = json.loads(re.sub(r'\A```(?:json)?\s*|\s*```\Z', '', text.strip()))
        if not isinstance(value, dict):
            raise ValueError('answer is not a JSON object')
        return value


def play_bo3(spec, root):
    folder = root/'bo3'
    folder.mkdir(exist_ok=True)
    names = [a['name'] for a in spec['authors']]
    folders = {n:root for n in names}
    cloud = spec.get('cloud_baseline') if root == SBER_RUN else None
    if cloud:
        folders[cloud['name']] = GIGA_RUN
        names = list(folders)
        pairs = [tuple(names)]
    elif root == GIGA_RUN:
        challenger, = names
        trio = load(RUN/'campaign.json')
        if any(trio[k] != spec[k] for k in ('scenario','environment','opponent_sha256','seeds','opponents','games_per_opponent')):
            raise RuntimeError('challenger and trio do not share the frozen fixtures')
        rivals = [a['name'] for a in trio['authors']]
        if [a['model'] for a in trio['authors']] != list(MODELS):
            raise RuntimeError('unexpected original trio')
        folders.update({n:RUN for n in rivals})
        save(root/'supervisor-state.json', dict(status='waiting_for_trio_nominees', at=utc()))
        while not all((RUN/f'entrant-{n}'/'final.json').is_file() for n in rivals):
            check_stop(BASE, RUN, root, folder)
            time.sleep(15)
        pairs = [(n,challenger) if i%2 else (challenger,n) for i,n in enumerate(rivals)]
        names = list(folders)
    else:
        opus, sonnet, grok = names
        pairs = ((opus, sonnet), (sonnet, grok), (grok, opus))
    sources = {n:nominee(folders[n]/f'entrant-{n}', n)[0] for n in names}
    hashes = {n:digest(s) for n,s in sources.items()}
    if cloud and hashes[cloud['name']] != cloud['hash']:
        raise RuntimeError('Cloud.ru baseline changed since training started')
    write_immutable(folder/'roster.json', canonical(dict(authors=names, hashes=hashes, campaign=spec, wins_required=2)))
    board = {}
    def check():
        check_stop(BASE, RUN, root, folder)
    def publish(row):
        board['-vs-'.join(row['players'])] = row
        save(folder/'standings.json', dict(expected=len(pairs), completed=sum(bool(s['winner']) for s in board.values()),
             series_wins={n:sum(s['winner']==n for s in board.values()) for n in names}, series=board))
    with shared_lane(BASE, root):
        save(root/'supervisor-state.json', dict(status='playing_bo3', at=utc()))
        for a,b in pairs:
            publish(series(folder/f'{a}-vs-{b}', a,b,spec,sources,hashes,check,publish))
    if not all(s['winner'] for s in board.values()):
        raise RuntimeError('unresolved BO3; resume to replay unscored games')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    provider = parser.add_mutually_exclusive_group()
    provider.add_argument('--gigachat', action='store_true')
    provider.add_argument('--sber', action='store_true')
    args = parser.parse_args()
    giga = SBER_MODEL if args.sber else GIGA_MODEL if args.gigachat else None
    root = SBER_RUN if args.sber else GIGA_RUN if giga else RUN
    key_name = 'SBER_GIGACHAT_ACCESS_TOKEN' if args.sber else 'API_KEY' if giga else 'ANYMODEL_API_KEY'
    key = os.getenv(key_name)
    for name in ('API_KEY','ANYMODEL_API_KEY','SBER_GIGACHAT_ACCESS_TOKEN'):
        os.environ.pop(name, None)  # Never pass operator credentials to SC2 or bot subprocesses.
    path = ROOT/'.env'
    if not key and path.is_file():
        key = next((v for k,sep,v in (s.partition('=') for s in path.read_text('utf-8').splitlines())
                    if sep and k == key_name), None)
    if not key:
        key = getpass(f'{key_name}: ') if sys.stdin.isatty() else sys.stdin.readline().strip()
    if not key:
        raise SystemExit(f'missing {key_name}')
    with exclusive(root):
        check_stop(BASE,root)
        authors = [dict(name=m.split('/')[-1], model=m, thinking=e) for m,e in
                   ({giga:'high'} if giga else MODELS).items()]
        spec = dict(load(BASE/'campaign.json'), authors=authors, finals='frozen nominees: round robin BO3')
        if giga:
            spec.update(provider_url=GIGA_URLS[giga], provider_model=GIGA_VERSION, generation=GIGA_GENERATION[giga],
                        finals='challenger versus each of the frozen AnyModel trio')
        if args.sber:
            cloud_spec = load(GIGA_RUN/'campaign.json')
            if cloud_spec['generation'] != GIGA_OPTIONS:
                raise RuntimeError('unexpected Cloud.ru generation settings')
            if any(cloud_spec[k] != spec[k] for k in ('provider_model','scenario','environment',
                                                       'opponent_sha256','opponents','games_per_opponent','seeds','development')):
                raise RuntimeError('Sber and Cloud.ru comparison conditions differ')
            cloud_author, = cloud_spec['authors']
            if cloud_author['model'] != GIGA_MODEL or cloud_spec['provider_url'] != GIGA_URL:
                raise RuntimeError('unexpected Cloud.ru comparison baseline')
            name = cloud_author['name']
            _, final = nominee(GIGA_RUN/f'entrant-{name}', name)
            spec.update(finals='direct Sber versus frozen Cloud.ru', cloud_baseline=dict(name=name, hash=final['hash']))
        scenario, env, _, _ = settings()
        if (scenario != spec['scenario'] or env != spec['environment'] or qualification()['qualified'] != spec['opponent_sha256']
                or set(spec['opponents']) - {o['id'] for o in catalog() if o['ready']}):
            raise RuntimeError('frozen training environment or opponents unavailable')
        write_immutable(root/'campaign.json', canonical(spec))
        rules = training_rules()
        def train(author):
            while True:
                check_stop(BASE,root)
                try:
                    run_author(root,author,key,spec,rules,model_factory=AnyModel,lane=lambda:shared_lane(BASE,root))
                    return
                except RuntimeError as exc:
                    if not str(exc).startswith('two arena failures at slot'):
                        raise
                    print('ARENA RETRY',author['name'],str(exc),flush=True)
                    time.sleep(60)
        try:
            save(root/'supervisor-state.json',dict(status='training', at=utc()))
            failures = {}
            with ThreadPoolExecutor(len(authors)) as pool:
                jobs = {pool.submit(train, a):a['name'] for a in authors}
                for job in as_completed(jobs):
                    try:
                        job.result()
                    except Exception as exc:
                        failures[jobs[job]] = f'{type(exc).__name__}: {exc}'
                        save(root/'supervisor-errors.json',dict(at=utc(), authors=failures))
            if failures:
                raise RuntimeError('training incomplete; see supervisor-errors.json')
            play_bo3(spec, root)
            save(root/'supervisor-state.json',dict(status='complete', at=utc()))
        except Exception as exc:
            save(root/'supervisor-state.json',dict(status='paused', at=utc(), error=str(exc)))
            raise


if __name__ == '__main__':
    main()
