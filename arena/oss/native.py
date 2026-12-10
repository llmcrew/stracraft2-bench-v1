"""Pinned native ladder images using the existing referee and Docker sandbox."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
RUNTIME = HERE / 'native_runtime'
LABEL = 'org.llmbattleground.oss.native.recipe'
BUILD_FILES = ('Dockerfile', 'proxy.py')
DEPENDENCY_LABEL = 'org.llmbattleground.oss.native.dependencies'
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_EXPANDED = 256 * 1024 * 1024

def dependency_spec():
    from .install import roster
    return next(spec for spec in roster() if spec['id'] == 'roachrush' and spec['entry'].get('runtime') != 'native')


def recipe(spec):
    digest = hashlib.sha256(json.dumps(spec, sort_keys=True).encode())
    for name in BUILD_FILES:
        digest.update((RUNTIME / name).read_bytes())
    digest.update((HERE / 'wire.py').read_bytes())
    digest.update(Path(__file__).read_bytes())
    from .install import recipe as parent_recipe
    digest.update(parent_recipe(dependency_spec()).encode())
    return digest.hexdigest()


def image_tag(spec):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', spec['id']):
        raise ValueError('invalid native candidate ID')
    return f"llmbattleground/oss-native-{spec['id']}:{recipe(spec)[:16]}"


def image(spec):
    from .install import docker, inspect_image, require_local_engine
    require_local_engine()
    dependency_id = inspect_image(dependency_spec())
    info = json.loads(docker('image', 'inspect', '--format', '{{json .}}', image_tag(spec)))
    config = info['Config']
    if (spec['entry']['runtime'] != 'native' or info['Os'] != 'linux'
            or info['Architecture'] != 'amd64' or config.get('Volumes')
            or config.get('User') != '65534:65534'
            or not re.fullmatch(r'sha256:[0-9a-f]{64}', info['Id'])
            or (config.get('Labels') or {}).get(LABEL) != recipe(spec)
            or (config.get('Labels') or {}).get(DEPENDENCY_LABEL) != dependency_id):
        raise RuntimeError('native image differs from the locked recipe or isolation policy')
    return info['Id']


def command(spec, image, player_id, name):
    from .gateway import sandbox
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', image):
        raise ValueError('native runtime requires an immutable image ID')
    if player_id not in (1, 2) or spec['race'] not in ('Terran', 'Protoss', 'Zerg'):
        raise ValueError('invalid referee-assigned native participant')
    args = list(sandbox(image, str(player_id), spec['race'], name=name))
    args[args.index('/opt/arena/player.py')] = '/opt/arena/native_proxy.py'
    return tuple(args)


def relative_path(value):
    path = PurePosixPath(value)
    if (not path.parts or path.is_absolute() or any(part in ('.', '..') for part in value.split('/'))
            or '\\' in value or ':' in value):
        raise ValueError('invalid native archive path')
    return path


def stage(spec, archive, target):
    if archive.stat().st_size > MAX_ARCHIVE:
        raise ValueError('native archive exceeds size limit')
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != spec['sha256']:
        raise ValueError('native archive SHA-256 mismatch')
    selected = set(spec['include'])
    seen = set()
    with ZipFile(io.BytesIO(data)) as source:
        if sum(item.file_size for item in source.infolist()) > MAX_EXPANDED:
            raise ValueError('expanded native archive exceeds size limit')
        for item in source.infolist():
            path = relative_path(item.filename.rstrip('/'))
            if stat.S_ISLNK(item.external_attr >> 16):
                raise ValueError('native archive contains a symlink')
            if not any(str(path) == p or str(path).startswith(p + '/') for p in selected):
                continue
            if str(path) in seen:
                raise ValueError('duplicate native archive entry')
            seen.add(str(path))
            destination = target.joinpath(*path.parts)
            if item.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source.read(item))
    for required in selected:
        if not target.joinpath(*relative_path(required).parts).exists():
            raise ValueError(f'missing selected native asset: {required}')


def install(spec, archive, runtime=None):
    from .gateway import DOCKER
    from .install import image_tag as parent_tag, inspect_image, require_local_engine
    require_local_engine()
    dependency = dependency_spec()
    dependency_id = inspect_image(dependency)
    with tempfile.TemporaryDirectory(prefix='sc2-native-build-') as directory:
        root = Path(directory)
        stage(spec, Path(archive), root / 'bot')
        (root / 'runtime').mkdir()
        runtime_spec = spec['entry'].get('dotnet')
        if runtime_spec:
            # Official runtime archive only; never execute an upstream installer on the host.
            import tarfile
            if runtime is None:
                raise ValueError('provide the pinned official .NET runtime tarball')
            runtime = Path(runtime)
            if runtime.stat().st_size > MAX_ARCHIVE:
                raise ValueError('.NET runtime archive exceeds size limit')
            data = runtime.read_bytes()
            if hashlib.sha256(data).hexdigest() != runtime_spec['sha256']:
                raise ValueError('.NET runtime SHA-256 mismatch')
            with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as source:
                members = source.getmembers()
                if sum(item.size for item in members) > MAX_EXPANDED:
                    raise ValueError('expanded .NET runtime exceeds size limit')
                for member in members:
                    if not (member.isfile() or member.isdir()):
                        raise ValueError('.NET runtime archive contains non-regular entries')
                    name = member.name.removeprefix('./').rstrip('/')
                    if name not in ('', '.') or not member.isdir():
                        relative_path(name)
                source.extractall(root / 'runtime', members=members, filter='data')
        for filename in BUILD_FILES:
            shutil.copyfile(RUNTIME / filename, root / filename)
        shutil.copyfile(HERE / 'wire.py', root / 'wire.py')
        (root / 'entry.json').write_text(json.dumps(spec['entry']), encoding='utf-8')
        # Licenses are fetched from the pinned upstream source, supplied as verified bytes in the spec.
        license_text = spec.get('license_text')
        if not license_text:
            raise ValueError('native candidate requires its upstream license text')
        (root / 'bot' / 'UPSTREAM-LICENSE').write_text(license_text, encoding='utf-8')
        subprocess.run((*DOCKER, 'build', '--platform', 'linux/amd64', '--network', 'none',
                        '--build-arg', f'DEPENDENCIES_IMAGE={parent_tag(dependency)}',
                        '--label', f'{LABEL}={recipe(spec)}',
                        '--label', f'{DEPENDENCY_LABEL}={dependency_id}', '--tag', image_tag(spec), str(root)),
                       check=True, timeout=300)
    return image(spec)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--bot', required=True)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--dotnet-runtime', type=Path)
    args = parser.parse_args()
    specs = json.loads(args.manifest.read_text(encoding='utf-8'))['deployable_specs']
    spec = next(item for item in specs if item['id'] == args.bot)
    print(install(spec, args.archive, args.dotnet_runtime), flush=True)


if __name__ == '__main__':
    main()
