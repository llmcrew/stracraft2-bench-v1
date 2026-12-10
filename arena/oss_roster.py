"""Playable, independently authored SC2 opponents for the Commander season."""
import inspect
import json
import os
from pathlib import Path
import subprocess

from sc2.paths import Paths

from arena.runner import LOCK, digest, match, settings
from arena.oss.gateway import Opponent
from arena.oss.install import inspect_image, require_local_engine, roster
from tracks.commander.controller import CommanderController
from tracks.commander.runner import _ensure_windows_sc2_dll_path

def qualification():
    return json.loads(LOCK.with_name('developer-qualified-oss.json').read_bytes())


def qualification_error(spec, policy):
    if policy['qualified'].get(spec['id']) != spec['sha256']:
        return f"Нет допуска: нужны победы над Terran, Zerg и Protoss на VeryHard. {policy['report']}"


def qualified_label(spec, policy):
    if qualification_error(spec, policy):
        return spec['label']
    return f"{spec['label']} (VeryHard: 3/3)"



def _host_preflight(scenario=None):
    if os.name != 'nt':
        raise RuntimeError('the locked SC2 referee requires Windows')
    if 'opponent_race' not in inspect.signature(match).parameters:
        raise RuntimeError('the SC2 referee does not provide the open-source opponent hook')
    s, lock, _, _ = settings(scenario)
    try:
        executable = Paths.BASE / 'Versions' / f"Base{lock['client']['base_build']}" / 'SC2_x64.exe'
        support = Paths.CWD
    except (AttributeError, SystemExit) as exc:
        raise RuntimeError('SC2 installation not found; check SC2PATH') from exc
    if not executable.is_file():
        raise RuntimeError(f"SC2 executable for locked build {lock['client']['base_build']} not found")
    if support is not None and not support.is_dir():
        raise RuntimeError(f'SC2 support directory not found: {support}')
    require_local_engine()
    return s


def entries():
    """Check local prerequisites without running downloaded code, a game, or network calls."""
    host_error = None
    try:
        _host_preflight()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        host_error = str(exc)
    rows = []
    policy = qualification()
    for spec in roster():
        if qualification_error(spec, policy):
            continue
        reason = host_error
        if reason is None:
            try:
                inspect_image(spec)
            except subprocess.CalledProcessError:
                reason = f"No verified local image; run python -m arena.oss.install {spec['id']}"
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                reason = str(exc)
        rows.append({k: spec[k] for k in ('id', 'label', 'race')} | {
            'label': qualified_label(spec, policy),
            'kind': 'opensource', 'ready': reason is None,
            'reason': reason or 'Locked local image and SC2 prerequisites available',
        })
    return rows


async def play(directory, opponent_id, policy, scenario, *, source=None, metadata=None, participant_name=None):
    """Run a Terran Commander policy or sandboxed Developer BotAI against a locked OSS bot."""
    if (policy is None) == (source is None):
        raise ValueError('provide exactly one participant policy or worker source')
    spec = next((entry for entry in roster() if entry['id'] == opponent_id), None)
    if spec is None:
        raise ValueError(f'unknown open-source opponent: {opponent_id!r}')
    effective = dict(_host_preflight(scenario), opponent=opponent_id, race=f"Terran vs {spec['race']}")
    image = inspect_image(spec)
    _ensure_windows_sc2_dll_path()
    controller = CommanderController(policy) if source is None else None
    opponent = Opponent(spec, image, timeout=effective['worker_reply_seconds'])
    try:
        return await match(Path(directory), source=source, metadata=metadata, scenario=effective,
                           controllers=(controller, opponent), opponent_race=spec['race'],
                           player_names=(participant_name or (f'Bot-{digest(source)[:12]}' if source is not None
                                                              else policy.manifest_info()['model']), spec['label']))
    finally:
        await opponent.close()
