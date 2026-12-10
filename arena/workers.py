"""One container per bot, no mounts or ports. Only two bounded JSON pipes."""
import asyncio
import json
import uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from .gateway import ParticipantError

LOADER = '''
import json, sys
protocol = sys.stdout
sys.stdout = sys.stderr
loader = sys.stdin.readline()
namespace = {"__name__": "bot"}
exec(compile(json.loads(loader), "bot.py", "exec"), namespace)
bot = namespace["BotAI"]()
print('"ready"', file=protocol, flush=True)
for line in sys.stdin:
    print(json.dumps(bot.on_step(json.loads(line)), allow_nan=False), file=protocol, flush=True)
'''
SOURCE_LIMIT = 128 * 1024
REPLY_LIMIT = 128 * 1024


class Worker:
    def __init__(self, process, timeout):
        self.process = process
        self.timeout = timeout

    async def send(self, value, timeout):
        try:
            async with asyncio.timeout(timeout):
                self.process.stdin.write(json.dumps(value, allow_nan=False).encode() + b'\n')
                await self.process.stdin.drain()
                line = await self.process.stdout.readline()
                if not line:
                    code = await self.process.wait()
                    if code in (125, 126, 127):
                        raise RuntimeError(f'Docker worker launcher exit {code}')
                    raise ParticipantError(f'worker exited ({code})')
                return json.loads(line)
        except TimeoutError as e:
            raise ParticipantError(f'worker exceeded response deadline ({timeout}s)') from e
        except (BrokenPipeError, ConnectionResetError, ValueError, RecursionError) as e:
            raise ParticipantError('worker broke or exceeded the JSON protocol') from e

    async def step(self, view):
        return await self.send(view, self.timeout)


@asynccontextmanager
async def worker(source, image, timeout):
    if len(source) > SOURCE_LIMIT:
        raise ParticipantError('source size exceeds 128 KiB')
    try:
        source = source.decode('utf-8')
    except UnicodeDecodeError as e:
        raise ParticipantError('source is not UTF-8') from e
    name = 'sc2-pilot-' + uuid.uuid4().hex
    process = await asyncio.create_subprocess_exec(
        'docker', 'run', '--name', name, '--pull', 'never', '-i', '--network', 'none', '--read-only',
        '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--user', '65534:65534',
        '--memory', '128m', '--memory-swap', '128m', '--cpus', '1', '--pids-limit', '16',
        '--log-driver', 'none', image, 'env', '-i', 'PATH=/usr/local/bin:/usr/bin:/bin', 'python', '-I', '-u', '-c', LOADER,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=REPLY_LIMIT,
    )
    try:
        bot = Worker(process, timeout)
        if await bot.send(source, 15) != 'ready':
            raise ParticipantError('worker did not complete startup')
        yield bot
    finally:
        with suppress(ProcessLookupError):
            process.kill()
        cleanup = await asyncio.create_subprocess_exec(
            'docker', 'rm', '-f', name, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        async with asyncio.timeout(15):
            await cleanup.wait()
            while await process.stdout.read(REPLY_LIMIT):
                pass
            await process.wait()


async def probe(image, judge_path, closed_port):
    source = b'''import os, socket
class BotAI:
    def on_step(self, p):
        answer = {"uid": os.getuid(), "interfaces": os.listdir("/sys/class/net"),
                  "secret_env": [k for k in os.environ if any(s in k for s in ("TOKEN", "KEY", "AUTH", "OMP"))]}
        for key, path in (("judge_file", p["judge"]), ("docker_socket", "/var/run/docker.sock"),
                          ("host_mount", "/run/desktop/mnt/host/c/Windows/win.ini")):
            answer[key] = os.path.exists(path)
        for name, endpoint in (("closed_port", ("host.docker.internal", p["port"])), ("external", ("1.1.1.1", 443))):
            try:
                socket.create_connection(endpoint, .25).close()
            except OSError:
                answer[name] = False
            else:
                answer[name] = True
        try:
            open("/tmp/write-probe", "w").close()
        except OSError:
            answer["writable_root"] = False
        else:
            answer["writable_root"] = True
        return answer
'''
    async with worker(source, image, 4) as bot:
        result = await bot.step({'judge': Path(judge_path).resolve().as_posix(), 'port': closed_port})
    if result != {'uid': 65534, 'interfaces': ['lo'], 'secret_env': [], 'judge_file': False,
                  'docker_socket': False, 'host_mount': False, 'closed_port': False, 'external': False,
                  'writable_root': False}:
        raise RuntimeError(f'container isolation probe failed: {result!r}')
    return result
