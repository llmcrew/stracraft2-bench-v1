"""Run the upstream bot inside the container, over a referee-owned SC2 transport."""
import asyncio
import importlib
import json
import os
from pathlib import Path
import shutil
import sys
from wire import REQUEST_LIMIT, RESPONSE_LIMIT, SIZE


class Pipe:
    def __init__(self, stdin, stdout):
        self.stdin, self.stdout = stdin, stdout

    async def send_bytes(self, data):
        if not 0 < len(data) <= REQUEST_LIMIT:
            raise ValueError('SC2 request exceeds gateway limit')
        self.stdout.write(SIZE.pack(len(data)))
        self.stdout.write(data)
        self.stdout.flush()

    async def receive_bytes(self):
        header = self.stdin.read(SIZE.size)
        if len(header) != SIZE.size:
            raise EOFError('referee closed the SC2 gateway')
        size, = SIZE.unpack(header)
        if not 0 < size <= RESPONSE_LIMIT:
            raise ValueError('invalid SC2 response size')
        data = self.stdin.read(size)
        if len(data) != size:
            raise EOFError('truncated SC2 response')
        return data


async def discard_debug_draw(client):
    """Disable optional SDK overlays before RPC; mutating debug calls still fail closed."""
    for name in ('_debug_texts', '_debug_lines', '_debug_boxes', '_debug_spheres'):
        getattr(client, name).clear()



def main():
    spec = json.loads(Path('/opt/arena/entry.json').read_text())
    if spec.get('runtime') == 'python38' and sys.version_info[:2] != (3, 8):
        environment = dict(os.environ, PYTHONHOME='/bot/python', PYTHONPATH='/bot/site-packages',
                           LD_LIBRARY_PATH='/bot/python/lib')
        os.execve('/bot/python/bin/python3.8',
                  ['/bot/python/bin/python3.8', '-s', '-u', __file__, *sys.argv[1:]], environment)
    # Redirect Python, native library and child-process logs before importing a bot.
    with os.fdopen(os.dup(1), 'wb') as protocol:
        os.dup2(2, 1)
        root = Path('/bot')
        sys.path[:0] = [str(root / spec.get('import_root', '')),
                       *(str(root / path) for path in spec.get('vendor_paths', ()))]
        for asset in spec.get('working_assets', ()):
            source = root / asset
            if source.is_dir():
                shutil.copytree(source, Path.cwd() / asset)
            else:
                shutil.copyfile(source, Path.cwd() / asset)
        from sc2.bot_ai import BotAI
        from sc2.client import Client
        from sc2.main import _play_game_ai

        if spec.get('compat'):
            from compat import legacy_imports
            legacy_imports()
        if 'file' in spec:
            from compat import load_single_file
            bot_type = load_single_file(Path('/bot') / spec['file'], spec)
        else:
            bot_type = getattr(importlib.import_module(spec['module']), spec['class'])
        bot = bot_type(**spec.get('kwargs', {}))
        if spec.get('ladder_mode'):
            # Same flags as WickedBot's upstream run.py --LadderServer without an opponent ID.
            bot.is_ladder, bot.opponent_id = True, 'None'
        if spec.get('disable_debug_service'):
            bot.debug_service.disabled = True
        if spec.get('disable_debug_draw'):
            Client._send_debug = discard_debug_draw
            print('arena: optional SDK debug overlays disabled; debug RPC remains forbidden', file=sys.stderr)
        if not isinstance(bot, BotAI):
            raise TypeError('upstream entry is not a BurnySC2 BotAI')
        if sys.argv[1] == '--check':
            return
        client = Client(Pipe(sys.stdin.buffer, protocol))
        options = {'step_time_limit': None} if spec.get('runtime') == 'python38' else {}
        asyncio.run(_play_game_ai(client, int(sys.argv[1]), bot, realtime=False,
                                 game_time_limit=None, **options))


if __name__ == '__main__':
    main()
