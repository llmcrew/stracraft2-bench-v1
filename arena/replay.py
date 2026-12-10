"""Verify a real replay and encode frames rendered by its own SC2 client."""
import argparse
import asyncio
import json
import shutil
import subprocess
from pathlib import Path

from s2clientprotocol import sc2api_pb2 as sc
from s2clientprotocol import common_pb2 as common
from sc2.ids.unit_typeid import UnitTypeId
from s2clientprotocol.common_pb2 import Size2DI

from .runner import client, digest, log, save, settings


async def record(replay, directory, start_loop, seconds, *, active_camera=False):
    if shutil.which('ffmpeg') is None:
        raise RuntimeError('ffmpeg not found')
    if active_camera and (seconds is None or not 2 <= seconds <= 15):
        raise ValueError('active-camera highlights must be between 2 and 15 seconds')
    manifest = json.loads((replay.parent / 'manifest.json').read_text(encoding='utf-8'))
    s, lock, _, map_data = settings(manifest['scenario'])
    result = json.loads((replay.parent / 'result.json').read_text(encoding='utf-8'))
    replay_data = replay.read_bytes()
    if result['replay_sha256'] != digest(replay_data):
        raise RuntimeError('replay SHA-256 mismatch')
    if manifest['scenario']['map_sha256'] != s['map_sha256']:
        raise RuntimeError('replay map lock mismatch')
    async with client(directory, 'replay', lock) as game:
        info = await game.request('replay_info', sc.RequestReplayInfo(replay_data=replay_data, download_data=False))
        if info.base_build != lock['client']['base_build'] or abs(info.game_duration_loops - result['game_loop']) > s['step_loops']:
            raise RuntimeError('replay duration or base build does not match match result')
        width, height = (1280, 720) if active_camera else (1920, 1080)
        camera = sc.SpatialCameraSetup(resolution=Size2DI(x=width, y=height),
                                       minimap_resolution=Size2DI(x=128, y=128))
        await game.request('start_replay', sc.RequestStartReplay(replay_data=replay_data, map_data=map_data,
            observed_player_id=manifest['participant_id'], options=sc.InterfaceOptions(raw=True, render=camera), realtime=False))
        combat_types, structure_types = set(), set()
        if active_camera:
            data = await game.request('data', sc.RequestData(unit_type_id=True))
            workers = {UnitTypeId.SCV.value, UnitTypeId.DRONE.value, UnitTypeId.PROBE.value, UnitTypeId.MULE.value}
            structure_types = {u.unit_id for u in data.units if 8 in u.attributes}
            combat_types = {u.unit_id for u in data.units if u.weapons and u.unit_id not in workers
                            and u.unit_id not in structure_types}

        camera_samples, activity_changes = [], 0
        previous_activity = None

        async def focus(observed):
            nonlocal previous_activity, activity_changes
            units = observed.observation.raw_data.units
            own = [u for u in units if u.alliance == 1 and u.display_type == 1]
            enemies = [u for u in units if u.alliance == 4 and u.display_type == 1]
            candidates = [u for u in own if u.unit_type in combat_types or
                          (u.unit_type in structure_types and u.build_progress < 1)]
            if not candidates:
                raise RuntimeError('no meaningful army/construction camera subject; refusing worker-only video')
            def priority(unit):
                distance = min(((unit.pos.x - enemy.pos.x) ** 2 + (unit.pos.y - enemy.pos.y) ** 2
                                for enemy in enemies), default=1000000)
                return (distance > 900, not unit.orders, unit.build_progress >= 1, distance, unit.tag)
            subject = min(candidates, key=priority)
            signature = tuple(sorted((u.tag, round(u.pos.x, 1), round(u.pos.y, 1),
                                      round(u.health, 1), round(u.build_progress, 3),
                                      tuple((o.ability_id, round(o.progress, 2)) for o in u.orders))
                                     for u in candidates if
                                     (u.pos.x - subject.pos.x) ** 2 + (u.pos.y - subject.pos.y) ** 2 <= 900))
            if previous_activity is not None and signature != previous_activity:
                activity_changes += 1
            previous_activity = signature
            await game.request('obs_action', sc.RequestObserverAction(actions=[sc.ObserverAction(
                camera_move=sc.ActionObserverCameraMove(
                    world_pos=common.Point2D(x=subject.pos.x, y=subject.pos.y), distance=28))]))
            camera_samples.append(dict(game_loop=observed.observation.game_loop, tag=subject.tag,
                                       unit_type=subject.unit_type, x=subject.pos.x, y=subject.pos.y))
            return await observation()

        async def observation():
            return await game.request('observation', sc.RequestObservation())

        initial = await observation()
        while initial.observation.game_loop < start_loop and not initial.player_result:
            await game.request('step', sc.RequestStep(count=min(224, start_loop - initial.observation.game_loop)))
            initial = await observation()
        first_loop = initial.observation.game_loop
        if initial.player_result or first_loop != start_loop:
            raise RuntimeError(f'cannot capture start loop {start_loop}, playback at {first_loop}')
        frames = info.game_duration_loops - first_loop + 1 if seconds is None else round(seconds * 22.4)
        if active_camera:
            initial = await focus(initial)
        raw = directory / 'replay-unverified.mp4'
        with (directory / 'capture.log').open('wb') as capture_log:
            grab = await asyncio.create_subprocess_exec(
                'ffmpeg', '-nostdin', '-hide_banner', '-f', 'rawvideo', '-pixel_format', 'bgr24',
                '-video_size', f'{width}x{height}', '-framerate', '112/5', '-i', 'pipe:0', '-an',
                '-c:v', 'libx264', '-crf', '18',
                *(['-maxrate', '4M', '-bufsize', '8M', '-loglevel', 'error'] if active_camera else []),
                '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(raw), stdin=asyncio.subprocess.PIPE,
                stdout=capture_log, stderr=capture_log)
            try:
                last = initial
                for i in range(frames):
                    if active_camera and i and i % 8 == 0:
                        last = await focus(last)
                    image = last.observation.render_data.map
                    if image.bits_per_pixel != 24 or len(image.data) != width * height * 3:
                        raise RuntimeError('missing SC2 RGB frame')
                    grab.stdin.write(image.data)
                    await grab.stdin.drain()
                    if i + 1 < frames:
                        if last.player_result:
                            if seconds is None:
                                frames = i + 1
                                break
                            raise RuntimeError('requested clip extends beyond the replay')
                        await game.request('step', sc.RequestStep(count=1))
                        last = await observation()
                grab.stdin.close()
                if await grab.wait():
                    raise RuntimeError('FFmpeg replay encoding failed; see capture.log')
            finally:
                if grab.returncode is None:
                    grab.kill()
                    await grab.wait()
        captured_until = last.observation.game_loop
        while not last.player_result and last.observation.game_loop < info.game_duration_loops:
            await game.request('step', sc.RequestStep(count=min(224, info.game_duration_loops - last.observation.game_loop)))
            last = await observation()
        observed = {p.player_id: sc.Result.Name(p.result) for p in last.player_result}.get(manifest['participant_id'])
        if result['reason'] == 'game_result' and observed != {'win': 'Victory', 'loss': 'Defeat', 'draw': 'Tie'}[result['outcome']]:
            raise RuntimeError(f'replay result mismatch: {observed} vs {result["outcome"]}')
    clip = directory / 'replay.mp4'
    with (directory / 'encoding.log').open('wb') as out:
        check = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-i', str(raw)]
        pixels = subprocess.check_output([*check, '-vf', 'scale=80:45,format=gray',
                                          '-frames:v', '1', '-f', 'rawvideo', '-'], stderr=out)
        if not pixels or max(pixels) - min(pixels) < 20:
            raise RuntimeError('SC2 replay capture is blank')
        activity_verified, changed_frames = False, 0
        if active_camera:
            decoded = subprocess.check_output([*check, '-vf', 'fps=4,scale=80:45,format=gray',
                                                '-f', 'rawvideo', '-'], stderr=out, timeout=30)
            frame_size = 80 * 45
            snapshots = [decoded[i:i + frame_size] for i in range(0, len(decoded), frame_size)]
            changed_frames = sum(len(a) == frame_size and len(b) == frame_size and
                                 sum(abs(x - y) for x, y in zip(a, b)) / frame_size >= .5
                                 for a, b in zip(snapshots, snapshots[1:]))
            if activity_changes < 2 or changed_frames < 2:
                raise RuntimeError('highlight is static: meaningful unit activity or rendered motion not verified')
            activity_verified = True
        subprocess.run([*check, '-vf', 'select=eq(n\\,12)', '-frames:v', '1', str(directory / 'frame.png')],
                       check=True, stderr=out)
    raw.replace(clip)
    return dict(match_id=manifest['match_id'], replay=str(replay), replay_sha256=digest(replay_data),
                replay_map=info.map_name, replay_game_version=info.game_version, replay_data_version=info.data_version,
                replay_duration_loops=info.game_duration_loops, observed_outcome=observed, game_loop=first_loop,
                through_game_loop=captured_until, clip=clip.name, frame='frame.png', duration_seconds=frames / 22.4,
                capture='SC2 replay observation.render_data.map (Windows BGR24)',
                activity_verified=activity_verified, activity_changes=activity_changes,
                changed_frames=changed_frames, camera_samples=camera_samples)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('replay', type=Path)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--game-loop', type=int)
    parser.add_argument('--active-camera', action='store_true', help='bounded highlight; follow active army/construction and verify motion')
    length = parser.add_mutually_exclusive_group()
    length.add_argument('--seconds', type=int, choices=range(2, 16))
    length.add_argument('--full', action='store_true', help='record from the first loop through the game result')
    args = parser.parse_args()
    if args.full and args.game_loop is not None:
        parser.error('--full cannot be combined with --game-loop')
    if args.full and args.active_camera:
        parser.error('--active-camera cannot record a full game')
    if args.game_loop is None:
        args.game_loop = 0 if args.full else 224
    if not args.full and args.seconds is None:
        args.seconds = 5
    args.directory.mkdir(parents=True)
    events = args.directory / 'events.jsonl'
    log(events, 'replay_started', replay=str(args.replay), game_loop=args.game_loop, seconds=args.seconds)
    try:
        result = asyncio.run(record(args.replay, args.directory, args.game_loop, args.seconds,
                                    active_camera=args.active_camera))
    except Exception as e:
        log(events, 'replay_failed', error=f'{type(e).__name__}: {e}')
        raise
    save(args.directory / 'recording.json', result)
    log(events, 'replay_verified', **result)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
