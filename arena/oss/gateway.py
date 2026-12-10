"""Referee-side allowlist for one isolated SC2 participant."""
import asyncio
from contextlib import suppress
import math
import uuid

from google.protobuf.message import DecodeError
from sc2.ids.unit_typeid import UnitTypeId
from s2clientprotocol import error_pb2 as err, query_pb2 as query_pb, raw_pb2 as raw, sc2api_pb2 as sc

from arena.gateway import ABILITIES, ParticipantError
from arena.runner import log
from .wire import REQUEST_LIMIT, RESPONSE_LIMIT, SIZE

DOCKER = ('docker', '--context', 'desktop-linux')
MAX_CALLS = 256
MAX_ACTIONS = 64
MAX_QUERY_ITEMS = 512
MAX_STDERR = 256 * 1024
KNOWN_UNIT_TYPES = frozenset(unit.value for unit in UnitTypeId)


def sandbox(image, *args, name, reports=False, data=False, logs=False):
    # The official base declares no volumes; the preflight rejects any that do.
    report_mount = ('--tmpfs', '/bot/reports:rw,nosuid,nodev,noexec,size=64m,mode=1777') if reports else ()
    data_mount = ('--tmpfs', '/bot/data:rw,nosuid,nodev,noexec,size=16m,mode=1777') if data else ()
    log_mounts = tuple(arg for path in ('/bot/MACRO/Manager_macro/data', '/bot/MICRO/Micro_unite/data')
                       for arg in ('--tmpfs', f'{path}:rw,nosuid,nodev,noexec,size=16m,mode=1777')) if logs else ()
    # Give hostname lookups a local answer without DNS or a network interface.
    return (*DOCKER, 'run', '--name', name, '--pull', 'never', '--rm', '-i', '--network', 'none',
            '--ipc', 'none', '--read-only', '--tmpfs', '/tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777',
            '--hostname', 'sc2-oss', '--add-host', 'sc2-oss:192.0.2.1',
            *report_mount, *data_mount, *log_mounts, '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--user', '65534:65534',
            '--memory', '512m', '--memory-swap', '512m', '--cpus', '1', '--pids-limit', '32',
            '--log-driver', 'none', '--entrypoint', '/usr/bin/env', image, '-i', 'HOME=/tmp',
            'PATH=/venv/bin:/usr/bin:/bin', 'OPENBLAS_NUM_THREADS=1', 'OMP_NUM_THREADS=1',
            'PYTHONHASHSEED=0', 'PYTHONDONTWRITEBYTECODE=1', '/venv/bin/python', '-s', '-u',
            '/opt/arena/player.py', *args)


def fields(message):
    return {field.name for field, _ in message.ListFields()}


def player_observation(observation, shown, previously_owned, order_ids=None):
    own = {unit['tag'] for unit in shown['units'] if unit['alliance'] == 'Self'}
    visible = {unit['tag'] for unit in shown['units']}
    reply = sc.ResponseObservation()
    reply.CopyFrom(observation)
    for name in ('actions', 'chat'):
        reply.ClearField(name)
    source = observation.observation.raw_data
    raw_view = reply.observation.raw_data
    raw_view.ClearField('units')
    raw_view.event.dead_units[:] = [tag for tag in source.event.dead_units if tag in previously_owned]
    for unit in source.units:
        if unit.alliance == raw.Neutral and unit.unit_type not in KNOWN_UNIT_TYPES:
            # New neutral engine markers can predate the SDK's unit enum.
            visible.discard(unit.tag)
            continue
        if unit.tag in visible or (unit.alliance == raw.Neutral and unit.display_type == raw.Snapshot):
            copy = raw_view.units.add()
            copy.CopyFrom(unit)
            if unit.alliance != raw.Self:
                copy.ClearField('orders')
            elif order_ids is not None:
                for index in range(len(copy.orders) - 1, -1, -1):
                    order = copy.orders[index]
                    ability = order_ids.get(order.ability_id)
                    if ability is None:
                        del copy.orders[index]
                    elif order.ability_id != ability:
                        order.ability_id = ability
    return reply, own, visible


def _inside(point, bounds):
    x1, y1, x2, y2 = bounds
    return point.HasField('x') and point.HasField('y') and x1 <= point.x < x2 and y1 <= point.y < y2


def checked_query(query, own, bounds):
    if len(query.pathing) + len(query.abilities) + len(query.placements) > MAX_QUERY_ITEMS:
        raise ParticipantError('OSS query item limit exceeded')
    if any(item.unit_tag not in own for item in query.abilities):
        raise ParticipantError('OSS ability query must address an owned unit')
    for item in query.pathing:
        if (not item.HasField('end_pos') or not _inside(item.end_pos, bounds)
                or (item.HasField('unit_tag') and item.unit_tag not in own)
                or (item.HasField('start_pos') and not _inside(item.start_pos, bounds))
                or not (item.HasField('start_pos') or item.HasField('unit_tag'))):
            raise ParticipantError('invalid OSS pathing query')
    for item in query.placements:
        if (item.ability_id not in ABILITIES or not item.HasField('target_pos')
                or any(not math.isfinite(value) or abs(value) >= 100000
                       for value in (item.target_pos.x, item.target_pos.y))
                or (item.placing_unit_tag and item.placing_unit_tag not in own)):
            raise ParticipantError(f'invalid OSS placement query: ability={item.ability_id}, '
                                   f'position=({item.target_pos.x}, {item.target_pos.y}), '
                                   f'unit={item.placing_unit_tag}, bounds={bounds}')
    return query


def checked_actions(request, own, visible, bounds, remaining):
    if len(request.actions) > 512:
        raise ParticipantError('oversized OSS action batch')
    proposals, results = [], []
    for index, item in enumerate(request.actions):
        if index >= remaining:
            results.append(err.QueueIsFull)
            continue
        kind = fields(item)
        if kind == {'action_chat'} or (kind == {'action_raw'} and fields(item.action_raw) == {'camera_move'}):
            results.append(err.NotSupported)
            continue
        if kind != {'action_raw'} or fields(item.action_raw) != {'unit_command'}:
            raise ParticipantError('OSS gateway allows only raw unit commands')
        cmd = item.action_raw.unit_command
        if len(cmd.unit_tags) > 256:
            raise ParticipantError('oversized OSS unit selection')
        if cmd.ability_id not in ABILITIES:
            results.append(err.NotSupported)
            continue
        if not cmd.unit_tags or any(tag not in own for tag in cmd.unit_tags):
            results.append(err.YouCantControlThatUnit)
            continue
        row = {'ability': cmd.ability_id, 'units': list(cmd.unit_tags), 'queue': cmd.queue_command}
        if cmd.HasField('target_world_space_pos'):
            if not _inside(cmd.target_world_space_pos, bounds):
                results.append(err.NotSupported)
                continue
            row['point'] = [cmd.target_world_space_pos.x, cmd.target_world_space_pos.y]
        elif cmd.HasField('target_unit_tag'):
            if cmd.target_unit_tag not in visible:
                results.append(err.MustTargetVisibleUnit)
                continue
            row['target'] = cmd.target_unit_tag
        proposals.append(row)
        results.append(err.Success)
    return proposals, results


class Opponent:
    def __init__(self, spec, image, timeout):
        self.spec, self.image, self.timeout = spec, image, timeout
        self.name = 'sc2-oss-' + uuid.uuid4().hex
        self.process = self.stderr_task = self.pending_step = self.info = self.game_data = self.ping = None
        self.owned = set()
        self.frames = self.engine_accepted = self.rejected_placements = 0
        self.order_ids = None
        self.budget_rejections = 0

    def manifest_info(self):
        source = ('source', 'page', 'botZipUpdated') if self.spec.get('source') == 'aiarena' else ('repository', 'commit')
        return {k: self.spec[k] for k in ('id', 'label', 'race', 'sha256', 'author', 'license', *source)} | {
            'kind': 'opensource', 'image_id': self.image, 'gateway': 'private_stdio_sc2_raw_v1',
        }

    def bind(self, *, match_id, directory, side, player_id, start, starts, bounds):
        self.player_id, self.directory, self.bounds = player_id, directory, bounds

    async def _stderr(self):
        remaining = MAX_STDERR
        with (self.directory / 'oss-opponent.stderr.log').open('wb') as output:
            while chunk := await self.process.stderr.read(8192):
                if remaining:
                    output.write(chunk[:remaining])
                    remaining = max(0, remaining - len(chunk))

    async def _receive(self):
        header = await self.process.stdout.readexactly(SIZE.size)
        size, = SIZE.unpack(header)
        if not 0 < size <= REQUEST_LIMIT:
            raise ParticipantError('OSS participant exceeded request size limit')
        request = sc.Request.FromString(await self.process.stdout.readexactly(size))
        request.DiscardUnknownFields()
        return request

    async def _send(self, kind, payload, request_id):
        response = sc.Response(status=sc.in_game, id=request_id, **{kind: payload}).SerializeToString()
        if len(response) > RESPONSE_LIMIT:
            raise RuntimeError('SC2 response exceeds OSS gateway transport limit')
        self.process.stdin.write(SIZE.pack(len(response)))
        self.process.stdin.write(response)
        await self.process.stdin.drain()

    async def _query(self, request, own, client):
        size = self.info.start_raw.map_size if self.info is not None else None
        bounds = [0, 0, size.x, size.y] if size is not None else self.bounds
        checked_query(request, own, bounds)
        inside = [_inside(item.target_pos, bounds) for item in request.placements]
        if all(inside):
            return await client.request('query', request)
        forwarded = query_pb.RequestQuery()
        forwarded.CopyFrom(request)
        forwarded.ClearField('placements')
        forwarded.placements.extend(item for item, valid in zip(request.placements, inside) if valid)
        response = (await client.request('query', forwarded)
                    if forwarded.pathing or forwarded.abilities or forwarded.placements
                    else query_pb.ResponseQuery())
        if len(response.placements) != sum(inside):
            raise RuntimeError('SC2 placement query response length mismatch')
        engine_results = iter(response.placements)
        placements = [next(engine_results) if valid else query_pb.ResponseQueryBuildingPlacement(
            result=err.CantBuildLocationInvalid) for valid in inside]
        response.ClearField('placements')
        response.placements.extend(placements)
        self.rejected_placements += inside.count(False)
        return response

    async def step_sc2(self, shown, observation, client):
        starting = self.process is None
        try:
            async with asyncio.timeout(max(self.timeout, 20) if starting else self.timeout):
                if starting:
                    if self.spec.get('entry', {}).get('runtime') == 'native':
                        from .native import command
                        argv = command(self.spec, self.image, self.player_id, self.name)
                    else:
                        argv = sandbox(self.image, str(self.player_id), name=self.name,
                                       reports=self.spec.get('reports', False), data=self.spec.get('data', False),
                                       logs=self.spec.get('logs', False))
                    self.process = await asyncio.create_subprocess_exec(
                        *argv,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    )
                    self.stderr_task = asyncio.create_task(self._stderr())
                reply, own, visible = player_observation(observation, shown, self.owned, self.order_ids)
                self.owned = own
                if self.pending_step is not None:
                    await self._send('step', sc.ResponseStep(simulation_loop=shown['game_loop']), self.pending_step)
                proposals, action_count, observed = [], 0, False
                for _ in range(MAX_CALLS):
                    request = await self._receive()
                    options = fields(request) - {'id'}
                    if options == {'step'} and observed:
                        # The referee advances both sides; acknowledge on the next true SC2 frame.
                        self.pending_step = request.id
                        self.frames += 1
                        return proposals
                    if options == {'observation'} and not request.observation.disable_fog:
                        observed = True
                        kind, payload = 'observation', reply
                    elif options == {'game_info'}:
                        if self.info is None:
                            self.info = await client.request('game_info', sc.RequestGameInfo())
                            self.info.ClearField('local_map_path')
                            for player in self.info.player_info:
                                player.ClearField('player_name')
                        kind, payload = 'game_info', self.info
                    elif options == {'data'}:
                        if self.game_data is None:
                            self.game_data = await client.request('data', sc.RequestData(
                                ability_id=True, unit_type_id=True, upgrade_id=True, buff_id=True, effect_id=True))
                            # The locked BotAI enum can lag engine order identifiers; use native remaps when representable.
                            self.order_ids = {a.ability_id: a.ability_id for a in self.game_data.abilities
                                              if a.ability_id in ABILITIES}
                            self.order_ids.update((a.ability_id, a.remaps_to_ability_id) for a in self.game_data.abilities
                                                  if a.ability_id not in self.order_ids
                                                  and a.remaps_to_ability_id in self.order_ids)
                        kind, payload = 'data', self.game_data
                    elif options == {'ping'}:
                        if self.ping is None:
                            self.ping = await client.request('ping', sc.RequestPing())
                        kind, payload = 'ping', self.ping
                    elif options == {'query'} and observed:
                        payload = await self._query(request.query, own, client)
                        kind = 'query'
                    elif options == {'action'} and observed:
                        accepted, status = checked_actions(request.action, own, visible, self.bounds, MAX_ACTIONS - action_count)
                        action_count += len(status)
                        self.budget_rejections += status.count(err.QueueIsFull)
                        proposals.extend(accepted)
                        # Success here acknowledges gateway admission, not SC2 execution (logged by the referee).
                        kind, payload = 'action', sc.ResponseAction(result=status)
                    else:
                        raise ParticipantError('OSS participant requested a disallowed SC2 operation')
                    await self._send(kind, payload, request.id)
                raise ParticipantError('OSS participant exceeded the per-step exchange limit')
        except TimeoutError as exc:
            raise ParticipantError('OSS participant exceeded its step deadline') from exc
        except (asyncio.IncompleteReadError, BrokenPipeError, ConnectionResetError, DecodeError) as exc:
            raise ParticipantError('OSS participant closed or broke its SC2 pipe; see oss-opponent.stderr.log') from exc

    def on_action_results(self, game_loop, results):
        self.engine_accepted += results.count(err.Success)

    def finalize(self, *, game_loop, status, outcome, reason, shown=None, upgrades=None):
        log(self.directory / 'events.jsonl', 'oss_exchange', game_loop=game_loop, frames=self.frames,
            engine_accepted_actions=self.engine_accepted,
            gateway_budget_rejections=self.budget_rejections,
            gateway_rejected_placements=self.rejected_placements)

    async def close(self):
        if self.process is None:
            return
        with suppress(ProcessLookupError):
            self.process.kill()
        cleanup = await asyncio.create_subprocess_exec(*DOCKER, 'rm', '-f', self.name,
                                                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            async with asyncio.timeout(15):
                await cleanup.wait()
                while await self.process.stdout.read(REQUEST_LIMIT):
                    pass
                await self.process.wait()
                await self.stderr_task
        finally:
            if not self.stderr_task.done():
                self.stderr_task.cancel()
