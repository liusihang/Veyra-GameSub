"""Build and test the official-style GPU installer on a disposable Windows runner."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
GPU = os.environ['GPU_PACKAGE']
assert GPU in ('NVIDIA','AMD')
OUT = Path('C:/out')/GPU
BUILD = Path('C:/b')
WORK = Path('C:/streaming')
ABI = Path('C:/v/installed/x64-windows')
VERSION = os.environ['VEYRA_FULL_VERSION']
APP = OUT/'app-stage'
GAMESUB = WORK/'gamesub-runtime'
TARGET = OUT/f'Veyra-{VERSION}-{GPU}-win64-setup.exe'
HARDWARE = ('Remote Play', 'Moonlight', 'Xbox', f'{GPU} hardware effects')
INNO_FILE = 'innosetup-7.1.1-x64.exe'
INNO_SHA = '8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0'
RIFE = {
    'onnxruntime.dll': 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40',
    'onnxruntime_providers_shared.dll': '265c8daf29637cb259cac8be9f08f2cd45f3883f0f0e4949cbfddd5b4cbec3b6',
    'DirectML.dll': '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1',
    'rife_v4.26.onnx': 'af25762dfec02a4bbb949decea63988b01fa56c46c0ff9dc66ac8e2f12cbb661',
    'rife_v4.22_lite.onnx': '2a1eca144923e6f5d9b10c07f8355883361ae378d67539e50bba1616effaa0cc',
}


def run(*args, timeout=240, cwd=ROOT, env=None):
    print('RUN', *args, flush=True)
    return subprocess.run([str(x) for x in args], timeout=timeout, cwd=cwd, env=env, check=True)


def digest(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def write(p, obj):
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2)+'\n', encoding='utf8')


def copy(p, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, dest)


def unpack(z, prefix, dest, validate):
    seen = set()
    for i in z.infolist():
        if i.is_dir() or not i.filename.startswith(prefix):
            continue
        name = i.filename[len(prefix):]
        validate(name)
        if name.casefold() in seen or stat.S_ISLNK(i.external_attr >> 16):
            raise ValueError(f'Duplicate or symlink in donor: {name}')
        seen.add(name.casefold())
        p = dest/name
        p.parent.mkdir(parents=True, exist_ok=True)
        with z.open(i) as src, p.open('xb') as out:
            shutil.copyfileobj(src, out)
    if not seen:
        raise ValueError(f'Missing donor prefix: {prefix}')


def stage_app(installer):
    qml = installer.qml
    APP.mkdir()
    official = WORK/f'Veyra-{VERSION}-{GPU}-win64-portable.zip'
    with zipfile.ZipFile(official) as z:
        prefixes = [n.removesuffix('package-manifest.json') for n in z.namelist()
                    if n.endswith(('/app/package-manifest.json', f'/versions/{VERSION}/package-manifest.json'))]
        assert len(prefixes) == 1, prefixes
        unpack(z, prefixes[0], APP, qml.relative)
    manifest = read(APP/'package-manifest.json')
    assert manifest['gpuPackage'] == GPU and manifest['version'] == VERSION
    preserved = {x['path']: x['sha256'].lower() for x in manifest['files']
                 if x['path'].startswith(('runtime/', 'runtime_local/'))}
    actual = {p.relative_to(APP).as_posix() for parent in ('runtime', 'runtime_local')
              for p in (APP/parent).rglob('*') if p.is_file()}
    assert actual == set(preserved), sorted(actual ^ preserved.keys())
    if GPU == 'NVIDIA':
        assert any(p.lower().endswith('/nvvfxvideoframegeneration.dll') for p in preserved)
        assert any(p.lower().endswith('/nvngx_dlssg.dll') for p in preserved)
    else:
        assert any('fidelityfx' in p.lower() for p in preserved)
        assert not any(p.lower().startswith('runtime/nvidia-vfg/') for p in preserved)
        if hasattr(installer.portable, 'check_vendor_vfg_paths'):
            installer.portable.check_vendor_vfg_paths(GPU, VERSION, (x['path'] for x in manifest['files']))
    for name, expected in preserved.items():
        assert digest(APP/name) == expected, name
    if not (APP/'runtime/rife').exists():
        with zipfile.ZipFile(WORK/'Veyra-2.2.3-RadioSub-NVIDIA-Windows-x64.zip') as z:
            prefix = 'Veyra-2.2.3-RadioSub-NVIDIA-Windows-x64/versions/2.2.3/'
            unpack(z, prefix+'runtime/rife/', APP/'runtime/rife', qml.relative)
            for info in z.infolist():
                rel = info.filename.removeprefix(prefix)
                if (not info.is_dir() and rel != info.filename
                        and rel.startswith('licenses/frame-generation/')
                        and any(k in rel.lower() for k in ('rife', 'onnx', 'directml', 'vs-mlrt'))):
                    qml.relative(rel)
                    if not (APP/rel).exists():
                        (APP/rel).parent.mkdir(parents=True, exist_ok=True)
                        (APP/rel).write_bytes(z.read(info))
        for name, expected in RIFE.items():
            assert digest(APP/'runtime/rife'/name) == expected, name
    for reserved in ('package-manifest.json', 'veyra_update_worker.exe'):
        (APP/reserved).unlink(missing_ok=True)
    for stale in ('shaders', 'qml/Veyra', 'virtualcam', 'GameSub'):
        if (APP/stale).is_dir():
            shutil.rmtree(APP/stale)
    shutil.copytree(BUILD/'shaders', APP/'shaders')
    shutil.copytree(ROOT/'qml/Veyra', APP/'qml/Veyra')
    for name in ('veyra_qml_ui.exe', 'veyra_frame_analyzer.exe'):
        copy(BUILD/name, APP/name)
    for name in ('veyra-camera-setup.exe', 'veyra-virtualcam64.dll'):
        copy(BUILD/'virtualcam'/name, APP/'virtualcam'/name)
    copy(BUILD/'virtualcam-x86/virtualcam/veyra-virtualcam32.dll', APP/'virtualcam/veyra-virtualcam32.dll')
    for name in ('LICENSE','THIRD_PARTY_NOTICES.md','i18n/catalog.json'):
        copy(ROOT/name, APP/name)
    for prefix in (ABI, Path('C:/dovi')):
        for p in (prefix/'bin').glob('*.dll'):
            copy(p, APP/p.name)
    for p in (ABI/'share').glob('*/copyright'):
        copy(p, APP/'licenses/ci'/p.parent.name/'copyright')
    for p in Path('C:/v/installed/x64-windows-static/share').glob('*/copyright'):
        copy(p, APP/'licenses/streaming'/p.parent.name/'copyright')
    for p in (Path(os.environ['VCToolsRedistDir'])/'x64/Microsoft.VC143.CRT').glob('*.dll'):
        copy(p, APP/p.name)
    for name, expected in preserved.items():
        assert digest(APP/name) == expected, name
    rows = []
    for p in sorted(APP.rglob('*')):
        if p.is_file():
            name = p.relative_to(APP).as_posix()
            rows.append(dict(path=name, size=p.stat().st_size, sha256=digest(p)))
    assert len({x['path'].casefold() for x in rows}) == len(rows)
    write(APP/'package-manifest.json', {
        **manifest, 'files': rows, 'localOnly': True, 'releaseReady': False,
        'productSourceCommit': os.environ['GITHUB_SHA']})
    return official, preserved, len(rows)


def stage_gamesub():
    sys.path.insert(0, str(ROOT/'scripts/gamesub'))
    from stage_runtime import prepare, copy_runtime, copy_libs, stage_hud
    runtime = WORK/'gamesub-wheel-cache/python.zip'
    libs = WORK/'gamesub-wheel-cache/libs'
    prepare(runtime, libs, compact=True)
    GAMESUB.mkdir()
    copy_runtime(runtime, GAMESUB/'runtime')
    copy_libs(libs, GAMESUB/'libs', compact=True)
    shutil.copytree(ROOT/'scripts/gamesub/python', GAMESUB/'app',
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    copy(ROOT/'scripts/gamesub/engine.json', GAMESUB/'engine.json')
    stage_hud(GAMESUB/'ui')
    for name in ('gamesub_compat.dll', 'gs_stream_native.dll'):
        paths = list(Path('C:/gs-native').rglob(name))
        assert len(paths) == 1
        copy(paths[0], GAMESUB/'app/gamesub'/name)
    run(GAMESUB/'runtime/python.exe', '-B', '-c',
        'import ctypes,pathlib,zstandard,numba,numpy,scipy,soundfile,gamesub.prepare_resources; '
        'p=pathlib.Path(gamesub.prepare_resources.__file__).parent; '
        '[ctypes.CDLL(str(p/n)) for n in ("gamesub_compat.dll","gs_stream_native.dll")]',
        timeout=60)


def build():
    OUT.mkdir(parents=True)
    spec = importlib.util.spec_from_file_location('installer', ROOT/'scripts/package-windows-installer.py')
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    official, runtime, nfiles = stage_app(installer)
    if not GAMESUB.exists():
        stage_gamesub()
    compiler = WORK/'inno-7.1.1'
    if not (compiler/'ISCC.exe').is_file():
        run('gh','release','download','is-7_1_1','-R','jrsoftware/issrc','-p',INNO_FILE,'-D',WORK,timeout=180)
        assert digest(WORK/INNO_FILE) == INNO_SHA
        run(WORK/INNO_FILE, '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-',
            '/DIR='+str(compiler), '/LOG='+str(OUT/'inno-install.log'), timeout=150)
    scratch = OUT/'iscc-work'
    scratch.mkdir()
    installer.build_setup(argparse.Namespace(stage=APP.resolve(), build=BUILD.resolve(),
        local_test=True, output=OUT, work_dir=scratch, iscc=compiler/'ISCC.exe',
        sign_tool=None, log=OUT/'iscc.log', gamesub_runtime=GAMESUB.resolve(),
        extra_models={f'runtime/rife/{name}': identity
                      for name,identity in RIFE.items() if name.endswith('.onnx')}))
    source = OUT/f'Veyra-{VERSION}-GameSub-{GPU}-source.zip'
    run('git','archive','--format=zip','--prefix=Veyra-GameSub-source/','-o',source,'HEAD',timeout=90)
    (OUT/'SHA256SUMS.txt').write_text(''.join(digest(p)+'  '+p.name+'\n' for p in (TARGET,source)),
                                     encoding='ascii')
    write(OUT/'BUILD-INFO.json',dict(version=VERSION, flavor=GPU, commit=os.environ['GITHUB_SHA'],
        installer=TARGET.name, bytes=TARGET.stat().st_size, sha256=digest(TARGET), inno='7.1.1 x64',
        official_donor=official.name, official_donor_sha256=digest(official),
        official_runtime_files_verified=len(runtime), app_stage_files=nfiles,
        official_online_update=False, authenticode_signed=False, gamesub_database_bundled=False,
        features=read(BUILD/'streaming-features.json'), tests=read(BUILD/'streaming-tests.json'),
        hardware_not_tested=HARDWARE,
        upstream_corresponding_source=f'https://github.com/Likely7/Veyra-NRVideo/releases/tag/v{VERSION}-sources'))


def smoke():
    installed = OUT/'installed-smoke'
    run(TARGET,'/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-','/TASKS=',
        '/DIR='+str(installed),'/LOG='+str(OUT/'installer-smoke.log'),timeout=290)
    app = installed/('app' if VERSION=='2.2.4' else 'versions/'+VERSION)
    g = installed/'GameSub'
    assert (installed/'current-version.txt').read_text().splitlines()[0] == VERSION
    assert (installed/'veyra-installation.txt').read_text() == 'Veyra.Win64.'+GPU
    assert (installed/'unins000.exe').is_file()
    assert digest(TARGET)==read(OUT/'BUILD-INFO.json')['sha256']
    for path in ('veyra_qml_ui.exe','veyra_frame_analyzer.exe','veyra_update_worker.exe',
                 'virtualcam/veyra-virtualcam32.dll','virtualcam/veyra-virtualcam64.dll',
                 'virtualcam/veyra-camera-setup.exe'):
        p = app/path
        assert p.is_file()
        if (APP/path).exists():
            assert digest(p)==digest(APP/path)
    assert not (g/'resources.json').exists() and not (g/'police').exists()
    # Install the synthetic compact fixture, which uses the same launcher/module as a full database.
    sys.path[:0] = [str(ROOT/'scripts/gamesub/python'), str(ROOT/'scripts/gamesub'),
                   str(ROOT/'scripts/gamesub/tests')]
    from test_prepare_resources import PrepareResourcesTests
    testcase = PrepareResourcesTests()
    testcase.setUp()
    profile = OUT/'smoke-profile'
    profile.mkdir()
    env = {**os.environ, 'APPDATA':str(profile), 'LOCALAPPDATA':str(profile), 'QT_QPA_PLATFORM':'offscreen',
           'QT_QUICK_BACKEND':'software', 'QML_DISABLE_DISK_CACHE':'1', 'GAMESUB_OBS_PORT':'0'}
    try:
        shutil.copytree(testcase.small,g,dirs_exist_ok=True)
        run(installed/'Veyra.exe','--data-dir',profile,'--exit-after','2500',
            cwd=installed, env=env, timeout=100)
        assert (g/'prepare-ready.txt').read_bytes()==(g/'prepare-needed.txt').read_bytes()
        for p in testcase.full.rglob('*'):
            if p.is_file():
                assert digest(p)==digest(g/p.relative_to(testcase.full))
    finally:
        testcase.doCleanups()
    write(OUT/'installer-smoke.json',dict(silent_install=True, launch=True,
        compact_resources_byte_exact=True, build_installed=VERSION, hardware_tested=False))


if __name__ == '__main__':
    phases={'build':build,'smoke':smoke}
    phases[sys.argv[1]]()
