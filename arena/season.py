"""Season CLI (`python -m arena.season`) and league runner for LLM Commander."""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path
from urllib.parse import unquote, urlparse

from sc2.paths import Paths

from .runner import (
    COMPUTER_AI_BUILDS,
    COMPUTER_DIFFICULTIES,
    COMPUTER_RACES,
    ROOT,
    save,
    settings,
    utc,
)
from tracks.commander.baseline import BASELINE_NAME, ScriptedBaselineCommander
from tracks.commander.llm import ENV_NAME_RE, OpenAICompatibleCommander
from tracks.commander.runner import commander_scenario, run_commander_match

DEFAULT_CONFIG = ROOT / 'configs/season.json'
VALID_KINDS = ('blizzard', 'opensource', 'checkpoint', 'human')
AUTOMATED_GROUPS = ('blizzard', 'opensource', 'checkpoint')

SHA256_REV_RE = re.compile(r'^sha256:[0-9a-fA-F]{64}$')
HEX_COMMIT_RE = re.compile(r'^[0-9a-fA-F]{40}$')

MUTABLE_TOKENS = frozenset({
    'latest', 'current', 'main', 'master', 'head', 'dev', 'nightly', 'canary',
    'staging', 'prod', 'production', 'default', 'auto', 'rolling', 'edge',
    'next', 'stable', 'beta', 'alpha', 'snapshot', 'todo', 'tbd', 'placeholder',
    'changeme', 'example',
})
PLACEHOLDER_HOSTS = frozenset({'example.com', 'example.org', 'example.net', 'example.invalid'})


class SeasonLLMCommander(OpenAICompatibleCommander):
    """OpenAICompatibleCommander with immutable revision metadata for season manifests."""

    def __init__(
        self,
        *,
        model,
        base_url,
        api_key_env,
        weights_revision=None,
        checkpoint_id=None,
        lineage=None,
        temperature=0.0,
        max_tokens=1024,
        reasoning_effort=None,
    ):
        super().__init__(
            model=model,
            base_url=base_url,
            api_key_env=api_key_env,
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
        )
        self.weights_revision = weights_revision
        self.checkpoint_id = checkpoint_id
        self.lineage = lineage

    def manifest_info(self):
        info = super().manifest_info()
        del info['base_url']
        if self.weights_revision is not None:
            info['weights_revision'] = self.weights_revision
        if self.checkpoint_id is not None:
            info['checkpoint_id'] = self.checkpoint_id
        if self.lineage is not None:
            info['lineage'] = self.lineage
        return info

    async def decide(self, request):
        try:
            reply = await super().decide(request)
        except RuntimeError as exc:
            reason = str(exc)
            if reason.startswith('HTTP '):
                reason = reason.split(':', 1)[0]
            else:
                reason = reason.replace(self.base_url, '<endpoint>')
            raise RuntimeError(redact_secrets(reason, (self.api_key_env,))) from None
        reply['raw_payload'] = redact_secrets(reply['raw_payload'], (self.api_key_env,))
        return reply


def _configure_utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            try:
                stream.reconfigure(encoding='utf-8')
            except Exception:
                pass


def _collect_secrets(extra_env_names=()):
    names = {'SC2_API_KEY', 'SC2_COMMANDER_API_KEY', *extra_env_names}
    secrets = []
    for name in names:
        if isinstance(name, str) and ENV_NAME_RE.match(name):
            val = os.environ.get(name, '').strip()
            if len(val) >= 4:
                secrets.append(val)
    return secrets


def redact_secrets(text, extra_env_names=()):
    if not isinstance(text, str):
        return text
    out = text
    for secret in _collect_secrets(extra_env_names):
        if secret in out:
            out = out.replace(secret, '<REDACTED>')
    return out


def _rel_link(path, root=ROOT):
    if path is None:
        return None
    p = Path(path).resolve()
    r = Path(root).resolve()
    try:
        return p.relative_to(r).as_posix()
    except ValueError:
        return p.as_posix()


def _normalize_url(url, *, secret=''):
    if not isinstance(url, str) or not url.strip():
        return None, 'missing api_base'
    raw = url.strip()
    if any(ch.isspace() or ch in '<>{}\\?#' for ch in raw):
        return None, 'api_base must not contain query parameters, a fragment or invalid characters'
    try:
        parsed = urlparse(raw)
        port = parsed.port
    except ValueError:
        return None, 'api_base is not a valid URL'
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return None, 'api_base must be an http:// or https:// URL with a hostname'
    if parsed.username is not None or parsed.password is not None or (secret and secret in unquote(raw)):
        return None, 'api_base must not contain credentials'
    host = parsed.hostname
    if host in PLACEHOLDER_HOSTS or host.endswith(('.invalid', '.example')):
        return None, 'api_base uses a placeholder host'
    authority = f'[{host}]' if ':' in host else host
    if port is not None and port != (443 if parsed.scheme == 'https' else 80):
        authority += f':{port}'
    return f'{parsed.scheme}://{authority}{parsed.path.rstrip("/")}', None


def _tokens_of(value):
    return [tok for tok in re.split(r'[:@/_.\-\s]+', value.strip().lower()) if tok]


def _has_mutable_token(value):
    for tok in _tokens_of(value):
        if tok in MUTABLE_TOKENS:
            return tok
    return None


def _immutable_revision(value):
    if not isinstance(value, str):
        return None
    rev = value.strip().lower()
    if not (SHA256_REV_RE.fullmatch(rev) or HEX_COMMIT_RE.fullmatch(rev)):
        return None
    return rev


def _contains_secret(value, secret):
    return bool(secret and isinstance(value, str) and secret in value)

def load_season_config(config_path=None):
    path = Path(config_path) if config_path is not None else DEFAULT_CONFIG
    data = json.loads(path.read_text(encoding='utf-8'))
    if data.get('schema_version') != 'season_config.v1':
        raise ValueError(f'unsupported season config schema_version: {data.get("schema_version")!r}')
    return data


def _resolve_base_scenario(season_cfg):
    scen_cfg = season_cfg['scenario']
    base_path = Path(scen_cfg['base'])
    if not base_path.is_absolute():
        base_path = ROOT / base_path
    return json.loads(base_path.read_text(encoding='utf-8'))


def check_local_sc2_readiness(season_cfg):
    try:
        _, lock, _, _ = settings(_resolve_base_scenario(season_cfg))
        build = lock['client']['base_build']
        executable = Paths.BASE / 'Versions' / f'Base{build}' / 'SC2_x64.exe'
        if not executable.is_file():
            return False, f'SC2 client executable not found: {executable}'
    except SystemExit:
        return False, 'SC2 installation not available; check SC2PATH and the pinned client build'
    except (OSError, KeyError, ValueError, RuntimeError) as exc:
        return False, f'environment/scenario check failed: {exc}'
    return True, None


def inspect_participant(season_cfg, *, baseline=False):
    if baseline:
        return {
            'mode': 'baseline',
            'kind': 'scripted_baseline',
            'model': BASELINE_NAME,
            'base_url': None,
            'api_key_env': None,
            'api_key_present': None,
            'weights_revision': None,
            'ready': True,
            'reason': None,
        }
    p_cfg = season_cfg['participant']
    model_env = p_cfg.get('model_env', 'SC2_MODEL')
    base_env = p_cfg.get('api_base_env', 'SC2_API_BASE')
    key_env = p_cfg.get('api_key_env', 'SC2_API_KEY')
    rev_env = p_cfg.get('revision_env', 'SC2_MODEL_REVISION')

    model = os.environ.get(model_env, '').strip()
    api_base_raw = os.environ.get(base_env, '').strip()
    key = os.environ.get(key_env, '').strip()
    revision = os.environ.get(rev_env, '').strip() or None

    reasons = []
    if not model:
        reasons.append(f'missing {model_env}')
    if _contains_secret(model, key) or _contains_secret(revision, key):
        model = revision = None
        reasons.append('model and revision must not contain credentials')
    norm_base, base_err = _normalize_url(api_base_raw, secret=key) if api_base_raw else (None, f'missing {base_env}')
    if base_err:
        reasons.append(f'{base_env}: {base_err}' if api_base_raw else base_err)
    if not isinstance(key_env, str) or not ENV_NAME_RE.match(key_env):
        reasons.append('invalid participant api_key_env name')
    elif not key:
        reasons.append(f'missing {key_env}')

    return {
        'mode': 'llm',
        'kind': 'openai_compatible',
        'model': model or None,
        'base_url': norm_base,
        'api_key_env': key_env,
        'api_key_present': bool(key),
        'weights_revision': revision,
        'temperature': float(p_cfg.get('temperature', 0.0)),
        'max_tokens': int(p_cfg.get('max_tokens', 1024)),
        'reasoning_effort': p_cfg.get('reasoning_effort'),
        'ready': not reasons,
        'reason': '; '.join(reasons) if reasons else None,
    }


def build_participant_policy(season_cfg, *, baseline=False):
    info = inspect_participant(season_cfg, baseline=baseline)
    if not info['ready']:
        raise RuntimeError(f"main participant not ready: {info['reason']}")
    if baseline:
        return ScriptedBaselineCommander(name=BASELINE_NAME)
    return SeasonLLMCommander(
        model=info['model'],
        base_url=info['base_url'],
        api_key_env=info['api_key_env'],
        weights_revision=info['weights_revision'],
        temperature=info['temperature'],
        max_tokens=info['max_tokens'],
        reasoning_effort=info['reasoning_effort'],
    )


def build_blizzard_entries(season_cfg, *, sc2_ready, sc2_reason):
    blizz_cfg = season_cfg['blizzard']
    races = list(blizz_cfg['races'])
    difficulties = list(blizz_cfg['difficulties'])
    ai_build = blizz_cfg.get('ai_build', 'RandomBuild')
    if races != ['Terran', 'Zerg', 'Protoss']:
        raise ValueError(f'blizzard races must be Terran/Zerg/Protoss, got {races!r}')
    if difficulties != list(COMPUTER_DIFFICULTIES.keys()):
        raise ValueError(f'blizzard difficulties must be VeryEasy..VeryHard, got {difficulties!r}')
    if ai_build not in COMPUTER_AI_BUILDS:
        raise ValueError(f'unsupported blizzard ai_build: {ai_build!r}')

    entries = []
    for race in races:
        if race not in COMPUTER_RACES:
            raise ValueError(f'invalid Blizzard race: {race!r}')
        for diff in difficulties:
            entries.append({
                'id': f'blizzard-{race.lower()}-{diff.lower()}',
                'label': f'Blizzard AI ({race} / {diff})',
                'kind': 'blizzard',
                'ready': bool(sc2_ready),
                'reason': None if sc2_ready else sc2_reason,
                'race': race,
                'difficulty': diff,
                'ai_build': ai_build,
            })
    return entries


def build_opensource_entries(*, sc2_ready, sc2_reason):
    try:
        mod = importlib.import_module('arena.oss_roster')
        rows = mod.entries()
        if not isinstance(rows, list) or not rows:
            raise ValueError('entries() must return a non-empty list')
        if not callable(getattr(mod, 'play', None)):
            raise ValueError('play() is missing')
        for row in rows:
            if (not isinstance(row, dict)
                    or not isinstance(row.get('id'), str) or not row['id'].strip()
                    or not isinstance(row.get('label'), str) or not row['label'].strip()
                    or row.get('kind') not in (None, 'opensource')
                    or not isinstance(row.get('ready'), bool)):
                raise ValueError('entries() has an invalid opponent record')
    except Exception as exc:
        return [{
            'id': 'opensource-roster-unavailable',
            'label': 'Open-source bots (roster unavailable)',
            'kind': 'opensource',
            'ready': False,
            'reason': f'arena.oss_roster: {type(exc).__name__}: {redact_secrets(str(exc))}',
        }], None

    return [
        row | {
            'kind': 'opensource',
            'ready': row['ready'] and sc2_ready,
            'reason': (row.get('reason') or 'open-source opponent is not ready') if not row['ready'] else sc2_reason,
        }
        for row in rows
    ], mod


def resolve_checkpoints_config_path(season_cfg, explicit_path=None):
    if explicit_path is not None:
        p = Path(explicit_path)
        return p if p.is_absolute() else (ROOT / p)
    ck_cfg = season_cfg['checkpoints']
    env_name = ck_cfg.get('config_env', 'SC2_SEASON_CHECKPOINTS_CONFIG')
    env_val = os.environ.get(env_name, '').strip()
    if env_val:
        p = Path(env_val)
        return p if p.is_absolute() else (ROOT / p)
    rel = Path(ck_cfg['config_path'])
    return rel if rel.is_absolute() else (ROOT / rel)


def build_checkpoint_entries(season_cfg, *, participant_info, sc2_ready, sc2_reason, checkpoints_config_path=None):
    config = season_cfg['checkpoints']
    path = resolve_checkpoints_config_path(season_cfg, explicit_path=checkpoints_config_path)
    slots = {slot['id']: slot for slot in config['slots']}
    entries = [slot | {'kind': 'checkpoint', 'ready': False, 'reason': None} for slot in slots.values()]

    def unavailable(reason):
        for entry in entries:
            entry['reason'] = reason
        return entries, {}, path

    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return unavailable(
            f'historical Commander weights not configured: create private {config["config_path"]} '
            f'or set {config["config_env"]}'
        )
    except (OSError, ValueError):
        return unavailable('private checkpoint config could not be read as UTF-8 JSON')
    if not isinstance(data, dict) or data.get('schema_version') != 'season_checkpoints.v1':
        return unavailable('checkpoint config must declare schema_version="season_checkpoints.v1"')
    rows = data.get('checkpoints')
    if not isinstance(rows, list) or len(rows) != len(slots):
        return unavailable(f'expected exactly {len(slots)} historical Commander weight checkpoints')
    if any(not isinstance(row, dict) or not isinstance(row.get('id'), str) for row in rows):
        return unavailable('each checkpoint entry must be an object with a string id')
    by_id = {row['id']: row for row in rows}
    if by_id.keys() != slots.keys():
        return unavailable(f'expected unique checkpoint ids: {", ".join(slots)}')

    configs = {}
    revisions = {}
    endpoints = {}
    reasons = {cid: [] for cid in slots}
    allowed_fields = {'id', 'lineage', 'weights_revision', 'model', 'api_base', 'api_key_env'}
    main_revision = _immutable_revision(participant_info['weights_revision'])
    for cid, row in by_id.items():
        errors = reasons[cid]
        if row.keys() - allowed_fields:
            errors.append('unknown checkpoint fields; declare LLM weights and api_key_env, not bots or secrets')
        if row.get('lineage') != config['required_lineage']:
            errors.append('lineage must be own_commander_weights')

        key_env = row.get('api_key_env')
        key = ''
        if not isinstance(key_env, str) or not ENV_NAME_RE.fullmatch(key_env):
            errors.append('missing or invalid api_key_env')
        else:
            key = os.environ.get(key_env, '').strip()
            if not key:
                errors.append(f'missing API key in environment variable {key_env}')

        revision = _immutable_revision(row.get('weights_revision'))
        if not revision or _contains_secret(revision, key):
            errors.append('weights_revision must be an immutable SHA-256 digest or full 40-hex commit SHA')
        else:
            revisions.setdefault(revision, []).append(cid)
            if revision == main_revision:
                errors.append('weights_revision duplicates main participant')

        model = row.get('model')
        model = model.strip() if isinstance(model, str) else ''
        if not model or _contains_secret(model, key):
            errors.append('missing model or model contains credentials')
        elif _has_mutable_token(model):
            errors.append('model must be pinned, not a mutable alias or placeholder')

        endpoint, error = _normalize_url(row.get('api_base'), secret=key)
        if error:
            errors.append(error)
        else:
            endpoints.setdefault(endpoint, []).append(cid)
            if endpoint == participant_info['base_url'] and model == participant_info['model']:
                errors.append('endpoint and model duplicate main participant')
        if not sc2_ready:
            errors.append(sc2_reason)

        configs[cid] = {
            'id': cid, 'lineage': config['required_lineage'], 'weights_revision': revision,
            'model': model, 'api_base': endpoint, 'api_key_env': key_env,
        }

    for field, values in (('immutable weights_revision', revisions), ('endpoint', endpoints)):
        for ids in values.values():
            if len(ids) > 1:
                for cid in ids:
                    reasons[cid].append(f'duplicate checkpoint {field}')
    for entry in entries:
        cid = entry['id']
        if reasons[cid]:
            entry['reason'] = '; '.join(reasons[cid])
            del configs[cid]
        else:
            entry.update(ready=True, weights_revision=configs[cid]['weights_revision'])
    return entries, configs, path


def build_human_entry(season_cfg, *, sc2_ready, sc2_reason):
    h_cfg = season_cfg['human']
    hid = h_cfg['id']
    label = h_cfg['label']
    try:
        mod = importlib.import_module('arena.human_match')
    except Exception as exc:
        return {
            'id': hid,
            'label': label,
            'kind': 'human',
            'ready': False,
            'reason': f'arena.human_match unavailable: {type(exc).__name__}: {exc}',
        }, None

    play_fn = getattr(mod, 'play', None)
    if not callable(play_fn):
        return {
            'id': hid,
            'label': label,
            'kind': 'human',
            'ready': False,
            'reason': 'arena.human_match.play() is missing',
        }, mod

    if not sc2_ready:
        return {
            'id': hid,
            'label': label,
            'kind': 'human',
            'ready': False,
            'reason': sc2_reason,
        }, mod

    return {
        'id': hid,
        'label': label,
        'kind': 'human',
        'ready': True,
        'reason': None,
    }, mod


def build_catalog(
    *,
    baseline=False,
    config_path=None,
    checkpoints_config_path=None,
):
    season_cfg = load_season_config(config_path)
    sc2_ready, sc2_reason = check_local_sc2_readiness(season_cfg)
    participant = inspect_participant(season_cfg, baseline=baseline)

    blizzard = build_blizzard_entries(season_cfg, sc2_ready=sc2_ready, sc2_reason=sc2_reason)
    opensource, oss_mod = build_opensource_entries(sc2_ready=sc2_ready, sc2_reason=sc2_reason)
    checkpoints, ckpt_configs, ckpt_path = build_checkpoint_entries(
        season_cfg,
        participant_info=participant,
        sc2_ready=sc2_ready,
        sc2_reason=sc2_reason,
        checkpoints_config_path=checkpoints_config_path,
    )
    human_entry, human_mod = build_human_entry(season_cfg, sc2_ready=sc2_ready, sc2_reason=sc2_reason)

    opponents = blizzard + opensource + checkpoints + [human_entry]

    # Guard against accidental duplicate IDs across groups
    seen = {}
    for idx, opp in enumerate(opponents):
        seen.setdefault(opp['id'], []).append(idx)
    for dup_id, idxs in seen.items():
        if len(idxs) > 1:
            for idx in idxs:
                opponents[idx]['ready'] = False
                prev = opponents[idx].get('reason')
                msg = f'duplicate opponent id across catalog: {dup_id}'
                opponents[idx]['reason'] = f'{prev}; {msg}' if prev else msg
                ckpt_configs.pop(dup_id, None)

    groups = {}
    for kind in VALID_KINDS:
        items = [o for o in opponents if o['kind'] == kind]
        groups[kind] = {
            'total': len(items),
            'ready': sum(1 for o in items if o['ready']),
            'unavailable': sum(1 for o in items if not o['ready']),
        }

    catalog = {
        'schema_version': 'season_catalog.v1',
        'season_id': season_cfg['id'],
        'mode': 'baseline' if baseline else 'llm',
        'participant': {
            'kind': participant['kind'],
            'model': participant['model'],
            'api_key_env': participant['api_key_env'],
            'api_key_present': participant['api_key_present'],
            'weights_revision': participant['weights_revision'],
            'ready': participant['ready'],
            'reason': participant['reason'],
        },
        'checkpoints_config': _rel_link(ckpt_path),
        'groups': groups,
        'opponents': opponents,
    }
    runtime = {
        'season_cfg': season_cfg,
        'participant': participant,
        'oss_mod': oss_mod,
        'human_mod': human_mod,
        'ckpt_configs': ckpt_configs,
    }
    return catalog, runtime


def validate_new_run_dir(run_path, *, runs_root=None):
    base_runs = Path(runs_root).resolve() if runs_root is not None else (ROOT / 'runs').resolve()
    raw = ROOT / Path(run_path)
    resolved = raw.resolve()
    if resolved == base_runs or base_runs not in resolved.parents:
        raise ValueError(f'--run path must be a new job directory under {base_runs.as_posix()}, got {resolved.as_posix()}')
    if resolved.exists() or raw.is_symlink():
        raise ValueError(f'--run path already exists: {resolved.as_posix()}')
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def _make_scenario(season_cfg, *, opponent_label, race=None, seed=None, max_game_loop=None):
    scen_cfg = season_cfg['scenario']
    base_scen = _resolve_base_scenario(season_cfg)
    scen = commander_scenario(
        base_scen,
        seed=scen_cfg['seed'] if seed is None else int(seed),
        max_game_loop=scen_cfg['max_game_loop'] if max_game_loop is None else int(max_game_loop),
        match_timeout_seconds=scen_cfg['match_timeout_seconds'],
        opponent_label=opponent_label,
        race=race,
    )
    scen['step_loops'] = int(scen_cfg.get('step_loops', scen['step_loops']))
    return scen


def _resolve_match_links(match_dir, match_result, *, root=ROOT):
    match_dir = Path(match_dir)
    result_file = match_dir / 'result.json'
    manifest_file = match_dir / 'manifest.json'
    replay_field = match_result.get('replay') if isinstance(match_result, dict) else None
    replay_file = None
    if isinstance(replay_field, str) and replay_field.strip():
        cand = Path(replay_field)
        if not cand.is_absolute():
            cand = match_dir / cand
        if cand.is_file():
            replay_file = cand
    elif (match_dir / 'match.SC2Replay').is_file():
        replay_file = match_dir / 'match.SC2Replay'

    return {
        'run_dir': _rel_link(match_dir, root=root),
        'result': _rel_link(result_file, root=root) if result_file.is_file() else None,
        'replay': _rel_link(replay_file, root=root) if replay_file is not None else None,
        'manifest': _rel_link(manifest_file, root=root) if manifest_file.is_file() else None,
    }


async def _execute_single_opponent(
    match_dir,
    opponent,
    runtime,
    *,
    baseline=False,
    seed=None,
    max_game_loop=None,
    mirror=False,
):
    season_cfg = runtime['season_cfg']
    scen_cfg = season_cfg['scenario']
    policy_a = build_participant_policy(season_cfg, baseline=baseline)
    decision_interval = int(scen_cfg.get('decision_interval_loops', 336))
    decision_deadline = float(scen_cfg.get('decision_deadline_seconds', 120.0))

    kind = opponent['kind']
    metadata = {
        'season_id': season_cfg['id'],
        'mode': 'baseline' if baseline else 'llm',
        'opponent_id': opponent['id'],
        'opponent_kind': kind,
        'opponent_label': opponent['label'],
    }

    if kind == 'blizzard':
        comp_spec = {
            'race': opponent['race'],
            'difficulty': opponent['difficulty'],
            'ai_build': opponent.get('ai_build', 'RandomBuild'),
            'player_name': opponent['label'],
        }
        scenario = _make_scenario(
            season_cfg,
            opponent_label=opponent['id'],
            race=f"Terran vs {opponent['race']}",
            seed=seed,
            max_game_loop=max_game_loop,
        )
        return await run_commander_match(
            match_dir,
            policy_a=policy_a,
            computer_opponent=comp_spec,
            mirror=mirror,
            scenario=scenario,
            metadata=metadata,
            decision_interval_loops=decision_interval,
            decision_deadline_seconds=decision_deadline,
        )

    if kind == 'checkpoint':
        ck = runtime['ckpt_configs'][opponent['id']]
        policy_b = SeasonLLMCommander(
            model=ck['model'],
            base_url=ck['api_base'],
            api_key_env=ck['api_key_env'],
            weights_revision=ck['weights_revision'],
            checkpoint_id=ck['id'],
            lineage=ck['lineage'],
        )
        scenario = _make_scenario(
            season_cfg,
            opponent_label=opponent['id'],
            race='Terran vs Terran',
            seed=seed,
            max_game_loop=max_game_loop,
        )
        return await run_commander_match(
            match_dir,
            policy_a=policy_a,
            policy_b=policy_b,
            mirror=mirror,
            scenario=scenario,
            metadata=metadata,
            decision_interval_loops=decision_interval,
            decision_deadline_seconds=decision_deadline,
        )

    if kind == 'opensource':
        oss_mod = runtime['oss_mod']
        if oss_mod is None or not callable(getattr(oss_mod, 'play', None)):
            raise RuntimeError('arena.oss_roster.play is not available')
        scenario = _make_scenario(
            season_cfg,
            opponent_label=opponent['id'],
            seed=seed,
            max_game_loop=max_game_loop,
        )
        return await oss_mod.play(match_dir, opponent['id'], policy_a, scenario)

    if kind == 'human':
        human_mod = runtime['human_mod']
        if human_mod is None or not callable(getattr(human_mod, 'play', None)):
            raise RuntimeError('arena.human_match.play is not available')
        scenario = _make_scenario(
            season_cfg,
            opponent_label=opponent['id'],
            seed=seed,
            max_game_loop=max_game_loop,
        )
        return await human_mod.play(match_dir, policy_a, scenario)

    raise ValueError(f'unsupported opponent kind: {kind!r}')


async def run_play(
    opponent_id,
    run_path,
    *,
    baseline=False,
    seed=None,
    max_game_loop=None,
    mirror=False,
    config_path=None,
    checkpoints_config_path=None,
    runs_root=None,
):
    run_dir = validate_new_run_dir(run_path, runs_root=runs_root)
    catalog, runtime = build_catalog(
        baseline=baseline,
        config_path=config_path,
        checkpoints_config_path=checkpoints_config_path,
    )
    extra_env_names = [ck['api_key_env'] for ck in runtime['ckpt_configs'].values() if ck.get('api_key_env')]
    opponents_by_id = {o['id']: o for o in catalog['opponents']}
    opponent = opponents_by_id.get(opponent_id)

    preflight_errors = []
    if not catalog['participant']['ready']:
        preflight_errors.append(f"participant: {catalog['participant']['reason']}")
    if opponent is None:
        preflight_errors.append(f'unknown opponent id: {opponent_id!r}')
    elif not opponent['ready']:
        preflight_errors.append(f"opponent {opponent_id}: {opponent['reason']}")

    if preflight_errors:
        reason = redact_secrets('; '.join(preflight_errors), extra_env_names)
        run_dir.mkdir(parents=True)
        failure_record = {
            'match_id': run_dir.name,
            'status': 'preflight_failed',
            'outcome': None,
            'reason': reason,
            'game_loop': None,
            'replay': None,
            'finished_at': utc(),
        }
        save(run_dir / 'result.json', failure_record)
        links = _resolve_match_links(run_dir, failure_record)
        return {
            'schema_version': 'season_play.v1',
            'season_id': catalog['season_id'],
            'mode': catalog['mode'],
            'opponent': {
                'id': opponent['id'],
                'label': opponent['label'],
                'kind': opponent['kind'],
            } if opponent is not None else {'id': opponent_id, 'label': None, 'kind': None},
            'status': 'preflight_failed',
            'outcome': None,
            'reason': reason,
            'game_loop': None,
            'run_dir': links['run_dir'],
            'result': links['result'],
            'replay': None,
            'manifest': links['manifest'],
            'result_path': links['result'],
            'replay_path': None,
            'manifest_path': links['manifest'],
        }

    try:
        raw_result = await _execute_single_opponent(
            run_dir,
            opponent,
            runtime,
            baseline=baseline,
            seed=seed,
            max_game_loop=max_game_loop,
            mirror=mirror,
        )
    except Exception as exc:
        if isinstance(exc, FileExistsError) and exc.filename and Path(exc.filename) == run_dir:
            raise ValueError(f'--run path already exists: {run_dir.as_posix()}') from None
        reason = redact_secrets(f'{type(exc).__name__}: {exc}', extra_env_names)
        run_dir.mkdir(parents=True, exist_ok=True)
        raw_result = {
            'match_id': run_dir.name,
            'status': 'arena_error',
            'outcome': None,
            'reason': reason,
            'game_loop': None,
            'replay': None,
            'finished_at': utc(),
        }
        if not (run_dir / 'result.json').is_file():
            save(run_dir / 'result.json', raw_result)

    if not isinstance(raw_result, dict):
        raw_result = {
            'match_id': run_dir.name,
            'status': 'arena_error',
            'outcome': None,
            'reason': f'unexpected match result type: {type(raw_result).__name__}',
            'game_loop': None,
            'replay': None,
            'finished_at': utc(),
        }

    if not (run_dir / 'result.json').is_file():
        run_dir.mkdir(parents=True, exist_ok=True)
        save(run_dir / 'result.json', raw_result)

    status = raw_result.get('status') or 'arena_error'
    outcome = raw_result.get('outcome') if status in ('completed', 'participant_error') else None
    reason = redact_secrets(raw_result.get('reason'), extra_env_names)
    links = _resolve_match_links(run_dir, raw_result)

    return {
        'schema_version': 'season_play.v1',
        'season_id': catalog['season_id'],
        'mode': catalog['mode'],
        'opponent': {
            'id': opponent['id'],
            'label': opponent['label'],
            'kind': opponent['kind'],
        },
        'status': status,
        'outcome': outcome,
        'reason': reason,
        'game_loop': raw_result.get('game_loop'),
        'run_dir': links['run_dir'],
        'result': links['result'],
        'replay': links['replay'],
        'manifest': links['manifest'],
        'result_path': links['result'],
        'replay_path': links['replay'],
        'manifest_path': links['manifest'],
    }


def _empty_group_stats(total):
    return {
        'wins': 0,
        'draws': 0,
        'losses': 0,
        'played': 0,
        'total': int(total),
        'arena_errors': 0,
        'skipped': 0,
        'technical_wins': 0,
        'technical_losses': 0,
        'points': 0.0,
        'score_fraction': None,
        'complete': False,
    }


def score_match_record(record):
    """Classify one match record for series standings. Arena errors and skips award 0 points."""
    status = record.get('status')
    outcome = record.get('outcome')
    if status in ('completed', 'participant_error') and outcome in ('win', 'draw', 'loss'):
        pts = {'win': 1.0, 'draw': 0.5, 'loss': 0.0}[outcome]
        return {
            'counted': True,
            'outcome': outcome,
            'points': pts,
            'arena_error': False,
            'skipped': False,
            'technical_win': status == 'participant_error' and outcome == 'win',
            'technical_loss': status == 'participant_error' and outcome == 'loss',
        }
    is_skipped = status in ('skipped_unavailable', 'not_started', 'preflight_failed')
    return {
        'counted': False,
        'outcome': None,
        'points': 0.0,
        'arena_error': not is_skipped,
        'skipped': is_skipped,
        'technical_win': False,
        'technical_loss': False,
    }


def summarize_series_matches(planned_opponents, match_records, *, preflight_passed):
    by_group_total = {g: 0 for g in AUTOMATED_GROUPS}
    for opp in planned_opponents:
        by_group_total[opp['kind']] = by_group_total.get(opp['kind'], 0) + 1

    groups = {g: _empty_group_stats(by_group_total.get(g, 0)) for g in AUTOMATED_GROUPS}
    overall = _empty_group_stats(len(planned_opponents))

    for rec in match_records:
        kind = rec['kind']
        g_stats = groups.setdefault(kind, _empty_group_stats(0))
        scored = score_match_record(rec)
        for bucket in (g_stats, overall):
            if scored['counted']:
                bucket['played'] += 1
                if scored['outcome'] == 'win':
                    bucket['wins'] += 1
                elif scored['outcome'] == 'draw':
                    bucket['draws'] += 1
                elif scored['outcome'] == 'loss':
                    bucket['losses'] += 1
                bucket['points'] = round(bucket['points'] + scored['points'], 4)
                if scored['technical_win']:
                    bucket['technical_wins'] += 1
                if scored['technical_loss']:
                    bucket['technical_losses'] += 1
            elif scored['skipped']:
                bucket['skipped'] += 1
            else:
                bucket['arena_errors'] += 1

    # Any planned opponent without a recorded match yet counts as unplayed (not complete)
    for bucket in (*groups.values(), overall):
        complete = (
            bool(preflight_passed)
            and bucket['total'] > 0
            and bucket['played'] == bucket['total']
            and bucket['arena_errors'] == 0
            and bucket['skipped'] == 0
        )
        bucket['complete'] = complete
        bucket['score_fraction'] = round(bucket['points'] / bucket['total'], 6) if complete else None

    overall_complete = (
        overall['complete']
        and all(groups[g]['complete'] for g in AUTOMATED_GROUPS if groups[g]['total'] > 0)
        and len(match_records) == len(planned_opponents)
    )
    overall['complete'] = overall_complete
    if not overall_complete:
        overall['score_fraction'] = None
    return overall, groups


def _safe_slug(value):
    return re.sub(r'[^a-zA-Z0-9_.-]+', '_', str(value)).strip('_') or 'opponent'


async def run_series(
    run_path,
    *,
    baseline=False,
    seed=None,
    max_game_loop=None,
    mirror=False,
    config_path=None,
    checkpoints_config_path=None,
    runs_root=None,
):
    run_dir = validate_new_run_dir(run_path, runs_root=runs_root)
    started_at = utc()
    catalog, runtime = build_catalog(
        baseline=baseline,
        config_path=config_path,
        checkpoints_config_path=checkpoints_config_path,
    )
    extra_env_names = [ck['api_key_env'] for ck in runtime['ckpt_configs'].values() if ck.get('api_key_env')]

    automated = [o for o in catalog['opponents'] if o['kind'] != 'human']
    excluded = [o['id'] for o in catalog['opponents'] if o['kind'] == 'human']

    preflight_failures = []
    if not catalog['participant']['ready']:
        preflight_failures.append({
            'id': 'participant',
            'kind': 'participant',
            'ready': False,
            'reason': redact_secrets(catalog['participant']['reason'], extra_env_names),
        })
    for opp in automated:
        if not opp['ready']:
            preflight_failures.append({
                'id': opp['id'],
                'kind': opp['kind'],
                'ready': False,
                'reason': redact_secrets(opp['reason'], extra_env_names),
            })

    run_dir.mkdir(parents=True)
    series_file = run_dir / 'series.json'
    result_file = run_dir / 'result.json'

    def _build_report(status, reason, match_records, finished_at, preflight_ok):
        overall, groups = summarize_series_matches(automated, match_records, preflight_passed=preflight_ok)
        return {
            'schema_version': 'season_series.v1',
            'season_id': catalog['season_id'],
            'mode': catalog['mode'],
            'participant': catalog['participant'],
            'run_dir': _rel_link(run_dir),
            'result': _rel_link(result_file),
            'series_report': _rel_link(series_file),
            'result_path': _rel_link(result_file),
            'started_at': started_at,
            'finished_at': finished_at,
            'excluded_opponents': excluded,
            'status': status,
            'complete': overall['complete'],
            'reason': reason,
            'preflight': {
                'passed': preflight_ok,
                'checked_count': len(automated) + 1,
                'failures': preflight_failures,
            },
            'overall': overall,
            'groups': groups,
            'matches': match_records,
        }

    if preflight_failures:
        skipped_records = [
            {
                'index': idx + 1,
                'opponent_id': opp['id'],
                'opponent_label': opp['label'],
                'kind': opp['kind'],
                'status': 'skipped_unavailable' if not opp['ready'] else 'not_started',
                'outcome': None,
                'points': 0.0,
                'counted': False,
                'reason': redact_secrets(opp['reason'], extra_env_names) if not opp['ready'] else 'series aborted during preflight',
                'game_loop': None,
                'match_dir': None,
                'result': None,
                'replay': None,
                'manifest': None,
            }
            for idx, opp in enumerate(automated)
        ]
        reason = f'preflight failed: {len(preflight_failures)} unavailable participant(s)/opponent(s)'
        report = _build_report('preflight_failed', reason, skipped_records, utc(), preflight_ok=False)
        save(series_file, report)
        save(result_file, report)
        return report

    matches_root = run_dir / 'matches'
    matches_root.mkdir(parents=True, exist_ok=True)
    match_records = []

    for idx, opp in enumerate(automated):
        match_dir = matches_root / f'{idx + 1:03d}-{_safe_slug(opp["id"])}'
        try:
            raw_result = await _execute_single_opponent(
                match_dir,
                opp,
                runtime,
                baseline=baseline,
                seed=seed,
                max_game_loop=max_game_loop,
                mirror=mirror,
            )
        except Exception as exc:
            err_msg = redact_secrets(f'{type(exc).__name__}: {exc}', extra_env_names)
            match_dir.mkdir(parents=True, exist_ok=True)
            raw_result = {
                'match_id': match_dir.name,
                'status': 'arena_error',
                'outcome': None,
                'reason': err_msg,
                'game_loop': None,
                'replay': None,
                'finished_at': utc(),
            }
            if not (match_dir / 'result.json').is_file():
                save(match_dir / 'result.json', raw_result)

        if not isinstance(raw_result, dict):
            raw_result = {
                'match_id': match_dir.name,
                'status': 'arena_error',
                'outcome': None,
                'reason': f'unexpected match result type: {type(raw_result).__name__}',
                'game_loop': None,
                'replay': None,
                'finished_at': utc(),
            }
        if not (match_dir / 'result.json').is_file():
            match_dir.mkdir(parents=True, exist_ok=True)
            save(match_dir / 'result.json', raw_result)

        status = raw_result.get('status') or 'arena_error'
        scored = score_match_record({'status': status, 'outcome': raw_result.get('outcome')})
        links = _resolve_match_links(match_dir, raw_result)
        record = {
            'index': idx + 1,
            'opponent_id': opp['id'],
            'opponent_label': opp['label'],
            'kind': opp['kind'],
            'status': status,
            'outcome': scored['outcome'],
            'points': scored['points'],
            'counted': scored['counted'],
            'reason': redact_secrets(raw_result.get('reason'), extra_env_names),
            'game_loop': raw_result.get('game_loop'),
            'match_dir': links['run_dir'],
            'result': links['result'],
            'replay': links['replay'],
            'manifest': links['manifest'],
        }
        match_records.append(record)

        # Persist incremental progress after every match
        interim = _build_report('running', 'series_in_progress', list(match_records), None, preflight_ok=True)
        save(series_file, interim)
        save(result_file, interim)

    final_overall, _ = summarize_series_matches(automated, match_records, preflight_passed=True)
    if final_overall['complete']:
        final_status, final_reason = 'completed', 'all_automated_matches_completed'
    else:
        final_status = 'incomplete'
        final_reason = (
            f"series incomplete: played={final_overall['played']}/{final_overall['total']}, "
            f"arena_errors={final_overall['arena_errors']}, skipped={final_overall['skipped']}"
        )

    report = _build_report(final_status, final_reason, match_records, utc(), preflight_ok=True)
    save(series_file, report)
    save(result_file, report)
    return report


def _emit_json(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, allow_nan=False) + '\n')
    sys.stdout.flush()


def build_parser():
    parser = argparse.ArgumentParser(
        prog='python -m arena.season',
        description='LLM Commander season catalog, single-match play, and automated series runner.',
    )
    sub = parser.add_subparsers(dest='command', required=True)

    p_cat = sub.add_parser('catalog', help='Print season opponent catalog and readiness as a single JSON object.')
    p_cat.add_argument('--baseline', action='store_true', help='Use scripted calibration baseline instead of LLM Commander.')
    p_cat.add_argument('--config', type=Path, default=None, help='Path to season config JSON.')
    p_cat.add_argument('--checkpoints-config', type=Path, default=None, help='Path to private operator checkpoints config JSON.')

    p_play = sub.add_parser('play', help='Play a single match against one explicitly selected ready opponent.')
    p_play.add_argument('--opponent', required=True, help='Opponent ID from catalog.')
    p_play.add_argument('--run', required=True, type=Path, help='New job directory path under runs/.')
    p_play.add_argument('--baseline', action='store_true', help='Use scripted calibration baseline instead of LLM Commander.')
    p_play.add_argument('--seed', type=int, default=None, help='Override scenario seed.')
    p_play.add_argument('--max-game-loop', type=int, default=None, help='Override max game loop.')
    p_play.add_argument('--mirror', action='store_true', help='Mirror start/slot order when supported.')
    p_play.add_argument('--config', type=Path, default=None, help='Path to season config JSON.')
    p_play.add_argument('--checkpoints-config', type=Path, default=None, help='Path to private operator checkpoints config JSON.')

    p_series = sub.add_parser('series', help='Run the full automated season panel (excludes human) with strict preflight.')
    p_series.add_argument('--run', required=True, type=Path, help='New job directory path under runs/.')
    p_series.add_argument('--baseline', action='store_true', help='Use scripted calibration baseline instead of LLM Commander.')
    p_series.add_argument('--seed', type=int, default=None, help='Override scenario seed.')
    p_series.add_argument('--max-game-loop', type=int, default=None, help='Override max game loop.')
    p_series.add_argument('--mirror', action='store_true', help='Mirror start/slot order when supported.')
    p_series.add_argument('--config', type=Path, default=None, help='Path to season config JSON.')
    p_series.add_argument('--checkpoints-config', type=Path, default=None, help='Path to private operator checkpoints config JSON.')

    return parser


def main(argv=None):
    _configure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == 'catalog':
        with redirect_stdout(sys.stderr):
            catalog, _ = build_catalog(
                baseline=args.baseline,
                config_path=args.config,
                checkpoints_config_path=args.checkpoints_config,
            )
        _emit_json(catalog)
        return 0

    if args.command == 'play':
        try:
            payload = asyncio.run(run_play(
                args.opponent,
                args.run,
                baseline=args.baseline,
                seed=args.seed,
                max_game_loop=args.max_game_loop,
                mirror=args.mirror,
                config_path=args.config,
                checkpoints_config_path=args.checkpoints_config,
            ))
        except ValueError as exc:
            _emit_json({
                'schema_version': 'season_play.v1',
                'status': 'invalid_arguments',
                'outcome': None,
                'reason': redact_secrets(str(exc)),
                'result': None,
                'replay': None,
            })
            return 2
        _emit_json(payload)
        return 0 if payload['status'] == 'completed' else 1

    if args.command == 'series':
        try:
            report = asyncio.run(run_series(
                args.run,
                baseline=args.baseline,
                seed=args.seed,
                max_game_loop=args.max_game_loop,
                mirror=args.mirror,
                config_path=args.config,
                checkpoints_config_path=args.checkpoints_config,
            ))
        except ValueError as exc:
            _emit_json({
                'schema_version': 'season_series.v1',
                'status': 'invalid_arguments',
                'complete': False,
                'reason': redact_secrets(str(exc)),
                'result': None,
            })
            return 2
        _emit_json(report)
        return 0 if report['complete'] else 1

    parser.error(f'unknown command: {args.command}')
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
