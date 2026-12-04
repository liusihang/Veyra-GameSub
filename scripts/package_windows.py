"""Build the offline Windows x64 console bundle from a finished SQLite library."""

import argparse
from array import array
from contextlib import closing
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.request
import wave
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gamesub.config import Config


PYTHON_URL = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip'
PYTHON_SHA256 = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
WHEELS = {
    'cffi': '2.1.1', 'numpy': '2.5.5', 'psutil': '7.2.2', 'pycparser': '3.12',
    'scipy': '1.18.1', 'sounddevice': '0.5.6', 'soundfile': '0.14.0',
    'srt': '3.5.3', 'typing-extensions': '4.16.0', 'webvtt-py': '0.8.0',
    'pyaudiowpatch': '0.2.12.9',
}
MODULES = {
    'cffi', 'numpy', 'numpy.libs', 'psutil', 'pycparser', 'scipy', 'scipy.libs',
    '_sounddevice.py', '_sounddevice_data', 'sounddevice.py', '_soundfile.py',
    '_soundfile_data', 'soundfile.py', 'srt.py', 'srt_tools', 'typing_extensions.py',
    'webvtt', '_cffi_backend.cp312-win_amd64.pyd', 'licensing',
    'pyaudiowpatch', '_portaudiowpatch.cp312-win_amd64.pyd',
}
STEM = 'GameSub-Windows-x64'


def prepare(runtime, libs):
    if not runtime.is_file():
        runtime.parent.mkdir(parents=True, exist_ok=True)
        temporary = runtime.with_suffix('.download')
        urllib.request.urlretrieve(PYTHON_URL, temporary)
        temporary.replace(runtime)
    libs.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        'uv', 'pip', 'install', '--target', str(libs), '--python-version', '3.12',
        '--python-platform', 'x86_64-pc-windows-msvc', '--no-deps',
        *(f'{name}=={version}' for name, version in WHEELS.items()),
    ], check=True)


def copy_runtime(source, dest):
    if hashlib.sha256(source.read_bytes()).hexdigest() != PYTHON_SHA256:
        raise ValueError(f'CPython 3.12.10 x64 嵌入包 SHA256 不匹配：{source}')
    with zipfile.ZipFile(source) as archive:
        archive.extractall(dest)
    (dest / 'python312._pth').write_text('python312.zip\n.\n../libs\n../app\nimport site\n', encoding='ascii')


def copy_libs(source, dest):
    selected = MODULES | {
        f'{name.replace("-", "_")}-{version}.dist-info' for name, version in WHEELS.items()
    }
    required = selected - {'licensing', 'srt_tools'}
    missing = sorted(name for name in required if not (source / name).exists())
    if missing:
        raise ValueError(f'缺少 Windows 库：{", ".join(missing)}。先用 --prepare 安装。')
    dest.mkdir()
    for name in sorted(selected):
        path = source / name
        if path.is_dir():
            shutil.copytree(path, dest / name,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.github', 'tests'))
        elif path.is_file():
            shutil.copy2(path, dest / name)
    binaries = dest / '_sounddevice_data' / 'portaudio-binaries'
    for path in binaries.iterdir():
        if path.suffix in {'.dll', '.dylib'} and path.name not in {'libportaudio64bit.dll', 'libportaudio64bit-asio.dll'}:
            path.unlink()


def snapshot_library(source, dest, cfg):
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro', uri=True)) as src, closing(sqlite3.connect(dest)) as out:
        row = src.execute("SELECT value FROM meta WHERE key='fingerprint'").fetchone()
        if row != (cfg.signature(),):
            raise ValueError('字幕库和 engine.json 的指纹参数不一致')
        src.backup(out)
        out.execute('PRAGMA journal_mode=DELETE')
        return out.execute('SELECT count(*) FROM tracks').fetchone()[0], out.execute('SELECT count(*) FROM cue').fetchone()[0]


def write_wav(path, samples, rate):
    if sys.byteorder != 'little':
        samples = samples[:]
        samples.byteswap()
    with wave.open(str(path), 'wb') as file:
        file.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        file.writeframes(samples.tobytes())


def make_demo(dest, cfg):
    from gamesub.fingerprint import Library
    from gamesub.subtitles import install

    dest.mkdir()
    # Each burst has five randomly spaced partials and a short envelope. The fixed
    # seed makes distinct landmark sequences without copying a recorded signal.
    rnd = random.Random(12402)
    rate = cfg.rate
    samples = [0.0] * (rate * 14)
    for j in range(100):
        start = round(rate * (.15 + j * .126))
        length = round(rate * rnd.uniform(.14, .26))
        harmonics = [2 * math.pi * rnd.uniform(130, 3950) / rate for _ in range(5)]
        for i in range(length):
            envelope = .055 * math.sin(math.pi * i / length) ** 2
            samples[start+i] += envelope * sum(math.sin(i * harmonic) for harmonic in harmonics)
    reference = array('h', (round(y * 30000) for y in samples))
    # Replay a middle excerpt, preceded and followed by silence, with additive noise.
    replay = array('h', [0]) * rate
    replay.extend(round(.67*y + rnd.uniform(-160, 160)) for y in reference[rate:11*rate])
    replay.extend(array('h', [0]) * (3*rate))
    write_wav(dest / 'reference.wav', reference, rate)
    write_wav(dest / 'replay.wav', replay, rate)
    cues = [
        {'start_time': start, 'end_time': end, 'source_text': text, 'translated_text': ''}
        for start, end, text in [
            (2.0, 5.0, 'GameSub recognized the demo signal.'),
            (5.0, 8.0, 'This caption follows the reference timeline.'),
            (8.0, 12.0, 'The caption will clear when the signal ends.'),
        ]
    ]
    (dest / 'captions.json').write_text(json.dumps(cues, indent=2)+'\n', encoding='utf-8')
    lib = Library(dest / 'demo.sqlite', cfg)
    try:
        lib.add(dest / 'reference.wav', 'gamesub-demo', 'Synthetic demo signal')
        install(lib, 'gamesub-demo', dest / 'captions.json')
    finally:
        lib.db.close()


def package(args):
    cfg = Config.load(ROOT / 'engine.json')
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='gamesub-win-', dir=output.parent) as scratch:
        working = Path(scratch)
        stage = working / STEM
        stage.mkdir()
        copy_runtime(args.runtime, stage / 'runtime')
        copy_libs(args.libs, stage / 'libs')
        shutil.copytree(ROOT / 'gamesub', stage / 'app' / 'gamesub',
                        ignore=shutil.ignore_patterns('gui.py', '__pycache__', '*.pyc'))
        shutil.copy2(ROOT / 'engine.json', stage)
        subprocess.run([sys.executable, str(ROOT / 'integrations/Veyra-GameSub/scripts/gamesub/package_hud.py'),
                        '--stage', str(stage / 'ui')], check=True)
        shutil.copytree(ROOT / 'third_party', stage / 'licenses')
        for file in (ROOT / 'packaging' / 'windows').iterdir():
            if file.suffix.lower() == '.cmd':
                (stage / file.name).write_text(file.read_text(encoding='ascii'), encoding='ascii', newline='\r\n')
            elif file.name == 'README-zh.txt':
                (stage / file.name).write_text(file.read_text(encoding='utf-8'), encoding='utf-8-sig', newline='\r\n')
        tracks, cues = snapshot_library(args.db.resolve(), stage / 'library.sqlite', cfg)
        make_demo(stage / 'demo', cfg)
        zip_path = working / output.name
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            for file in sorted(stage.rglob('*')):
                if file.is_file():
                    archive.write(file, file.relative_to(working).as_posix())
        zip_path.replace(output)
    print(f'{output}\n{tracks} 条参考音频 · {cues} 条字幕 · {output.stat().st_size:,} 字节')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db', type=Path, required=True)
    p.add_argument('--output', type=Path, default=ROOT / 'dist' / f'{STEM}.zip')
    p.add_argument('--runtime', type=Path, default=ROOT / 'local' / 'winrt' / 'python.zip')
    p.add_argument('--libs', type=Path, default=ROOT / 'local' / 'winlibs')
    p.add_argument('--prepare', action='store_true', help='下载 Windows 运行时并用 uv 安装固定依赖')
    args = p.parse_args()
    if not args.db.is_file():
        p.error(f'找不到数据库：{args.db}')
    if not all(importlib.util.find_spec(name) for name in ('numpy', 'scipy', 'soundfile', 'srt', 'webvtt')):
        host_python = ROOT / '.venv' / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
        if host_python.is_file() and Path(sys.prefix).resolve() != host_python.parent.parent.resolve():
            return subprocess.call([str(host_python), __file__, *sys.argv[1:]])
        p.error('请用装有 requirements.txt 中依赖的 Python 打包。')
    if args.prepare:
        prepare(args.runtime, args.libs)
    package(args)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
