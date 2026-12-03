"""Package the CI player with matching official runtimes and external libraries."""
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[2]
WORK = Path('C:/streaming')
BUILD = Path('C:/b')
OUT = Path('C:/out')
GPU = os.environ.get('GPU_PACKAGE', 'AMD')
if GPU not in ('NVIDIA', 'AMD'):
    raise ValueError('Unknown GPU package: ' + GPU)
NAME = f'Veyra-2.2.2-RadioSub.3-{GPU}-Windows-x64'
STAGE = OUT / NAME
APP = STAGE / 'versions/2.2.2'


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def unpack(z, destination, prefix):
    for info in z.infolist():
        if info.is_dir() or not info.filename.startswith(prefix):
            continue
        name = info.filename[len(prefix):]
        parts = PurePosixPath(name).parts
        if not parts or any(p in ('.', '..') or ':' in p or '\\' in p for p in parts):
            raise ValueError('Invalid package path: ' + name)
        path = destination.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        with z.open(info) as src, path.open('wb') as dst:
            shutil.copyfileobj(src, dst)


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def stage():
    STAGE.mkdir(parents=True)
    if GPU == 'NVIDIA' and os.environ.get('NATIVE_RUN'):
        features = json.loads((BUILD / 'streaming-features.json').read_text(encoding='utf-8'))
        assert {'VEYRA_HAS_NGX_CORE_CACHE', 'VEYRA_HAVE_CUDA_DRIVER_HEADERS'} <= set(features)
        binary = (BUILD / 'veyra_qml_ui.exe').read_bytes()
        assert b'NvVFX_CreateEffect' in binary and b'nvngx_dlssnr' in binary
    with zipfile.ZipFile(WORK / f'Veyra-2.2.2-{GPU}-win64-portable.zip') as z:
        unpack(z, STAGE, f'Veyra-2.2.2-{GPU}-win64-portable/')
    manifest = json.loads((APP / 'package-manifest.json').read_text('utf-8-sig'))
    assert manifest['productSourceCommit'] == '52481824847b6ad20c9872af1fa3575ff8b74141'
    assert manifest['gpuPackage'] == GPU
    preserved = {x['path']: x['sha256'].lower() for x in manifest['files']
                 if x['path'].startswith(('runtime/', 'runtime_local/'))}
    for name, expected in preserved.items():
        assert sha(APP / name) == expected, name
    # Reuse only the previously released Python runtime and the pinned RIFE assets.
    with zipfile.ZipFile(WORK / 'Veyra-2.2.3-RadioSub-NVIDIA-Windows-x64.zip') as z:
        prefix = 'Veyra-2.2.3-RadioSub-NVIDIA-Windows-x64/'
        for rel in ('GameSub/runtime/', 'GameSub/libs/', 'versions/2.2.3/runtime/rife/'):
            destination = rel.replace('versions/2.2.3/', 'versions/2.2.2/')
            unpack(z, STAGE / destination, prefix + rel)
        for member in z.infolist():
            rel = member.filename.removeprefix(prefix + 'versions/2.2.3/')
            if (rel != member.filename and rel.startswith('licenses/frame-generation/')
                    and any(key in rel.lower() for key in ('rife', 'onnx', 'directml', 'vs-mlrt'))):
                target = APP / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(member))
    rife = {
        'onnxruntime.dll': 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40',
        'onnxruntime_providers_shared.dll': '265c8daf29637cb259cac8be9f08f2cd45f3883f0f0e4949cbfddd5b4cbec3b6',
        'DirectML.dll': '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1',
        'rife_v4.26.onnx': 'af25762dfec02a4bbb949decea63988b01fa56c46c0ff9dc66ac8e2f12cbb661',
        'rife_v4.22_lite.onnx': '2a1eca144923e6f5d9b10c07f8355883361ae378d67539e50bba1616effaa0cc',
    }
    for name, expected in rife.items():
        assert sha(APP / 'runtime/rife' / name) == expected, name

    shutil.copytree(ROOT / 'scripts/gamesub/python', STAGE / 'GameSub/app',
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    copy(ROOT / 'scripts/gamesub/engine.json', STAGE / 'GameSub/engine.json')
    copy(BUILD / 'veyra_qml_ui.exe', APP / 'veyra_qml_ui.exe')
    copy(BUILD / 'veyra_portable_launcher.exe', STAGE / 'Veyra.exe')
    shutil.copytree(ROOT / 'qml/Veyra', APP / 'qml/Veyra', dirs_exist_ok=True)
    copy(ROOT / 'i18n/catalog.json', APP / 'i18n/catalog.json')
    for path in (STAGE / 'portable-update-trust.json', APP / 'package-manifest.json', APP / 'veyra_update_worker.exe'):
        path.unlink(missing_ok=True)
    shaders = [p for p in (APP / 'shaders').rglob('*') if p.is_file()]
    expected_shaders = {item['path'] for item in manifest['files'] if item['path'].startswith('shaders/')}
    assert expected_shaders and {p.relative_to(APP).as_posix() for p in shaders} == expected_shaders
    for path in shaders:
        copy(BUILD / 'shaders' / path.relative_to(APP / 'shaders'), path)
    # Match the libraries actually used to link this executable, rather than borrowing
    # a different OpenSSL/FFmpeg ABI from a local installation.
    for prefix in (Path('C:/v/installed/x64-windows'), Path('C:/dovi')):
        for path in (prefix / 'bin').glob('*.dll'):
            copy(path, APP / path.name)
    for path in (Path(os.environ['VCToolsRedistDir']) / 'x64/Microsoft.VC143.CRT').glob('*.dll'):
        copy(path, APP / path.name)
    # Private data and game audio never enter the portable distribution.
    assert not list(STAGE.rglob('*.sqlite'))
    for name, expected in preserved.items():
        assert sha(APP / name) == expected, 'Official GPU runtime changed: ' + name
    (STAGE / 'START-HERE.txt').write_text(
        f'Veyra 2.2.2-RadioSub.3 | {GPU} | Windows x64\n\n'
        'PS5 Remote Play、Moonlight / Sunshine、Xbox 家庭串流已编入。\n'
        '完整解压到新目录，运行 Veyra.exe。字幕数据库单独放到 GameSub 目录。\n'
        '支持 Radio_library_CHS.sqlite、Radio_library_CHT.sqlite、library.sqlite。\n'
        'Shift+F7 开关电台/播客字幕。更新数据库不需要更新程序。\n'
        f'保留官方 2.2.2 {GPU} 组件，包含 RIFE。官方应用自动更新关闭。\n'
        'CI 使用本地模拟主机与合成音频验证；真实主机连接和端到端同步仍需实测。\n', encoding='utf-8-sig')
    for path in (Path('C:/v/installed/x64-windows-static/share')).glob('*/copyright'):
        copy(path, APP / 'licenses/streaming' / path.parent.name / 'copyright')
    if GPU == 'NVIDIA' and os.environ.get('NATIVE_RUN'):
        with zipfile.ZipFile(WORK / 'Veyra-2.2.2-RadioSub.3-AMD-Windows-x64.zip') as z:
            unpack(z, APP / 'licenses/streaming',
                   'Veyra-2.2.2-RadioSub.3-AMD-Windows-x64/versions/2.2.2/licenses/streaming/')
        assert len(list((APP / 'licenses/streaming').glob('*/copyright'))) == 20
    for name in ('THIRD_PARTY_NOTICES.md', 'LICENSE'):
        copy(ROOT / name, APP / name)
    info = {'version': '2.2.2-RadioSub.3', 'gpu_package': GPU, 'commit': os.environ['GITHUB_SHA'],
            'ci_run': os.environ['GITHUB_RUN_ID'],
            'native_source_commit': os.environ.get('NATIVE_SOURCE_SHA', os.environ['GITHUB_SHA']),
            'native_ci_run': os.environ.get('NATIVE_RUN', os.environ['GITHUB_RUN_ID']),
            'features': json.loads((BUILD / 'streaming-features.json').read_text(encoding='utf-8')),
            'native_tests': json.loads((BUILD / 'streaming-tests.json').read_text(encoding='utf-8')),
            'preserved_official_gpu_runtime_files': len(preserved),
            'rebuilt_shaders': len(shaders), 'subtitle_database_bundled': False,
            'hardware_streaming_tested': False, 'application_sha256': sha(APP / 'veyra_qml_ui.exe')}
    (STAGE / 'BUILD-INFO.json').write_text(json.dumps(info, indent=2) + '\n')


def smoke():
    # Exercise the shipped executable, resampler and shipped Python worker together.
    sys.path.insert(0, str(ROOT / 'scripts/gamesub/python'))
    import numpy as np
    import soundfile as sf
    from scipy.signal import chirp, resample_poly
    from gamesub.config import Config
    from gamesub.fingerprint import Library
    cfg = Config.load(STAGE / 'GameSub/engine.json')
    rate = cfg.rate
    rng = np.random.default_rng(29381)
    samples = np.zeros(12 * rate, dtype='float32')
    for at in np.arange(0, 11.6, .13):
        t = np.arange(round(.29 * rate)) / rate
        part = .22 * np.hanning(len(t)) * chirp(t, rng.uniform(200, 1800), .29, rng.uniform(700, 3700))
        start = round(at * rate)
        samples[start:start + len(t)] += part
    fixture = WORK / 'synthetic.wav'
    sf.write(fixture, samples, rate)
    db = STAGE / 'GameSub/library.sqlite'
    lib = Library(db, cfg)
    lib.add(fixture, 'streaming-ci-fixture', 'Synthetic test', {'kind': 'podcast'})
    lib.db.execute('INSERT INTO cue VALUES(1,0,12,?,?,NULL)', ('Synthetic radio fixture.', '串流字幕测试。'))
    lib.db.commit()
    lib.db.close()
    stereo = np.repeat(resample_poly(samples, 640, 147)[:, None], 2, axis=1)
    sf.write(WORK / 'input-48k.wav', stereo, 48000, subtype='PCM_16')
    result = OUT / 'caption-smoke.json'
    try:
        subprocess.run([str(APP / 'veyra_qml_ui.exe'), '--gamesub-self-test', str(WORK / 'input-48k.wav'), str(result)],
                       check=True, timeout=90, cwd=APP)
        data = json.loads(result.read_text(encoding='utf-8'))
        assert data['version'] == '2.2.2-RadioSub.3', data
        assert data['pass'] and data['pause_clears_and_detaches'] and data['audio_id'] == 'streaming-ci-fixture', data
        print(json.dumps(data, ensure_ascii=True), flush=True)
    finally:
        db.unlink(missing_ok=True)
        for suffix in ('-wal', '-shm', '-journal'):
            db.with_name(db.name + suffix).unlink(missing_ok=True)


def package():
    assert json.loads((OUT / 'caption-smoke.json').read_text(encoding='utf-8'))['pass']
    for path in STAGE.rglob('*'):
        if path.is_file() and path.suffix.lower() in ('.sqlite', '.rpf', '.srt', '.vtt'):
            raise ValueError('Unexpected user data in package: ' + str(path))
    archive = OUT / (NAME + '.zip')
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED, compresslevel=2) as z:
        for path in sorted(STAGE.rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
                z.write(path, path.relative_to(OUT).as_posix())
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
    nvidia_repackage = GPU == 'NVIDIA' and bool(os.environ.get('NATIVE_RUN'))
    source = OUT / ('Veyra-2.2.2-RadioSub.3-NVIDIA-source.zip' if nvidia_repackage
                    else 'Veyra-2.2.2-RadioSub.3-source.zip')
    subprocess.run(['git', 'archive', '--format=zip', '--prefix=Veyra-RadioSub-source/', '-o', str(source), 'HEAD'], check=True)
    if nvidia_repackage:
        # The unchanged FFmpeg and streaming dependency sources are already
        # attached to this release; preserve those and the existing AMD assets.
        (OUT / 'SHA256SUMS-NVIDIA.txt').write_text(
            ''.join(sha(p) + '  ' + p.name + '\n' for p in (archive, source)), encoding='ascii')
        return
    for name in ('FFmpeg-9.0.2-Veyra-patched-source.zip', 'Veyra-2.2.1-remoteplay-dovi-source.zip',
                 'Veyra-2.2.2-rdna3-network-source.zip'):
        copy(WORK / name, OUT / name)
    # Exact reviewed third-party source with its recursive submodules; patches
    # and build instructions are in the accompanying application source archive.
    with zipfile.ZipFile(OUT / 'Veyra-2.2.2-RadioSub.3-streaming-dependencies-source.zip', 'x', zipfile.ZIP_DEFLATED) as z:
        for name in ('chiaki-clean', 'moonlight'):
            tree = WORK / name
            modules = subprocess.check_output(['git', '-C', str(tree), 'submodule', 'status', '--recursive'], text=True)
            repos = [(tree, name)]
            repos += [(tree / line.split()[1], name + '/' + line.split()[1])
                      for line in modules.splitlines() if line.strip()]
            for repo, prefix in repos:
                # Read Git objects, not Windows filesystem links. Chiaki has
                # Switch-only directory symlinks which Windows cannot stat.
                data = subprocess.check_output(['git', '-C', str(repo), 'archive', '--format=tar', 'HEAD'])
                with tarfile.open(fileobj=io.BytesIO(data)) as source:
                    for member in source:
                        target = prefix + '/' + member.name
                        if member.isfile():
                            z.writestr(target, source.extractfile(member).read())
                        elif member.issym():
                            entry = zipfile.ZipInfo(target)
                            entry.create_system = 3
                            entry.external_attr = (0o120777 << 16)
                            z.writestr(entry, member.linkname.encode('utf-8'))
        # Binary-cache hits do not leave a buildtrees/src directory. Include the
        # exact archive and complete recipe even when a library was cached.
        for dep in ('libdatachannel', 'libjuice', 'usrsctp', 'libsrtp', 'plog', 'nlohmann-json'):
            port = ROOT / 'scripts/xbox/vcpkg-overlay' / dep
            if not port.is_dir():
                port = Path('C:/v/ports') / dep
            text = (port / 'portfile.cmake').read_text(encoding='utf-8')
            metadata = json.loads((port / 'vcpkg.json').read_text(encoding='utf-8'))
            version = metadata.get('version', metadata.get('version-semver', metadata.get('version-string')))
            repository = re.search(r'\bREPO\s+([^\s)]+)', text).group(1)
            ref = re.search(r'\bREF\s+([^\s)]+)', text).group(1).strip('"')
            ref = ref.replace('${VERSION}', version).replace('${PORT_VERSION}', version)
            expected = re.search(r'\bSHA512\s+([a-fA-F0-9]{128})', text).group(1).lower()
            path = WORK / (dep + '-source.tar.gz')
            urllib.request.urlretrieve(f'https://github.com/{repository}/archive/{ref}.tar.gz', path)
            with path.open('rb') as f:
                assert hashlib.file_digest(f, 'sha512').hexdigest() == expected, dep
            z.write(path, 'dependencies/' + path.name)
            for path in port.rglob('*'):
                if path.is_file():
                    z.write(path, 'vcpkg-ports/' + dep + '/' + path.relative_to(port).as_posix())
    (OUT / 'SHA256SUMS.txt').write_text(''.join(sha(p) + '  ' + p.name + '\n' for p in sorted(OUT.glob('*.zip'))), encoding='ascii')


if __name__ == '__main__':
    {'stage': stage, 'smoke': smoke, 'package': package}[sys.argv[1]]()
