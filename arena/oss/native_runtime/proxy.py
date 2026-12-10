"""One loopback SC2 socket inside the sandbox; all game RPC stays referee-owned."""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import shutil
import sys

from aiohttp import web, WSMsgType
from s2clientprotocol import common_pb2 as common, sc2api_pb2 as sc
from wire import REQUEST_LIMIT, RESPONSE_LIMIT, SIZE

ALLOWED = frozenset(('ping', 'game_info', 'data', 'observation', 'query', 'action', 'step'))
RACES = {'Terran': common.Terran, 'Protoss': common.Protoss, 'Zerg': common.Zerg}


def checked_join(request, race):
    fields = {field.name for field, _ in request.ListFields()} - {'id'}
    join = request.join_game
    present = {field.name for field, _ in join.ListFields()}
    if (fields != {'join_game'} or join.race != RACES[race] or not join.options.raw
            or not present <= {'race', 'options', 'server_ports', 'client_ports', 'shared_port', 'player_name'}):
        raise ValueError('native client did not join as its referee-assigned race with raw observations')


def read_exact(stream, size):
    parts = bytearray()
    while len(parts) < size:
        chunk = stream.read(size - len(parts))
        if not chunk:
            raise EOFError('referee closed the native transport')
        parts.extend(chunk)
    return bytes(parts)


def exchange(data):
    sys.stdout.buffer.write(SIZE.pack(len(data)))
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
    size, = SIZE.unpack(read_exact(sys.stdin.buffer, SIZE.size))
    if not 0 < size <= RESPONSE_LIMIT:
        raise ValueError('invalid native referee response size')
    return read_exact(sys.stdin.buffer, size)


class Proxy:
    def __init__(self, player_id, race):
        self.player_id, self.race = player_id, race
        self.connected = self.joined = False
        self.failed = asyncio.get_running_loop().create_future()

    async def socket(self, request):
        if self.connected:
            raise web.HTTPForbidden(text='only one native participant connection is permitted')
        self.connected = True
        socket = web.WebSocketResponse(max_msg_size=REQUEST_LIMIT, compress=False)
        await socket.prepare(request)
        try:
            async for message in socket:
                if message.type != WSMsgType.BINARY or not 0 < len(message.data) <= REQUEST_LIMIT:
                    raise ValueError('native SC2 transport requires bounded binary protobuf messages')
                rpc = sc.Request.FromString(message.data)
                fields = {field.name for field, _ in rpc.ListFields()} - {'id'}
                if fields == {'join_game'} and not self.joined:
                    checked_join(rpc, self.race)
                    self.joined = True
                    data = sc.Response(id=rpc.id, status=sc.in_game,
                                       join_game=sc.ResponseJoinGame(player_id=self.player_id)).SerializeToString()
                else:
                    if (len(fields) != 1 or not fields <= ALLOWED
                            or not self.joined and fields != {'ping'}):
                        raise ValueError('native client requested a disallowed SC2 operation')
                    # The host gateway validates ownership, fog, bounds, actions and every operation.
                    data = await asyncio.to_thread(exchange, message.data)
                    if not self.joined:
                        response = sc.Response.FromString(data)
                        response.status = sc.launched
                        data = response.SerializeToString()
                await socket.send_bytes(data)
            raise EOFError('native participant disconnected')
        except Exception as error:
            if not self.failed.done():
                self.failed.set_result(error)
            await socket.close()
        return socket


async def main():
    player_id, race = int(sys.argv[1]), sys.argv[2]
    if player_id not in (1, 2) or race not in RACES:
        raise ValueError('invalid referee-assigned participant')
    spec = json.loads(Path('/opt/arena/entry.json').read_text())
    for asset in spec.get('working_assets', ()):
        source, target = Path('/bot') / asset, Path('/tmp') / asset
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copyfile(source, target)
    for filename, sections in spec.get('config_overrides', {}).items():
        path = Path('/tmp') / filename
        config = json.loads(path.read_text())
        for section, values in sections.items():
            config[section].update(values)
        path.write_text(json.dumps(config))
    proxy = Proxy(player_id, race)
    app = web.Application(client_max_size=REQUEST_LIMIT)
    app.router.add_get('/sc2api', proxy.socket)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', 5000).start()
    environment = dict(os.environ, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT='1',
                       DOTNET_EnableDiagnostics='0', DOTNET_CLI_TELEMETRY_OPTOUT='1')
    argv = [value.replace('{race}', race) for value in spec['argv']]
    child = await asyncio.create_subprocess_exec(*argv, cwd='/tmp', env=environment,
                                                  stdin=asyncio.subprocess.DEVNULL,
                                                  stdout=sys.stderr, stderr=sys.stderr)
    exited = asyncio.create_task(child.wait())
    try:
        done, _ = await asyncio.wait((exited, proxy.failed), return_when=asyncio.FIRST_COMPLETED)
        if proxy.failed in done:
            raise proxy.failed.result()
        raise RuntimeError(f'native participant exited with status {exited.result()}')
    finally:
        with suppress(ProcessLookupError):
            child.kill()
        await child.wait()
        exited.cancel()
        await runner.cleanup()


if __name__ == '__main__':
    asyncio.run(main())
