"""Supervise the six-author Developer campaign. Resume from the same run, never a new paid league."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from itertools import combinations
import json
from pathlib import Path
import shutil
from threading import Lock

from sc2.ids.ability_id import AbilityId
from sc2.ids.unit_typeid import UnitTypeId
from arena.runner import ROOT, digest, match, save, settings, utc
from .ledger import Ledger, exclusive
from .league_run import CALIBRATION
from .pi_session import PiModel
from .pilot import check_dry_run, optional_note, play, training_report
from .training_opponents import catalog, opponent_info

from arena.oss_roster import qualification
AUTHORS = [dict(name=model, model=f'{provider}/{model}', thinking=effort, key_alias=alias) for model, provider, effort, alias in (
    ('gemini-4-argon', 'opencode-go', 'high', 'key2'), ('kimi-k3.1-pro', 'opencode-go', 'high', 'key3'),
    ('deepseek-v4.1-flash', 'opencode-go', 'high', 'key3'), ('glm-5.3', 'opencode-go', 'high', 'key2'),
    ('gpt-6.2-sol', 'openai-codex', 'high', None), ('gpt-6.2-astra', 'openai-codex', 'high', None))]
ROOT_RUN = ROOT / 'runs/developer-six-108'
MATCH_LOCK = Lock()  # API calls can overlap; live SC2 and replay capture share a single lane.
HERE = Path(__file__).parent

def training_rules():
    return (HERE/'protocol.md').read_text(encoding='utf-8').split('Цель разработки')[0]+'\n'+'\n'.join(
        label+': '+' '.join(f'{v.name}={v.value}' for v in enum) for label,enum in [('UnitTypeId',UnitTypeId),('AbilityId',AbilityId)])


def load(path):
    return json.loads(path.read_bytes())


def completed(ledger):
    return [m for m in ledger.state['matches'] if m['status'] != 'arena_error']


def prompt(ledger, slot, spec, opponent, rules):
    before = completed(ledger)
    total = len(spec['opponents']) * spec['games_per_opponent']
    text = (f'Ты автор автономного Terran BotAI в StarCraft II. Игра {slot+1}/{total}, карта BelShirVestigeLE; '
            f'соперник {opponent["label"]} ({opponent["race"]}). Цель — результат SC2, уничтожение строений соперника, '
            'не атака пустой стартовой точки. После каждой игры можно менять алгоритм. Последняя сыгранная без технической '
            f'ошибки версия выходит в очный турнир. До {total-1} правок. Очередь по три игры: ' + ', '.join(spec['opponents']) + '.\n'
            + rules + '\nВерни один JSON {"code":"полный bot.py", "note":"кратко что и почему, для зрителя"}. '
            'Стремись к компактному исполнимому коду. Не используй SDK внутри бота.\n')
    if before:
        prev = before[-1]
        report = load(ledger.root / prev['match_id'] / 'participant-report.json')
        # Preserve the full participant report on disk; bound time-series context without dropping the last sample.
        samples = report.get('samples', [])
        if len(samples) > 32:
            report['samples'] = [samples[round(i*(len(samples)-1)/31)] for i in range(32)]
        history = [[m['training_opponent']['id'], m['status'], m['outcome'], m['hash'][:12]] for m in before]
        text += ('Чтобы оставить текущую версию, верни {"keep":true,"note":"почему"}.\nИстория: '
                 + json.dumps(history, ensure_ascii=False) + '\nПоследний отчёт: ' + json.dumps(report, ensure_ascii=False)
                 + '\nТекущий bot.py:\n' + ledger.read(prev['hash']).decode('utf-8'))
    return text


def prepare(ledger, model, slot, spec, opponent, rules):
    pending = ledger.state['pending']
    if not pending:
        prev = ledger.state['matches'][-1] if ledger.state['matches'] else None
        if prev and prev['status'] == 'arena_error':
            pending = ledger.retry()
        else:
            phase = f'game-{slot+1:02d}'
            choice_path = ledger.root / f'{phase}-decision.json'
            if not choice_path.exists():
                attempts = [e for e in ledger.state['events'] if e.get('phase') == phase and e['event'] == 'model_request']
                replies = {e['request']: e.get('stop_reason') for e in ledger.state['events']
                           if e.get('phase') == phase and e['event'] == 'model_response'}
                if any(e['request'] not in replies for e in attempts):
                    raise RuntimeError(f'{phase}: paid request still unaccounted for; refusing duplicate')
                choice = None
                for attempt in range(sum(replies[e['request']] not in ('quota_exhausted', 'provider_error') for e in attempts), 2):
                    try:
                        answer = model.ask(phase, prompt(ledger, slot, spec, opponent, rules), fresh=True)
                        src = answer.get('code')
                        if not ((isinstance(src, str) and src.strip() and len(src.encode('utf-8')) <= 128 * 1024)
                                or (src is None and answer.get('keep') is True and ledger.state['working_candidate'])):
                            raise ValueError('no usable code or explicit keep decision')
                        choice = {k: answer[k] for k in ('code', 'keep', 'note', 'explanation') if k in answer}
                        break
                    except (RuntimeError, ValueError) as exc:
                        latest = ledger.state['events'][-1]
                        if latest['event'] != 'model_response' or latest.get('phase') != phase:
                            raise
                        ledger.event('campaign_answer_failed', phase=phase, attempt=attempt+1,
                                     request=latest['request'], error=type(exc).__name__)
                if choice is None:
                    if not ledger.state['working_candidate']:
                        raise RuntimeError(f'{phase}: no initial bot after two attempts')
                    choice = {'carry_previous': True, 'referee_note': 'Две попытки без принятого ответа; играет предыдущая версия. Это не решение автора.'}
                save(choice_path, choice)
            choice = load(choice_path)
            parent = ledger.state['working_candidate']
            code = choice.get('code')
            if isinstance(code, str) and code.strip():
                source = code.encode('utf-8')
                sha = digest(source)
                if sha in ledger.state['snapshots']:
                    pending = ledger.reserve_training(sha)
                else:
                    pending = ledger.submit(source, parent, 'change' if parent else 'initial', author_note=optional_note(choice))
            elif (choice.get('keep') is True or choice.get('carry_previous') is True) and parent:
                pending = ledger.reserve_training(parent)
            else:
                raise ValueError(f'{phase}: expected nonempty code or explicit keep')
    if 'campaign_slot' in pending and (pending['campaign_slot'] != slot+1 or pending.get('training_opponent') != opponent):
        raise ValueError('reserved game does not match frozen schedule')
    pending.update(campaign_slot=slot+1, training_opponent=opponent)
    ledger.event('campaign_fixture', match_id=pending['match_id'], slot=slot+1, opponent=opponent['id'])
    return pending


def run_author(root, author, key, spec, rules, *, model_factory=None, lane=None):
    """Reuse the frozen training loop; a supplied lane guards both games and replay capture."""
    from .campaign_video import refresh, record_pending
    name = author['name']
    folder = root / f'entrant-{name}'
    with exclusive(folder):
        ledger = Ledger(folder, campaign=True)
        total = len(spec['opponents']) * spec['games_per_opponent']
        if len(completed(ledger)) == total and (folder/'final.json').exists():
            return
        model = (model_factory or PiModel)(ledger, {k: author[k] for k in ('name','model','thinking')}, None, api_key=key)
        while (slot := len(completed(ledger))) < total:
            if (root/'STOPPED').exists():
                raise RuntimeError('STOPPED: no further model or SC2 call made')
            opponent = opponent_info(spec['opponents'][slot // spec['games_per_opponent']])
            prev = completed(ledger)
            if prev and not (folder/prev[-1]['match_id']/'participant-report.json').is_file():
                last = prev[-1]
                training_report(ledger, last, load(folder/last['match_id']/'result.json'))
            pending = prepare(ledger, model, slot, spec, opponent, rules)
            leg = slot % 3
            scenario = dict(spec['scenario'], id=f'campaign-leg-{leg+1}', seed=spec['seeds'][leg], participant_start=leg%2,
                            opponent=opponent['id'], race=f'Terran vs {opponent["race"]}')
            if ledger.state['matches'] and ledger.state['matches'][-1]['status'] == 'arena_error':
                # Named SC2 lobbies may need several client restarts to match the prescribed spawn.
                scenario['setup_timeout_seconds'] *= 2
            with MATCH_LOCK, (lane or nullcontext)():
                if (root/'STOPPED').exists():
                    raise RuntimeError('STOPPED: game remains reserved')
                if shutil.disk_usage(root).free < 3*1024**3:
                    raise RuntimeError('less than 3 GiB disk free; game remains reserved')
                dest = folder/pending['match_id']
                if (dest/'result.json').is_file():
                    result = load(dest/'result.json')
                    row = ledger.finish(result)
                elif dest.exists():
                    raise RuntimeError(f'interrupted SC2 match without result: {dest}; kept for inspection')
                else:
                    print(f'SC2 {name} {slot+1}/{total} {opponent["id"]} {pending["match_id"]}', flush=True)
                    row, result = play(ledger, pending, scenario=scenario)
                if row['status'] != 'arena_error':
                    training_report(ledger, row, result)
                print(f'RESULT {name} {slot+1} {row["status"]} {row["outcome"]} {row["reason"]}', flush=True)
                refresh(root)
                if row['status'] != 'arena_error':
                    record_pending(root)
                if row['status'] == 'arena_error' and len(ledger.state['matches']) > 1 and ledger.state['matches'][-2]['status'] == 'arena_error':
                    raise RuntimeError(f'two arena failures at slot {slot+1}: {row["reason"]}')
        eligible = [m for m in completed(ledger) if m['status'] == 'completed']
        if not eligible:
            raise RuntimeError('no version finished a sporting game; no final nominee')
        final = eligible[-1]
        ledger.read(final['hash'])
        save(folder/'final.json', dict(author=name, hash=final['hash'], match_id=final['match_id'],
                                       policy='last completed nontechnical game', source=f'snapshots/{final["hash"]}/bot.py'))


def finals(root, spec):
    folders = {a['name']:root/f'entrant-{a["name"]}' for a in AUTHORS}
    sources = {name:Ledger(path, campaign=True).read(load(path/'final.json')['hash']) for name,path in folders.items()}
    directory = root/'finals'
    directory.mkdir(exist_ok=True)
    points = {name:0 for name in sources}
    rows = []
    for a,b in combinations(sources,2):
        for side in range(2):
            dest = directory/f'{a}-vs-{b}-{side}'
            first, second = (a, b) if side == 0 else (b, a)
            result = (load(dest/'result.json') if (dest/'result.json').exists() else asyncio.run(match(dest,
                source=sources[first], opponent_source=sources[second], scenario=dict(spec['scenario'], participant_start=0,
                seed=spec['seeds'][0], opponent=second, race='Terran vs Terran'), player_names=(first,second),
                metadata=dict(phase='campaign_final', a_sha256=digest(sources[first]), b_sha256=digest(sources[second])))))
            if result['status'] not in ('completed','participant_error'):
                raise RuntimeError(f'final fixture {dest.name}: {result["reason"]}; not scored')
            outcome = result['outcome'] if not side else {'win':'loss','draw':'draw','loss':'win'}[result['outcome']]
            if result['status'] == 'completed':
                points[a] += {'win':1,'draw':0.5,'loss':0}[outcome]
                points[b] += {'win':0,'draw':0.5,'loss':1}[outcome]
            rows.append(dict(a=a,b=b,fixture=dest.name,status=result['status'],outcome_a=outcome,replay=result['replay']))
            save(directory/'standings.json',dict(played=len(rows),expected=30,points=points,matches=rows,
                 leaders=[n for n in points if points[n]==max(points.values())],complete=len(rows)==30))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT_RUN)
    args=parser.parse_args(); root=args.root.resolve()
    with exclusive(root):
        if (root/'STOPPED').exists():
            raise SystemExit('STOPPED: operator archived this campaign; no model or SC2 call made')
        scenario,env,_,_=settings()
        pins = qualification()
        opponents = list(pins['qualified'])
        if len(opponents) != 6 or pins['map_sha256'] != scenario['map_sha256']:
            raise RuntimeError('campaign requires six qualified opponents on the locked map')
        spec=dict(authors=AUTHORS,opponents=opponents,opponent_sha256=pins['qualified'],games_per_opponent=3,
                  seeds=[1729,1733,1753],scenario=scenario,environment=env,
                  development='one fresh public-feedback turn per scheduled game; 17 possible changes',
                  finals='last sporting version, mirrored double round robin; no points for technical verdicts')
        path=root/'campaign.json'
        if path.exists() and load(path)!=spec:
            raise RuntimeError('refusing to change a frozen campaign')
        save(path,spec)
        check_dry_run(CALIBRATION)
        ready={v['id'] for v in catalog() if v['ready']}
        if set(opponents)-ready:
            raise RuntimeError(f'unavailable opponents: {set(opponents)-ready}')
        keys={k['name']:k['key'] for k in load(Path.home()/'.omp/agent/opencode-go-keys.json')['keys']}
        rules=training_rules()
        error_path = root/'supervisor-errors.json'
        if error_path.exists():
            error_path.rename(root/('supervisor-errors-' + utc().replace(':','-') + '.json'))
        print('CAMPAIGN READY: 6 authors, 18 games each, single SC2 lane',flush=True)
        failures={}
        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs={pool.submit(run_author, root, a, keys[a['key_alias']] if a['key_alias'] else None, spec, rules):a['name'] for a in AUTHORS}
            for job in as_completed(jobs):
                try: job.result()
                except Exception as exc:
                    name=jobs[job]; failures[name]=f'{type(exc).__name__}: {exc}'
                    save(root/'supervisor-errors.json',dict(at=utc(),authors=failures))
                    print('PAUSED',name,failures[name],flush=True)
        if failures:
            raise SystemExit('Paused entrants; see supervisor-errors.json. No crossplay before all nominees are verified.')
        finals(root,spec)
        print('COMPLETE: 108 training and 30 final matches',flush=True)


if __name__ == '__main__':
    main()
