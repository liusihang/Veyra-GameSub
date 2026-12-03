"""Bundle the published CHS/CHT data with the tested 2.2.2 portable players."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import zipfile

VERSION = '2.2.2-RadioSub.3'
TAG = 'v' + VERSION
EDITION = '2026-12-03-r3'
REPO = os.environ['GITHUB_REPOSITORY']
WORK = Path('C:/subtitle-bundle')
OUT = Path('C:/out')
PLAYERS = {
    'AMD': '56a9f535725b2886f21cceb9ff3d254f9b069527a97cbab0f483cd5731af7c5e',
    'NVIDIA': 'd87bd35d5b5e1a9f071b7981540788164270b2fa42a90bbc9a255e9f90b78b82',
}
LIBRARIES = {
    'CHS': ('9c6ea4fea8fc10370198754bbae51ec077f444fff3063096e4ddf8ffbcb599c0',
            '05650d33ff8d13cd27b2c7b61df4d596cd90ce9e5a8878d086670e6fb67a070b'),
    'CHT': ('7cf9a827e6393bb2e246a73b1b1592b8e3a6b962ffdaa92d939dab4ef023145d',
            '5d99d092e88101c316abd87f0f63325f5ca544bf249aa0c5c73cab408948fec6'),
}


def digest(stream):
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def sha(path):
    with path.open('rb') as f:
        return digest(f)


def player_name(gpu):
    return f'Veyra-{VERSION}-{gpu}-Windows-x64'


def release():
    return json.loads(subprocess.check_output(
        ['gh', 'api', f'repos/{REPO}/releases/tags/{TAG}'], text=True))


def fetch():
    WORK.mkdir(parents=True)
    OUT.mkdir(parents=True)
    (WORK / 'release-before.json').write_text(json.dumps(release()))
    inputs = [(REPO, TAG, player_name(gpu) + '.zip', expected)
              for gpu, expected in PLAYERS.items()]
    inputs += [('liusihang/GTAVI-Radio-ZH', EDITION, f'Radio_library_{code}.zip', hashes[0])
               for code, hashes in LIBRARIES.items()]
    for repo, tag, name, expected in inputs:
        subprocess.run(['gh', 'release', 'download', tag, '-R', repo, '-p', name, '-D', str(WORK)],
                       check=True, timeout=600)
        assert sha(WORK / name) == expected, name
        print('Verified input:', name, flush=True)


CHECK_LIBRARY = r'''
import hashlib,json,sys
from pathlib import Path
root=Path(sys.argv[1])
sys.path[:0]=[str(root/'GameSub/app'),str(root/'GameSub/libs')]
from gamesub.config import Config
from gamesub.fingerprint import Library
result={}
for code in ('CHS','CHT'):
    path=root/f'GameSub/Radio_library_{code}.sqlite'
    lib=Library(path,Config.load(root/'GameSub/engine.json'),readonly=True)
    db=lib.db
    assert db.execute('pragma integrity_check').fetchall()==[('ok',)]
    assert len(lib.tracks)==5056
    assert db.execute('select count(*) from cue').fetchone()[0]==33397
    assert db.execute('select count(distinct n) from cue').fetchone()[0]==5056
    assert db.execute("select count(*) from cue where zh is null or trim(zh)='' or b<=a or a<0").fetchone()[0]==0
    assert db.execute("select value from meta where key='subtitle_edition'").fetchone()[0]=='2026-12-03-r3'
    assert db.execute('select 1 from fp limit 1').fetchone()==(1,)
    alignment=hashlib.sha256()
    for row in db.execute('select n,a,b,src,speaker from cue order by n,a,b,src'):
        alignment.update(json.dumps(row,ensure_ascii=False).encode('utf-8'))
    result[code]={'tracks':len(lib.tracks),'cues':33397,'integrity':'ok','fingerprint_signature':lib.cfg.signature(),'cue_alignment_sha256':alignment.hexdigest()}
    db.close()
assert result['CHS']['cue_alignment_sha256']==result['CHT']['cue_alignment_sha256']
print(json.dumps(result))
'''


def package():
    results = {}
    for gpu, expected in PLAYERS.items():
        base_name = player_name(gpu)
        name = base_name + '-WithSubtitles'
        stage = WORK / name
        stage.mkdir()
        original_files = {}
        with zipfile.ZipFile(WORK / (base_name + '.zip')) as z:
            for member in z.infolist():
                if member.is_dir():
                    continue
                assert member.filename.startswith(base_name + '/')
                rel = member.filename[len(base_name) + 1:]
                parts = PurePosixPath(rel).parts
                assert parts and all(p not in ('.', '..') and ':' not in p and '\\' not in p for p in parts)
                target = stage.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(member) as src, target.open('wb') as dst:
                    shutil.copyfileobj(src, dst)
                original_files[rel] = sha(target)
        for code, hashes in LIBRARIES.items():
            rel = f'GameSub/Radio_library_{code}.sqlite'
            with zipfile.ZipFile(WORK / f'Radio_library_{code}.zip') as z:
                (stage / rel).write_bytes(z.read(rel))
            assert sha(stage / rel) == hashes[1]
        verification = json.loads(subprocess.check_output(
            [str(stage / 'GameSub/runtime/python.exe'), '-I', '-c', CHECK_LIBRARY, str(stage)],
            text=True, encoding='utf-8', timeout=300))
        for code, hashes in LIBRARIES.items():
            assert sha(stage / f'GameSub/Radio_library_{code}.sqlite') == hashes[1]
            verification[code]['database_sha256'] = hashes[1]
        info_path = stage / 'BUILD-INFO.json'
        info = json.loads(info_path.read_text(encoding='utf-8'))
        assert info['version'] == VERSION and info['gpu_package'] == gpu
        assert info['application_sha256'] == sha(stage / 'versions/2.2.2/veyra_qml_ui.exe')
        info.update(subtitle_database_bundled=True, subtitle_edition=EDITION,
                    subtitle_libraries=verification, base_portable_sha256=expected,
                    subtitle_packaging_commit=os.environ['GITHUB_SHA'],
                    subtitle_packaging_ci_run=os.environ['GITHUB_RUN_ID'])
        info_path.write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
        (stage / 'START-HERE.txt').write_text(
            f'Veyra {VERSION} | {gpu} | Windows x64 | 含字幕库版\n\n'
            '完整解压后运行根目录 Veyra.exe。Shift+F7 开关电台/播客字幕。\n'
            f'已内置 {EDITION} 简体及繁体字幕库，各含 5,056 条识别音轨、33,397 条字幕。\n'
            '简体界面选择 GameSub/Radio_library_CHS.sqlite；繁体界面选择 GameSub/Radio_library_CHT.sqlite。\n'
            '数据库仍独立于程序；完全退出 Veyra 后可单独替换对应文件更新字幕。\n'
            '字幕库发布：https://github.com/liusihang/GTAVI-Radio-ZH\n'
            'PS5 Remote Play、Moonlight / Sunshine、Xbox 串流与原完整组件版一致。\n'
            '本次只加入字幕数据库及说明，原播放器、模型、运行库和着色器保持不变。\n', encoding='utf-8-sig')
        archive = OUT / (name + '.zip')
        with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED, compresslevel=2) as z:
            for path in sorted(stage.rglob('*')):
                if path.is_file():
                    z.write(path, name + '/' + path.relative_to(stage).as_posix())
        unchanged = 0
        with zipfile.ZipFile(archive) as z:
            for member in z.infolist():
                rel = member.filename[len(name) + 1:]
                with z.open(member) as f:
                    actual = digest(f)
                if rel in original_files and rel not in ('BUILD-INFO.json', 'START-HERE.txt'):
                    assert actual == original_files[rel], rel
                    unchanged += 1
                if rel.endswith('.sqlite'):
                    code = 'CHS' if 'CHS' in rel else 'CHT'
                    assert rel == f'GameSub/Radio_library_{code}.sqlite'
                    assert actual == LIBRARIES[code][1]
        results[gpu] = {'base_sha256': expected, 'archive': archive.name,
                        'archive_sha256': sha(archive), 'archive_bytes': archive.stat().st_size,
                        'unchanged_original_files': unchanged, 'libraries': verification}
        print(json.dumps({gpu: results[gpu]}), flush=True)
        shutil.rmtree(stage)
    source = OUT / f'Veyra-{VERSION}-WithSubtitles-source.zip'
    subprocess.run(['git', 'archive', '--format=zip', '--prefix=Veyra-RadioSub-source/',
                    '-o', str(source), 'HEAD'], check=True)
    (OUT / 'SHA256SUMS-WithSubtitles.txt').write_text(
        ''.join(sha(p) + '  ' + p.name + '\n' for p in sorted(OUT.glob('*.zip'))), encoding='ascii')
    (OUT / 'subtitle-bundle-validation.json').write_text(json.dumps(results, indent=2) + '\n')


def publish():
    results = json.loads((OUT / 'subtitle-bundle-validation.json').read_text())
    names = [results[gpu]['archive'] for gpu in PLAYERS]
    names += [f'Veyra-{VERSION}-WithSubtitles-source.zip', 'SHA256SUMS-WithSubtitles.txt']
    original = json.loads((WORK / 'release-before.json').read_text())
    preserved = {a['name']: a['digest'] for a in original['assets'] if a['name'] not in names}
    assert all(preserved[player_name(gpu) + '.zip'] == 'sha256:' + expected for gpu, expected in PLAYERS.items())
    subprocess.run(['gh', 'release', 'upload', TAG, '-R', REPO,
                    *[str(OUT / n) for n in names], '--clobber'], check=True, timeout=600)
    updated = release()
    assets = {a['name']: a for a in updated['assets']}
    assert all(assets[n]['digest'] == expected for n, expected in preserved.items())
    assert all(assets[n]['digest'] == 'sha256:' + sha(OUT / n) for n in names)
    marker = '<!-- radiosub-subtitle-bundle-222 -->'
    old_body = updated['body'].split(marker, 2)[-1].lstrip()
    url = f'https://github.com/{REPO}/releases/download/{TAG}/'
    body = marker + '\n### 含简体及繁体字幕库的完整包\n\n'
    for gpu in PLAYERS:
        body += f'[{gpu} 完整包（含字幕库）]({url}{results[gpu]["archive"]})\n\n'
    body += (f'两个包均内置 {EDITION} 简体及繁体数据库，各含 5,056 条识别音轨、33,397 条字幕。'
             '完整解压后运行 Veyra.exe，无需另行安装字幕库。数据库放在 GameSub 目录，仍可单独替换更新。'
             '程序、GPU 运行组件、模型和着色器与下方原始完整包逐文件保持一致。\n\n'
             f'[校验文件]({url}SHA256SUMS-WithSubtitles.txt) · '
             f'[打包与验证](https://github.com/{REPO}/actions/runs/{os.environ["GITHUB_RUN_ID"]})\n\n')
    body += marker + '\n\n' + old_body
    notes = OUT / 'RELEASE-WithSubtitles.md'
    notes.write_text(body, encoding='utf-8')
    subprocess.run(['gh', 'release', 'edit', TAG, '-R', REPO, '--notes-file', str(notes)],
                   check=True, timeout=60)
    print('Both subtitle bundles published; all original release assets preserved.')


if __name__ == '__main__':
    {'fetch': fetch, 'package': package, 'publish': publish}[sys.argv[1]]()
