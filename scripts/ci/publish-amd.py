"""Attach the AMD edition without replacing existing NVIDIA/source assets."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

repo = os.environ['GITHUB_REPOSITORY']
tag = 'v2.2.3-RadioSub.2'
out = Path('C:/out')
names = ['Veyra-2.2.3-RadioSub.2-AMD-Windows-x64.zip',
         'Veyra-2.2.3-RadioSub.2-AMD-source.zip', 'SHA256SUMS-AMD.txt']
release = json.loads(subprocess.check_output(['gh', 'api', f'repos/{repo}/releases/tags/{tag}'], text=True))
before = {a['name']: a['digest'] for a in release['assets'] if a['name'] not in names}
subprocess.run(['gh', 'release', 'upload', tag, '--repo', repo,
                *[str(out / n) for n in names], '--clobber'], check=True, timeout=600)
after = json.loads(subprocess.check_output(['gh', 'api', f'repos/{repo}/releases/tags/{tag}'], text=True))
assets = {a['name']: a for a in after['assets']}
assert all(assets[n]['digest'] == digest for n, digest in before.items())
for name in names:
    with (out / name).open('rb') as f:
        assert assets[name]['digest'] == 'sha256:' + hashlib.file_digest(f, 'sha256').hexdigest(), name
marker = '<!-- radiosub-amd-2 -->'
notes = after['body'].split(marker, 1)[0].rstrip() + '\n\n' + marker + '\n\n'
url = f'https://github.com/{repo}/releases/download/{tag}/'
notes += ('### AMD 版本\n\n'
          f'[下载 AMD Windows x64 完整便携包]({url}{names[0]}) · '
          f'[AMD 校验文件]({url}{names[2]})\n\n'
          '保留官方 2.2.3 AMD NR、FSR、XeSS、AMD VFG DirectML 运行组件及模型，并附 RIFE。'
          'PS5 / PC / Xbox 串流和电台/播客字幕与 NVIDIA 版一致；程序包不含字幕数据库。\n\n'
          '使用同一份经 GitHub 原生编译与测试的跨显卡主程序，已核对源码一致性、AMD VFG 编译实现、'
          '官方 AMD 运行文件和五个着色器，并通过 AMD 成品内的音频到字幕自检。'
          '真实 AMD 显卡效果和主机串流仍需实机验证。\n\n'
          f'[AMD 打包与验证](https://github.com/{repo}/actions/runs/{os.environ["GITHUB_RUN_ID"]})\n')
(out / 'RELEASE-AMD.md').write_text(notes, encoding='utf-8')
subprocess.run(['gh', 'release', 'edit', tag, '--repo', repo, '--notes-file', str(out / 'RELEASE-AMD.md')],
               check=True, timeout=60)
print('AMD assets published and verified; all prior assets unchanged.')
