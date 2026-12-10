"""Build verified bot images without executing any upstream code on the host."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

from .gateway import DOCKER, sandbox

HERE = Path(__file__).resolve().parent
CONFIGS = HERE.parents[1] / 'configs'
ROSTER = CONFIGS / 'oss-roster.json'
DEPENDENCIES = CONFIGS / 'oss-dependencies.txt'
BUILD_FILES = ('Dockerfile', 'player.py', 'compat.py', 'wire.py')
LABEL = 'org.llmbattleground.oss.recipe'
MAX_DOWNLOAD = 64 * 1024 * 1024


def roster():
    return json.loads(ROSTER.read_text(encoding='utf-8'))


def dependency_lock(spec):
    name = spec.get('dependency_lock')
    if name is None:
        return DEPENDENCIES
    if not re.fullmatch(r'oss-[a-z0-9-]+\.txt', name):
        raise ValueError('invalid candidate dependency lock name')
    path = CONFIGS / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != spec['dependency_sha256']:
        raise ValueError('candidate dependency lock hash mismatch')
    return path


def build_files(spec):
    dockerfile = spec.get('dockerfile', 'Dockerfile')
    if dockerfile not in ('Dockerfile', 'Dockerfile.bottato'):
        raise ValueError('unknown candidate Dockerfile')
    return ((HERE / (dockerfile if name == 'Dockerfile' else name), name) for name in BUILD_FILES)


def recipe(spec):
    hasher = hashlib.sha256(json.dumps(spec, ensure_ascii=False, sort_keys=True).encode())
    for path in (dependency_lock(spec), *(path for path, _ in build_files(spec))):
        hasher.update(hashlib.sha256(path.read_bytes()).digest())
    return hasher.hexdigest()


def image_tag(spec):
    revision = spec['sha256'] if spec.get('source') == 'aiarena' else spec['commit']
    return f"llmbattleground/oss-{spec['id']}:{revision[:12]}"


def docker(*args, timeout=15):
    return subprocess.run((*DOCKER, *args), check=True, capture_output=True, timeout=timeout).stdout


def require_local_engine():
    host = json.loads(docker('context', 'inspect', 'desktop-linux', '--format', '{{json .Endpoints.docker.Host}}'))
    if host != 'npipe:////./pipe/dockerDesktopLinuxEngine':
        raise RuntimeError('Docker Desktop must use the local Linux engine named pipe')
    if docker('info', '--format', '{{.OSType}}/{{.Architecture}}').strip() != b'linux/x86_64':
        raise RuntimeError('Docker Desktop requires a Linux/x86-64 engine')


def inspect_image(spec):
    if spec.get('entry', {}).get('runtime') == 'native':
        from .native import image
        return image(spec)
    info = json.loads(docker('image', 'inspect', '--format', '{{json .}}', image_tag(spec)))
    config = info['Config']
    if (info['Os'] != 'linux' or info['Architecture'] != 'amd64' or config.get('Volumes')
            or not re.fullmatch(r'sha256:[0-9a-f]{64}', info['Id'])
            or (config.get('Labels') or {}).get(LABEL) != recipe(spec)):
        raise RuntimeError('installed image differs from the locked recipe or declares volumes')
    return info['Id']


def download(url):
    with urlopen(url, timeout=30) as reply:
        data = reply.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise RuntimeError(f'download exceeds limit: {url}')
    return data


def verified(path, url, sha):
    data = path.read_bytes() if path.is_file() else download(url)
    if hashlib.sha256(data).hexdigest() != sha:
        raise RuntimeError(f'SHA-256 mismatch: {url}')
    return data


def wheelhouse(target, cache, lock=DEPENDENCIES):
    target.mkdir()
    for line in lock.read_text(encoding='utf-8').splitlines():
        package, version, sha = re.fullmatch(r'(\S+)==(\S+) --hash=sha256:([0-9a-f]{64})', line).groups()
        cached = [p for p in cache.glob(f'{package}-{version}*')
                  if p.name.endswith(('.whl', '.tar.gz')) and re.fullmatch(r'[A-Za-z0-9_.-]+', p.name)]
        if len(cached) == 1:
            (target / cached[0].name).write_bytes(verified(cached[0], cached[0].name, sha))
            continue
        url = f'https://pypi.org/pypi/{package}/{version}/json'
        files = [f for f in json.loads(download(url))['urls'] if f['digests']['sha256'] == sha]
        if len(files) != 1 or not files[0]['url'].startswith('https://files.pythonhosted.org/'):
            raise RuntimeError(f'locked PyPI artifact is unavailable: {package}=={version}')
        file = files[0]
        name = file['filename']
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', name):
            raise RuntimeError(f'invalid PyPI artifact name: {package}')
        (target / name).write_bytes(verified(cache / name, file['url'], sha))


def stage_bot(spec, target, cache):
    aiarena = spec.get('source') == 'aiarena'
    if aiarena:
        path = cache / spec['archive']
        if not path.is_file():
            raise RuntimeError(f"download the pinned AI Arena ZIP from {spec['page']} and place it at {path}")
        archive = verified(path, spec['page'], spec['sha256'])
    else:
        path = cache / spec.get('cache_file', f"{spec['repository'].rsplit('/', 1)[1]}.zip")
        archive = verified(path, spec['archive'], spec['sha256'])
    with ZipFile(io.BytesIO(archive)) as zip_file:
        prefixes = tuple(spec['include'])
        for item in zip_file.infolist():
            if item.is_dir():
                continue
            parts = PurePosixPath(item.filename).parts
            if not parts or any(part in ('.', '..', '/') or '\\' in part or ':' in part for part in parts):
                raise RuntimeError('invalid path in upstream ZIP')
            if not aiarena:
                if len(parts) < 2:
                    raise RuntimeError('invalid path in upstream ZIP')
                parts = parts[1:]
            relative = '/'.join(parts)
            if not any(relative == prefix or relative.startswith(prefix + '/') for prefix in prefixes):
                continue
            if aiarena and (relative.endswith(('.pyc', '.pyd', '.dll'))
                            or relative.endswith('.so') and spec['entry'].get('runtime') != 'python38'
                            and not relative.endswith('.cpython-312-x86_64-linux-gnu.so')):
                continue
            path = target.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(zip_file.read(item))
    license_file = spec.get('license_file')
    if (not aiarena or license_file is not None) and (not license_file or not (target / license_file).is_file()):
        raise RuntimeError('upstream license missing from build context')
    # Ladder match history is absent from the download and starts empty in each sandbox.
    for name in spec.get('empty_files', ()):
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=False)


def install(specs, cache):
    require_local_engine()
    with tempfile.TemporaryDirectory(prefix='sc2-oss-deps-') as work:
        for spec in specs:
            if spec.get('entry', {}).get('runtime') == 'native':
                from .native import install as install_native
                runtime = spec['entry'].get('dotnet')
                install_native(spec, cache / spec['archive'], cache / runtime['archive'] if runtime else None)
                continue
            lock = dependency_lock(spec)
            wheels = Path(work) / lock.stem
            if not wheels.exists():
                wheelhouse(wheels, cache, lock)
            with tempfile.TemporaryDirectory(prefix='sc2-oss-build-') as temp:
                stage = Path(temp)
                for path, name in build_files(spec):
                    shutil.copyfile(path, stage / name)
                shutil.copyfile(lock, stage / 'dependencies.txt')
                shutil.copytree(wheels, stage / 'wheelhouse')
                stage_bot(spec, stage / 'bot', cache)
                for component in spec.get('components', ()):
                    name = component['directory']
                    if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
                        raise ValueError('invalid component directory')
                    directory = stage / 'bot' / name
                    directory.mkdir()
                    stage_bot(component, directory, cache)
                (stage / 'entry.json').write_text(json.dumps(spec['entry']), encoding='utf-8')
                iid = stage / 'image-id.txt'
                subprocess.run((*DOCKER, 'build', '--platform', 'linux/amd64', '--network', 'none',
                                '--label', f'{LABEL}={recipe(spec)}', '--iidfile', str(iid), str(stage)),
                               check=True, timeout=300)
                image = iid.read_text(encoding='ascii').strip()
                subprocess.run(sandbox(image, '--check', name='sc2-oss-check-' + stage.name,
                                       reports=spec.get('reports', False), data=spec.get('data', False),
                                       logs=spec.get('logs', False)),
                               stdin=subprocess.DEVNULL, check=True, timeout=45)
                docker('image', 'tag', image, image_tag(spec))
                print(f"{spec['id']}: {inspect_image(spec)}", flush=True)


def main():
    specs = {spec['id']: spec for spec in roster()}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bot', nargs='*', help='Roster ID(s); omit to install the entire roster')
    parser.add_argument('--cache', type=Path, default=Path(tempfile.gettempdir()) / 'sc2-oss-cache',
                        help='Optional directory of previously downloaded pinned artifacts')
    args = parser.parse_args()
    unknown = set(args.bot) - specs.keys()
    if unknown:
        parser.error(f'unknown roster IDs: {", ".join(sorted(unknown))}')
    install([specs[key] for key in args.bot] if args.bot else specs.values(), args.cache)


if __name__ == '__main__':
    main()
