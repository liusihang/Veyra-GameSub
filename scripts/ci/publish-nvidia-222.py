"""Attach the 2.2.2 NVIDIA edition without replacing existing AMD/source assets."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

repo = os.environ['GITHUB_REPOSITORY']
tag = 'v2.2.2-RadioSub.3'
out = Path('C:/out')
names = ['Veyra-2.2.2-RadioSub.3-NVIDIA-Windows-x64.zip',
         'Veyra-2.2.2-RadioSub.3-NVIDIA-source.zip', 'SHA256SUMS-NVIDIA.txt']


def release():
    return json.loads(subprocess.check_output(
        ['gh', 'api', f'repos/{repo}/releases/tags/{tag}'], text=True))


original = release()
assert original['target_commitish'] == os.environ['NATIVE_SOURCE_SHA']
before = {a['name']: a['digest'] for a in original['assets'] if a['name'] not in names}
assert 'Veyra-2.2.2-RadioSub.3-AMD-Windows-x64.zip' in before
assert 'Veyra-2.2.2-RadioSub.3-streaming-dependencies-source.zip' in before
subprocess.run(['gh', 'release', 'upload', tag, '--repo', repo,
                *[str(out / n) for n in names], '--clobber'], check=True, timeout=600)
updated = release()
assets = {a['name']: a for a in updated['assets']}
assert all(assets[n]['digest'] == digest for n, digest in before.items())
for name in names:
    with (out / name).open('rb') as f:
        assert assets[name]['digest'] == 'sha256:' + hashlib.file_digest(f, 'sha256').hexdigest(), name

marker = '<!-- radiosub-nvidia-222-3 -->'
notes = updated['body'].split(marker, 1)[0].rstrip() + '\n\n' + marker + '\n\n'
url = f'https://github.com/{repo}/releases/download/{tag}/'
notes += ('### NVIDIA 版本\n\n'
          f'[下载 NVIDIA Windows x64 完整便携包]({url}{names[0]}) · '
          f'[NVIDIA 校验文件]({url}{names[2]})\n\n'
          '保留官方 2.2.2 NVIDIA 的 DLSS / NR、VFG、VFX 超分及 HDR 运行组件和模型，并附 RIFE。'
          'PS5 / PC / Xbox 串流和电台/播客字幕与 AMD 版一致；程序包不含字幕数据库。\n\n'
          '复用同一份经 GitHub 原生编译与测试的跨显卡主程序及着色器，已核对源码、依赖固定版本和 NVIDIA 编译实现，'
          '逐项校验官方 NVIDIA 运行文件，并再次完成成品内的音频到字幕自检。'
          '真实 NVIDIA 显卡效果和主机串流仍需实机验证。\n\n'
          f'[NVIDIA 打包与验证](https://github.com/{repo}/actions/runs/{os.environ["GITHUB_RUN_ID"]})\n')
body = out / 'RELEASE-NVIDIA.md'
body.write_text(notes, encoding='utf-8')
subprocess.run(['gh', 'release', 'edit', tag, '--repo', repo,
                '--title', 'Veyra 2.2.2 RadioSub.3 — NVIDIA / AMD 串流完整版',
                '--notes-file', str(body)], check=True, timeout=60)
print('NVIDIA assets published and verified; all prior assets unchanged.')
