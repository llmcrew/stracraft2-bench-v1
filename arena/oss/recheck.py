"""Full offline roster qualification on BelShir. No league ledger, model, training, or rating."""
import argparse
import asyncio
import json
from pathlib import Path

from sc2.ids.unit_typeid import UnitTypeId
from arena.oss.gateway import Opponent
from arena.oss.install import inspect_image, roster
from arena.runner import ROOT, digest, match as play_match, save, settings
from tracks.commander.runner import _ensure_windows_sc2_dll_path


def load(path):
    return json.loads(path.read_bytes())


def inspect_game(folder, result):
    status, side = result['status'], result.get('technical_side')
    record = dict(fixture=folder.name, status=status, side=side, reason=result.get('reason'),
                  game_loop=result.get('game_loop'), outcome=result.get('outcome'), activity=result.get('activity'))
    replay = folder / 'match.SC2Replay'
    if replay.is_file() and result.get('replay') == replay.name and digest(replay.read_bytes()) == result.get('replay_sha256'):
        record.update(replay=f'{folder.name}/{replay.name}', replay_sha256=result['replay_sha256'])
    if status == 'participant_error' and side in ('a','both'):
        return record | {'verdict':'opponent_failure'}
    if status != 'completed' or 'replay' not in record:
        return record | {'verdict':'inconclusive'}
    activity = record['activity']
    if not activity or result['reason'] not in ('game_result', 'game_loop_limit'):
        return record | {'verdict':'inconclusive'}
    if not (activity['buildings'] and activity['peak_army'] > 0 and activity['damage'] > 0):
        return record | {'verdict':'insufficient_activity'}
    return record | {'verdict':result['reason']}


def report(root, ids, rows, known_failures):
    summary = {}
    for name in ids:
        games = [m for m in rows if m['opponent']==name]
        seen = [m['verdict'] for m in games]
        if 'opponent_failure' in seen or name in known_failures or name == 'raider_pressure':
            verdict = 'Карантин'
        elif 'insufficient_activity' in seen:
            verdict = 'Активность недостаточна'
        elif len({m['leg'] for m in games if m['verdict'] in ('game_result','game_loop_limit')}) == 2:
            verdict = 'Допущен' if 'game_result' in seen else 'Только до лимита'
        elif len({m['leg'] for m in games}) < 2:
            verdict = 'Проверяется' if games else 'В очереди'
        else:
            verdict = 'Не подтверждён'
        summary[name] = verdict
    save(root/'report.json', dict(verdicts=summary, qualified=[n for n in ids if summary[n]=='Допущен'],
                                  prior_opponent_failures=known_failures, games=rows))
    lines = ['# Проверка активности на BelShir против Blizzard AI', '', 'Локальные матчи без LLM. Кампания остановлена.', '',
             'В обоих матчах нужны завершённое новое здание, армия, урон и проверенный реплей; минимум один матч должен завершиться исходом SC2. Это проверка пригодности, не рейтинг. Raider исключён оператором.', '',
             '| Бот | Вердикт | Контрольные игры (протокол) |', '|---|---|---|']
    for name in ids:
        links=[]
        for m in (r for r in rows if r['opponent']==name):
            folder = root / m['fixture']
            label = {'game_result':'результат SC2', 'game_loop_limit':'ничья по лимиту',
                     'opponent_failure':'сбой бота', 'insufficient_activity':'недостаточно активности', 'inconclusive':'нет подтверждения'}[m['verdict']]
            if m['verdict'] in ('opponent_failure', 'inconclusive'):
                label += ': ' + m['reason']
            links.append(f"[{label}]({m['fixture']}/result.json)" if (folder/'result.json').is_file() else label)
            if a := m.get('activity'):
                buildings = ', '.join(UnitTypeId(t).name if t in UnitTypeId._value2member_map_ else str(t) for t in a['buildings'])
                links.append(f"стройки: {buildings or '—'}; пик армии: {a['peak_army']}; урон: {a['damage']:.0f}")
            if (folder/'oss-opponent.stderr.log').is_file() and m['verdict'] == 'opponent_failure':
                links.append(f"[stderr]({m['fixture']}/oss-opponent.stderr.log)")
            if m.get('replay'):
                links.append(f"[реплей]({m['replay']})")
        if name in known_failures: links.append(f"{known_failures[name]} технических сбоев соперника в архивной серии")
        lines.append(f'| {name} | {summary[name]} | '+ '; '.join(links)+' |')
    tmp=root/'report.tmp'; tmp.write_text('\n'.join(lines)+'\n',encoding='utf-8');tmp.replace(root/'report.md')


async def run(root, archive):
    root.mkdir(parents=True, exist_ok=False)
    scenario,lock,*_ = settings()
    panel=load(ROOT/'configs/developer-panel.json')
    refs=[(spec,(ROOT/spec['path']).read_bytes()) for spec in panel['opponents']]
    if len(refs) != 2 or any(digest(src) != spec['sha256'] for spec,src in refs):
        raise ValueError('reference bots do not match the frozen panel')
    specs=roster(); ids=[s['id'] for s,_ in refs]+[s['id'] for s in specs]
    _ensure_windows_sc2_dll_path()
    computer = dict(race='Terran',difficulty='Medium',ai_build='Timing')
    known={}
    for p in archive.glob('entrant-*/developer-state.json'):
        for match in load(p)['matches']:
            if match['status'] != 'participant_error':
                continue
            folder = p.parent/match['match_id']
            if load(folder/'result.json').get('technical_side') not in ('b','both'):
                continue
            manifest = load(folder/'manifest.json')
            source = (manifest.get('commander') or [None,None])[1] or {}
            name = source.get('id')
            if (manifest['scenario']['map_sha256'] == scenario['map_sha256']
                    and any(s['id']==name and s['sha256']==source.get('sha256') for s in specs)):
                known[name]=known.get(name,0)+1
    save(root/'plan.json',dict(map=scenario['map'],map_sha256=scenario['map_sha256'],max_game_loop=scenario['max_game_loop'],
        seeds=panel['seeds'],computer=computer,panel_bots=[spec for spec,_ in refs],bots=[{'id':s['id'],'sha256':s['sha256']} for s in specs],environment=lock))
    rows=[]; report(root,ids,rows,known)
    for leg,seed in enumerate(panel['seeds'],1):
        for bot in ids:
            folder=root/f'{bot}-{leg}'; print('CHECK',bot,leg,flush=True)
            try:
                src = next((src for ref,src in refs if ref['id']==bot),None)
                ctrl = None
                race = 'Terran'
                if src is None:
                    spec = next(s for s in specs if s['id']==bot)
                    race = spec['race']
                    ctrl = Opponent(spec, inspect_image(spec), timeout=scenario['worker_reply_seconds'])
                try:
                    result = await play_match(folder, source=src, controllers=(ctrl,None) if ctrl else None,
                        participant_race=race if ctrl else None, computer_opponent=computer, mirror=leg==2,
                        scenario=dict(scenario,seed=seed,opponent='Blizzard Terran Medium',race=f'{race} vs Terran'),
                        metadata={'phase':'offline_roster_recheck'},player_names=(bot,'Blizzard Medium'))
                finally:
                    if ctrl:
                        await ctrl.close()
                row=inspect_game(folder,result)
            except Exception as exc:
                row=dict(fixture=folder.name,verdict='inconclusive',reason=f'{type(exc).__name__}: {exc}')
            rows.append(row|{'opponent':bot,'leg':leg,'seed':seed});report(root,ids,rows,known)
            print('VERDICT',bot,leg,row['verdict'],row['reason'],flush=True)
    print('ROSTER CHECK COMPLETE',len(rows),'fixtures',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output',type=Path);p.add_argument('--archive',type=Path,default=ROOT/'runs/developer-six-162')
    a=p.parse_args();asyncio.run(run(a.output.resolve(),a.archive))
