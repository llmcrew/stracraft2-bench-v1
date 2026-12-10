"""Commander match launcher reusing arena.runner lockstep referee."""
import argparse
import asyncio
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

from sc2.paths import Paths

from arena.runner import match, settings
from .baseline import ScriptedBaselineCommander
from .controller import CommanderController
from .llm import OpenAICompatibleCommander
from .schema import (
    DECISION_INTERVAL_LOOPS,
    DEFAULT_DECISION_DEADLINE_SECONDS,
    MAX_GAME_LOOP,
    STEP_LOOPS,
)


def _ensure_windows_sc2_dll_path():
    if os.name != 'nt':
        return
    support_dir = str(Paths.CWD)
    parts = os.environ.get('PATH', '').split(os.pathsep)
    if support_dir not in parts:
        os.environ['PATH'] = support_dir + os.pathsep + os.environ.get('PATH', '')


def _maybe_reexec_on_default_desktop():
    """If spawned inside a headless exebox desktop on Windows, re-exec on WinSta0\\Default so SC2 D3D9 can attach."""
    if os.name != 'nt' or os.environ.get('_SC2_COMMANDER_DEFAULT_DESKTOP') == '1':
        return None

    class _STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ('cb', wintypes.DWORD), ('lpReserved', wintypes.LPWSTR), ('lpDesktop', wintypes.LPWSTR),
            ('lpTitle', wintypes.LPWSTR), ('dwX', wintypes.DWORD), ('dwY', wintypes.DWORD),
            ('dwXSize', wintypes.DWORD), ('dwYSize', wintypes.DWORD), ('dwXCountChars', wintypes.DWORD),
            ('dwYCountChars', wintypes.DWORD), ('dwFillAttribute', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
            ('wShowWindow', wintypes.WORD), ('cbReserved2', wintypes.WORD),
            ('lpReserved2', ctypes.POINTER(ctypes.c_byte)), ('hStdInput', wintypes.HANDLE),
            ('hStdOutput', wintypes.HANDLE), ('hStdError', wintypes.HANDLE),
        ]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ('hProcess', wintypes.HANDLE), ('hThread', wintypes.HANDLE),
            ('dwProcessId', wintypes.DWORD), ('dwThreadId', wintypes.DWORD),
        ]

    kernel32 = ctypes.windll.kernel32
    cur_si = _STARTUPINFOW()
    cur_si.cb = ctypes.sizeof(cur_si)
    kernel32.GetStartupInfoW(ctypes.byref(cur_si))
    desktop = cur_si.lpDesktop or ''
    if not desktop.lower().startswith('exebox-'):
        return None

    _ensure_windows_sc2_dll_path()
    os.environ['_SC2_COMMANDER_DEFAULT_DESKTOP'] = '1'
    with tempfile.TemporaryDirectory(prefix='sc2-cmd-reexec-') as tmpdir:
        out_path = Path(tmpdir) / 'stdout.log'
        wrapper = Path(tmpdir) / 'run_inner.py'
        project_root = str(Path(__file__).resolve().parents[2])
        wrapper.write_text(
            'import runpy, sys\n'
            f'sys.path.insert(0, {project_root!r})\n'
            f'log = open({str(out_path)!r}, "w", encoding="utf-8", buffering=1)\n'
            'sys.stdout = sys.stderr = log\n'
            f'sys.argv = {[str(Path(__file__).resolve()), *sys.argv[1:]]!r}\n'
            'try:\n'
            '    runpy.run_module("tracks.commander.runner", run_name="__main__")\n'
            'finally:\n'
            '    log.flush()\n',
            encoding='utf-8',
        )
        cmd = subprocess.list2cmdline([sys.executable, str(wrapper)])
        si = _STARTUPINFOW()
        si.cb = ctypes.sizeof(si)
        si.lpDesktop = r'WinSta0\Default'
        pi = _PROCESS_INFORMATION()
        ok = kernel32.CreateProcessW(
            sys.executable, ctypes.create_unicode_buffer(cmd),
            None, None, False, 0, None, os.getcwd(),
            ctypes.byref(si), ctypes.byref(pi),
        )
        if not ok:
            return None
        try:
            while kernel32.WaitForSingleObject(pi.hProcess, 500) == 0x00000102:
                pass
            code = wintypes.DWORD()
            kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
            if out_path.exists():
                text = out_path.read_text(encoding='utf-8', errors='replace')
                if text:
                    sys.stdout.write(text)
                    sys.stdout.flush()
            return int(code.value)
        except BaseException:
            kernel32.TerminateProcess(pi.hProcess, 1)
            raise
        finally:
            kernel32.CloseHandle(pi.hThread)
            kernel32.CloseHandle(pi.hProcess)


def commander_scenario(base=None, *, seed=None, max_game_loop=MAX_GAME_LOOP, match_timeout_seconds=1200, opponent_label='commander', race=None):
    base_scenario, _, _, _ = settings(base)
    scenario = dict(base_scenario)
    scenario['step_loops'] = STEP_LOOPS
    scenario['max_game_loop'] = int(max_game_loop)
    scenario['match_timeout_seconds'] = int(match_timeout_seconds)
    scenario['opponent'] = opponent_label
    if race is not None:
        scenario['race'] = race
    if seed is not None:
        scenario['seed'] = int(seed)
    return scenario


async def run_commander_match(
    directory,
    *,
    policy_a=None,
    policy_b=None,
    use_trusted_pressure_opponent=False,
    opponent_source=None,
    computer_opponent=None,
    mirror=False,
    scenario=None,
    metadata=None,
    decision_interval_loops=DECISION_INTERVAL_LOOPS,
    decision_deadline_seconds=DEFAULT_DECISION_DEADLINE_SECONDS,
):
    _ensure_windows_sc2_dll_path()
    if policy_a is None:
        policy_a = ScriptedBaselineCommander()
    ctrl_a = CommanderController(
        policy_a,
        decision_interval_loops=decision_interval_loops,
        decision_deadline_seconds=decision_deadline_seconds,
    )
    if use_trusted_pressure_opponent or opponent_source is not None or computer_opponent is not None:
        ctrl_b = None
    else:
        if policy_b is None:
            policy_b = ScriptedBaselineCommander(name='scripted_terran_v1_b')
        ctrl_b = CommanderController(
            policy_b,
            decision_interval_loops=decision_interval_loops,
            decision_deadline_seconds=decision_deadline_seconds,
        )

    if computer_opponent is not None:
        opp_label = f"blizzard_{computer_opponent['race'].lower()}_{computer_opponent['difficulty'].lower()}"
        race_label = f"Terran vs {computer_opponent['race']}"
    else:
        opp_label = (
            'trusted_pressure' if use_trusted_pressure_opponent
            else ('frozen_worker_bot' if opponent_source is not None else ctrl_b.policy.manifest_info()['model'])
        )
        race_label = None
    effective_scenario = scenario if scenario is not None else commander_scenario(opponent_label=opp_label, race=race_label)
    return await match(
        Path(directory),
        mirror=mirror,
        metadata=metadata,
        opponent_source=opponent_source,
        scenario=effective_scenario,
        controllers=(ctrl_a, ctrl_b),
        computer_opponent=computer_opponent,
    )


def _make_policy(kind, *, model, api_base, api_key_env, label):
    if kind == 'baseline':
        return ScriptedBaselineCommander(name=label)
    if kind == 'llm':
        return OpenAICompatibleCommander(model=model, base_url=api_base, api_key_env=api_key_env)
    raise ValueError(f'unsupported policy kind: {kind}')


def main():
    parser = argparse.ArgumentParser(description='Run a Commander match or check LLM configuration.')
    parser.add_argument('run', nargs='?', type=Path, help='Parent directory under runs/ for the match folder')
    parser.add_argument('--side-a', choices=['baseline', 'llm'], default='baseline')
    parser.add_argument('--opponent', choices=['baseline', 'trusted_pressure', 'llm', 'blizzard_ai'], default='baseline')
    parser.add_argument('--computer-race', choices=['Terran', 'Zerg', 'Protoss'], default='Terran')
    parser.add_argument('--computer-difficulty', default='Medium')
    parser.add_argument('--computer-build', default='RandomBuild')
    parser.add_argument('--mirror', action='store_true')
    parser.add_argument('--seed', type=int)
    parser.add_argument('--max-game-loop', type=int, default=MAX_GAME_LOOP)
    parser.add_argument('--match-timeout', type=int, default=1200)
    parser.add_argument('--decision-deadline', type=float, default=DEFAULT_DECISION_DEADLINE_SECONDS)
    parser.add_argument('--model', default='gpt-compatible')
    parser.add_argument('--opponent-model', default='gpt-compatible')
    parser.add_argument('--api-base', default=None)
    parser.add_argument('--api-key-env', default='SC2_COMMANDER_API_KEY')
    parser.add_argument('--check-llm', action='store_true', help='Dry-check LLM env config without network calls')
    args = parser.parse_args()

    if args.check_llm:
        client = OpenAICompatibleCommander(
            model=args.model,
            base_url=args.api_base or 'https://api.example.invalid/v1',
            api_key_env=args.api_key_env,
        )
        print(json.dumps(client.check_readiness(), ensure_ascii=False))
        return 0

    if args.run is None:
        parser.error('run directory is required unless --check-llm is set')

    reexec_rc = _maybe_reexec_on_default_desktop()
    if reexec_rc is not None:
        return reexec_rc

    policy_a = _make_policy(
        args.side_a, model=args.model, api_base=args.api_base,
        api_key_env=args.api_key_env, label='scripted_terran_v1_a',
    )
    use_pressure = args.opponent == 'trusted_pressure'
    comp_opp = (
        {'race': args.computer_race, 'difficulty': args.computer_difficulty, 'ai_build': args.computer_build}
        if args.opponent == 'blizzard_ai' else None
    )
    policy_b = None if (use_pressure or comp_opp is not None) else _make_policy(
        args.opponent, model=args.opponent_model, api_base=args.api_base,
        api_key_env=args.api_key_env, label='scripted_terran_v1_b',
    )
    if comp_opp is not None:
        opp_label = f"blizzard_{comp_opp['race'].lower()}_{comp_opp['difficulty'].lower()}"
        race_label = f"Terran vs {comp_opp['race']}"
    elif use_pressure:
        opp_label = 'trusted_pressure'
        race_label = None
    else:
        opp_label = policy_b.manifest_info()['model']
        race_label = None

    scen = commander_scenario(
        seed=args.seed,
        max_game_loop=args.max_game_loop,
        match_timeout_seconds=args.match_timeout,
        opponent_label=opp_label,
        race=race_label,
    )
    match_dir = args.run / ('commander-' + uuid.uuid4().hex[:12])
    result = asyncio.run(run_commander_match(
        match_dir,
        policy_a=policy_a,
        policy_b=policy_b,
        use_trusted_pressure_opponent=use_pressure,
        computer_opponent=comp_opp,
        mirror=args.mirror,
        scenario=scen,
        decision_deadline_seconds=args.decision_deadline,
    ))
    print(json.dumps({k: v for k, v in result.items() if k != 'samples'}, ensure_ascii=False))
    return int(result['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())
