"""Selectable Developer training opponents, never the judge-owned selection panel.

New-run callers must check selected ``catalog()`` rows are ready before any model
request. ``validate_pool()`` only checks IDs, so locked historical registries can
be read/repeated without requiring today's local Docker images. Catalog checks
are local-only: no pulls, downloads, bot execution, SC2 launch, or paid calls.
"""
import json
import subprocess

from arena import oss_roster
from arena.oss.install import docker
from arena.runner import COMPUTER_DIFFICULTIES, COMPUTER_RACES, LOCK, digest, match, settings

DEFAULT_POOL = ['trusted_pressure']


def _specs():
    rows = [dict(id='trusted_pressure', label='Trusted pressure', kind='trusted', race='Terran')]
    rows.extend(dict(id=f'blizzard-{race.lower()}-{difficulty.lower()}',
                     label=f'Blizzard AI ({race} / {difficulty})', kind='blizzard', race=race,
                     difficulty=difficulty, ai_build='RandomBuild')
                for race in COMPUTER_RACES for difficulty in COMPUTER_DIFFICULTIES)
    policy = oss_roster.qualification()
    rows.extend(dict(id=s['id'], race=s['race'], label=oss_roster.qualified_label(s, policy), kind='opensource')
                for s in oss_roster.roster())
    return rows


def opponent_info(opponent_id):
    """Public training identity, without local readiness or hidden referee data."""
    row = next((row for row in _specs() if row['id'] == opponent_id), None)
    if row is None:
        raise ValueError(f'unknown training opponent: {opponent_id!r}')
    return {key: row[key] for key in ('id', 'label', 'kind', 'race')}


def validate_pool(ids):
    """Validate and deduplicate selection order; deliberately do not inspect images."""
    ids = DEFAULT_POOL if ids is None else ids
    if not isinstance(ids, list) or not ids or any(not isinstance(value, str) for value in ids):
        raise ValueError('training_opponents must be a non-empty list of opponent IDs')
    known = {row['id'] for row in _specs()}
    for value in ids:
        if value not in known:
            raise ValueError(f'unknown training opponent: {value!r}')
    return list(dict.fromkeys(ids))


def catalog():
    """Return opponent availability using only the locked local SC2/Docker install."""
    host_error = None
    try:
        oss_roster._host_preflight()
        lock = json.loads(LOCK.read_text(encoding='utf-8'))
        docker('image', 'inspect', '--format', '{{.Id}}', lock['worker_image'])
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        host_error = str(exc)
    images = {spec['id']: spec for spec in oss_roster.roster()}
    policy = oss_roster.qualification()
    rows = []
    for spec in _specs():
        reason = host_error
        if reason is None and spec['kind'] == 'opensource':
            try:
                oss_roster.inspect_image(images[spec['id']])
            except subprocess.CalledProcessError:
                reason = f"No verified local image; run python -m arena.oss.install {spec['id']}"
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                reason = str(exc)
            if reason is None:
                reason = oss_roster.qualification_error(images[spec['id']], policy)
        rows.append({key: spec[key] for key in ('id', 'label', 'kind', 'race')} | {
            'ready': reason is None, 'reason': reason,
        })
    return rows


async def play(directory, source, opponent_id='trusted_pressure', scenario=None, metadata=None, *, participant_name=None):
    """Play frozen Python BotAI bytes in the existing worker sandbox, with no substitution."""
    spec = next((row for row in _specs() if row['id'] == opponent_id), None)
    if not isinstance(source, (bytes, bytearray)) or not source:
        raise ValueError('training participant requires non-empty Python BotAI source bytes')
    if spec is None:
        raise ValueError(f'unknown training opponent: {opponent_id!r}')
    effective = dict(scenario if scenario is not None else settings()[0],
                     opponent=opponent_id, race=f"Terran vs {spec['race']}")
    if spec['kind'] == 'opensource':
        image = next(row for row in oss_roster.roster() if row['id'] == opponent_id)
        if reason := oss_roster.qualification_error(image, oss_roster.qualification()):
            raise RuntimeError(reason)
        return await oss_roster.play(directory, opponent_id, None, effective, source=source, metadata=metadata,
                                     participant_name=participant_name)
    kwargs = {}
    opponent_name = spec['label']
    if spec['kind'] == 'blizzard':
        kwargs['computer_opponent'] = {key: spec[key] for key in ('race', 'difficulty', 'ai_build')}
        opponent_name = f"{spec['race']} {spec['difficulty']}"
    return await match(directory, source=source, scenario=effective, metadata=metadata,
                       player_names=(participant_name or f'Bot-{digest(source)[:12]}', opponent_name), **kwargs)
