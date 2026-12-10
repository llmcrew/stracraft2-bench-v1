"""Independent, resumable Mulebot verification; never edits training ledgers or Git."""
import argparse
import asyncio
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import mpyq

from arena.oss.install import inspect_image, roster, verified
from arena.runner import ROOT, digest, save, settings
from .ledger import Ledger, exclusive
from .training_opponents import play
from .version_git import write_immutable

MAP_NAME = 'PersephoneAIE_v4.SC2Map'
MAP_SHA256 = '47f11086f707ab7203d201aa71c8b59037e3f2c1116476f62ce7f53d54926c9d'
MAP_SOURCE = 'https://aiarena.net/wiki/184/plugin/attachments/download/45/'
PACK_SHA256 = 'd6a850fa465e3d668f6611d0c2f1e693e4498a612049beb3dd88a2316729b05f'
MULEBOT_SHA256 = '398fafe770594ffc3f9b63cbf9acd7433e645940328dca4aa47aa3b4715c20af'
STARTS = [[37.5, 34.5], [37.5, 145.5]]
MAX_ATTEMPTS = 2
OUTPUT = 'mulebot-verification'


def load(path):
    return json.loads(path.read_bytes())


def map_path():
    # No redistribution license accompanies the AI Arena pack; keep it outside the repo.
    return Path(tempfile.gettempdir()) / 'sc2-oss-cache' / MAP_NAME


def cache_map():
    path = map_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        pack = verified(path.parent / '2025PS2_Maps.zip', MAP_SOURCE, PACK_SHA256)
        with ZipFile(BytesIO(pack)) as archive:
            info = archive.getinfo(MAP_NAME)
            if info.file_size != 4742259:
                raise RuntimeError('unexpected Persephone map size in official map pack')
            data = archive.read(MAP_NAME)
        if digest(data) != MAP_SHA256:
            raise RuntimeError('official map pack does not contain the pinned Persephone map')
        write_immutable(path, data)
    if digest(path.read_bytes()) != MAP_SHA256:
        raise RuntimeError(f'cached map SHA-256 mismatch: {path}')
    archive = mpyq.MPQArchive(str(path))
    objects = ET.fromstring(archive.read_file('Objects'))
    starts = [list(map(float, obj.attrib['Position'].split(',')[:2]))
              for obj in objects if obj.attrib.get('Type') == 'StartLoc']
    if sorted(starts) != sorted(STARTS):
        raise RuntimeError(f'pinned map has unexpected spawn locations: {starts}')
    bot = next(spec for spec in roster() if spec['id'] == 'mulebot')
    if bot['sha256'] != MULEBOT_SHA256:
        raise RuntimeError('Mulebot roster no longer names the approved source archive')
    bot_path = path.parent / bot['archive']
    if not bot_path.is_file() or digest(bot_path.read_bytes()) != MULEBOT_SHA256:
        raise RuntimeError(f'verified local Mulebot source archive required: {bot_path}')
    with ZipFile(bot_path) as source:
        for filename in ('static/mainpath.txt', 'static/placement.txt'):
            headings = set(source.read(filename).decode('utf-8').splitlines())
            if any(f'### persephone {x} {y}' not in headings for x, y in STARTS):
                raise RuntimeError(f'Mulebot lacks a pinned-map spawn section: {filename}')
    return bot


def fixtures(root):
    """Read the exact completed training slots, including technical verdicts, without writing."""
    root = Path(root)
    campaign = load(root / 'campaign.json')
    names = [author['name'] for author in campaign['authors']]
    if (len(names) != 6 or len(set(names)) != 6
            or any(not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]*', name) for name in names)):
        raise ValueError('expected six distinct, safe campaign author names')
    rows, missing = [], []
    for name in names:
        entrant = root / f'entrant-{name}'
        ledger = Ledger(entrant) if (entrant / 'developer-state.json').is_file() else None
        for slot in range(1, 4):
            matches = [row for row in ledger.state['matches']
                       if row.get('phase') == 'training' and row.get('campaign_slot') == slot
                       and row['status'] != 'arena_error'] if ledger else []
            if not matches:
                missing.append(f'{name}/slot-{slot}')
                continue
            if len(matches) != 1:
                raise RuntimeError(f'ambiguous training slot: {name}/{slot}')
            row = matches[0]
            if row.get('training_opponent', {}).get('id') != 'mulebot':
                raise RuntimeError(f'training slot was not against Mulebot: {name}/{slot}')
            original = entrant / row['match_id']
            if not original.resolve().is_relative_to(entrant.resolve()):
                raise RuntimeError('training match path escapes entrant root')
            manifest, result = load(original / 'manifest.json'), load(original / 'result.json')
            if (manifest.get('source_sha256') != row['hash']
                    or manifest.get('development', {}).get('campaign_slot') != slot
                    or result.get('match_id') != row['match_id']
                    or result.get('status') != row['status'] or result.get('outcome') != row['outcome']):
                raise RuntimeError(f'training evidence conflicts with ledger: {name}/{slot}')
            if ledger is None or digest(ledger.read(row['hash'])) != row['hash']:
                raise RuntimeError(f'cannot verify own snapshot: {name}/{slot}')
            scenario = dict(manifest['scenario'], id=f'mulebot-verification-slot-{slot}',
                            map=str(map_path()), map_source=MAP_SOURCE, map_sha256=MAP_SHA256,
                            starts=STARTS, opponent='mulebot', race='Terran vs Terran',
                            rule='Independent verification of an unchanged training snapshot; not training feedback.')
            if scenario['participant_start'] != (slot - 1) % 2:
                raise RuntimeError(f'training slot has unexpected spawn assignment: {name}/{slot}')
            rows.append(dict(id=f'{name}-slot-{slot:02d}', author=name, training_slot=slot,
                             training_match_id=row['match_id'], source_sha256=row['hash'], scenario=scenario,
                             training_result_sha256=digest((original / 'result.json').read_bytes()),
                             training_manifest_sha256=digest((original / 'manifest.json').read_bytes())))
    return campaign, rows, missing


def pin(path, value):
    if path.exists():
        if load(path) != value:
            raise RuntimeError(f'refusing to change frozen verification evidence: {path}')
    else:
        save(path, value)


def verdict(result):
    status, outcome = result['status'], result.get('outcome')
    if status == 'completed' and outcome in ('win', 'draw', 'loss'):
        return outcome
    if status == 'participant_error':
        side = result.get('technical_side')
        if (side, outcome) in (('a', 'loss'), ('b', 'win')):
            return 'technical_loss' if side == 'a' else 'technical_win'
    if status == 'arena_error' and outcome is None:
        return 'arena_error'
    raise RuntimeError(f'invalid verification result: {status}/{outcome}/{result.get("technical_side")}')


def read_attempt(directory, fixture, metadata, config):
    result = load(directory / 'result.json')
    if result.get('match_id') != directory.name:
        raise RuntimeError(f'result match ID mismatch: {directory}')
    kind = verdict(result)
    manifest_path = directory / 'manifest.json'
    if manifest_path.is_file():
        manifest = load(manifest_path)
        if (manifest.get('source_sha256') != fixture['source_sha256']
                or manifest.get('scenario') != fixture['scenario']
                or manifest.get('development') != metadata
                or manifest.get('environment') != config['environment']):
            raise RuntimeError(f'match source/conditions differ from frozen fixture: {directory}')
        opponent = (manifest.get('commander') or [None, None])[1] or {}
        if (opponent.get('id') != 'mulebot' or opponent.get('sha256') != MULEBOT_SHA256
                or opponent.get('image_id') != config['opponent_image_id']):
            raise RuntimeError(f'unverified Mulebot image in match: {directory}')
        if kind != 'arena_error' and (sorted(manifest.get('starts', [])) != sorted(STARTS)
                                     or manifest.get('participant_start') != fixture['scenario']['participant_start']):
            raise RuntimeError(f'actual spawns differ from pinned map: {directory}')
    elif kind != 'arena_error':
        raise RuntimeError(f'missing match manifest: {directory}')
    replay = result.get('replay')
    if replay:
        replay_path = directory / replay
        if (not replay_path.resolve().is_relative_to(directory.resolve()) or not replay_path.is_file()
                or digest(replay_path.read_bytes()) != result.get('replay_sha256')):
            raise RuntimeError(f'missing or corrupt replay: {directory}')
    replay_required = kind != 'arena_error' and (kind in ('win', 'draw', 'loss') or result.get('game_loop') is not None)
    return dict(fixture=fixture['id'], author=fixture['author'], training_slot=fixture['training_slot'],
                source_sha256=fixture['source_sha256'], attempt=metadata['attempt'], verdict=kind,
                status=result['status'], outcome=result.get('outcome'), technical_side=result.get('technical_side'),
                reason=result.get('reason'), game_loop=result.get('game_loop'),
                artifact=directory.parent.name + '/' + directory.name,
                result_sha256=digest((directory / 'result.json').read_bytes()),
                manifest_sha256=digest(manifest_path.read_bytes()) if manifest_path.is_file() else None,
                replay=replay, replay_sha256=result.get('replay_sha256'), replay_error=result.get('replay_error'),
                artifacts_complete=bool(replay) or not replay_required)


def summarize(names, planned, missing, attempts):
    totals = {name: dict(win=0, draw=0, loss=0, technical_win=0, technical_loss=0, arena_error=0)
              for name in names}
    resolved = {}
    for row in attempts:
        totals[row['author']][row['verdict']] += 1
        if row['verdict'] != 'arena_error':
            if row['fixture'] in resolved:
                raise RuntimeError(f'duplicate resolved verification fixture: {row["fixture"]}')
            resolved[row['fixture']] = row
    return dict(expected=18, available=len(planned), played=len(resolved), missing_training_slots=missing,
                complete=len(resolved) == 18 and all(row['artifacts_complete'] for row in resolved.values()),
                standings=[dict(author=name, **counts, sporting_points=counts['win'] + counts['draw'] / 2)
                           for name, counts in totals.items()],
                matches=list(resolved.values()), attempts=attempts)


def write_summary(directory, names, planned, missing, attempts):
    report = summarize(names, planned, missing, attempts)
    save(directory / 'standings.json', report)
    text = ['# Separate Mulebot verification', '',
            f'Resolved {report["played"]}/18; complete: {report["complete"]}.',
            'Training ledgers and original results are unchanged. Technical verdicts are not sporting wins/losses.', '',
            '| Author | Sporting W-D-L | Technical W-L | Arena errors | Sporting points |',
            '|---|---:|---:|---:|---:|']
    for row in report['standings']:
        text.append(f'| {row["author"]} | {row["win"]}-{row["draw"]}-{row["loss"]} | '
                    f'{row["technical_win"]}-{row["technical_loss"]} | {row["arena_error"]} | {row["sporting_points"]} |')
    text.extend(['', '| Author / original slot | Verdict | Snapshot | Artifact |', '|---|---|---|---|'])
    for row in attempts:
        text.append(f'| {row["author"]} / {row["training_slot"]} | {row["verdict"]} | '
                    f'`{row["source_sha256"]}` | [{row["artifact"]}]({row["artifact"]}/result.json) |')
    if missing:
        text.extend(['', 'Missing training slots: ' + ', '.join(missing)])
    if any(not row['artifacts_complete'] for row in attempts):
        text.extend(['', 'Incomplete: at least one played game has no verified replay; see standings.json.'])
    temporary = directory / 'standings.md.tmp'
    temporary.write_text('\n'.join(text) + '\n', encoding='utf-8')
    temporary.replace(directory / 'standings.md')
    return report


def verify(root, partial=False):
    """Run after the campaign releases its root lock; --plan never launches SC2."""
    root = Path(root).resolve()
    with exclusive(root):
        campaign, planned, missing = fixtures(root)
        directory = root / OUTPUT
        directory.mkdir(exist_ok=True)
        names = [author['name'] for author in campaign['authors']]
        if (missing and not partial) or not planned:
            write_summary(directory, names, planned, missing, [])
            raise RuntimeError(f'verification incomplete: {len(planned)}/18 training slots available; no games launched')
        bot = cache_map()
        _, environment, _, _ = settings(planned[0]['scenario'])
        if environment != campaign['environment']:
            raise RuntimeError('current referee environment differs from the frozen training environment')
        image = inspect_image(bot)
        config = dict(protocol=1, expected=18, slots=[1, 2, 3], map_sha256=MAP_SHA256, map_source=MAP_SOURCE,
                      starts=STARTS, opponent=bot, opponent_image_id=image, environment=environment,
                      max_attempts=MAX_ATTEMPTS, policy='same own snapshots; sporting WDL separate from technical verdicts')
        pin(directory / 'verification.json', config)
        attempts = []
        try:
            for fixture in planned:
                slot = directory / fixture['id']
                slot.mkdir(exist_ok=True)
                pin(slot / 'fixture.json', fixture)
                source = Ledger(root / f'entrant-{fixture["author"]}').read(fixture['source_sha256'])
                for number in range(1, MAX_ATTEMPTS + 1):
                    dest = slot / f'attempt-{number}'
                    metadata = dict(fixture, phase='mulebot_verification', attempt=number)
                    if not (dest / 'result.json').is_file():
                        if dest.exists():
                            raise RuntimeError(f'interrupted match without result; inspect instead of duplicating: {dest}')
                        if shutil.disk_usage(root).free < 3 * 1024**3:
                            raise RuntimeError('less than 3 GiB free; verification paused before launch')
                        print(f'MULEBOT VERIFY {fixture["author"]} slot {fixture["training_slot"]} attempt {number}', flush=True)
                        asyncio.run(play(dest, source, 'mulebot', scenario=fixture['scenario'], metadata=metadata,
                                         participant_name=fixture['author']))
                    row = read_attempt(dest, fixture, metadata, config)
                    attempts.append(row)
                    write_summary(directory, names, planned, missing, attempts)
                    if row['verdict'] != 'arena_error':
                        break
                else:
                    raise RuntimeError(f'verification incomplete: {fixture["id"]} exhausted {MAX_ATTEMPTS} arena attempts')
        finally:
            report = write_summary(directory, names, planned, missing, attempts)
        if not all(row['artifacts_complete'] for row in report['matches']):
            raise RuntimeError('verification incomplete: missing required replay; existing games were not repeated')
        if not partial and not report['complete']:
            raise RuntimeError(f'verification incomplete: {report["played"]}/18 resolved')
        return report


def self_check():
    assert verdict(dict(status='completed', outcome='win')) == 'win'
    assert verdict(dict(status='participant_error', outcome='win', technical_side='b')) == 'technical_win'
    assert verdict(dict(status='participant_error', outcome='loss', technical_side='a')) == 'technical_loss'
    assert verdict(dict(status='arena_error', outcome=None)) == 'arena_error'
    try:
        verdict(dict(status='arena_error', outcome='win'))
    except RuntimeError:
        pass
    else:
        raise AssertionError('arena errors must never be fabricated wins')
    rows = [dict(author='author', fixture='slot-1', verdict='arena_error', artifacts_complete=True),
            dict(author='author', fixture='slot-1', verdict='technical_win', artifacts_complete=True)]
    report = summarize(['author'], [dict(id='slot-1')], [], rows)
    assert report['played'] == 1 and not report['complete']
    assert report['standings'][0]['win'] == 0 and report['standings'][0]['sporting_points'] == 0
    assert report['standings'][0]['technical_win'] == 1 and report['standings'][0]['arena_error'] == 1
    try:
        summarize(['author'], [], [], rows + rows[1:])
    except RuntimeError:
        pass
    else:
        raise AssertionError('resolved fixtures cannot be duplicated')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT / 'runs/developer-six-162')
    parser.add_argument('--partial', action='store_true', help='verify available original slots; report remains incomplete until 18')
    parser.add_argument('--plan', action='store_true', help='read-only fixture/source validation; no downloads or SC2')
    parser.add_argument('--self-check', action='store_true', help='offline scoring/resume invariants; no SC2')
    args = parser.parse_args()
    if args.self_check:
        self_check()
        print('Mulebot verification self-check passed; no games launched')
        return 0
    if args.plan:
        _, planned, missing = fixtures(args.root.resolve())
        print(json.dumps(dict(expected=18, available=len(planned), missing=missing, fixtures=planned), indent=2))
        return 0
    report = verify(args.root, partial=args.partial)
    print(json.dumps(dict(complete=report['complete'], played=report['played'], expected=18)))
    return 0 if report['complete'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
