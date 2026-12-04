"""Assemble a Windows portable build from the Windows CPython ZIP, target wheels and a local model."""
import argparse
import base64
import json
from pathlib import Path
import shutil
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def build(runtime_zip, libs, model, audio, trace, out):
    out.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(runtime_zip) as z:
        z.extractall(out/'runtime')
    (out/'runtime/python312._pth').write_text('python312.zip\n.\n../libs\n..\nimport site\n', encoding='ascii')
    shutil.copytree(libs, out/'libs', ignore=shutil.ignore_patterns('__pycache__','*.pyc','direct_url.json','uv_cache.json','bin'))
    shutil.copytree(model, out/'models'/model.name)
    shutil.copytree(ROOT/'packaging/police', out, dirs_exist_ok=True)
    (out/'gamesub').mkdir()
    for name in ('__init__.py','police.py','police_live.py','police_overlay.html','web.py'):
        shutil.copy(ROOT/'gamesub'/name, out/'gamesub'/name)
    shutil.copytree(ROOT/'data/police', out/'data/police')
    shutil.copy(ROOT/'requirements-police.txt', out)
    shutil.copy(audio, out/'demo.wav')
    ui = (ROOT/'gamesub/police_overlay.html').read_text()
    ui = ui[:ui.index('async function tick()')] + '</script>'
    events = json.dumps([json.loads(l) for l in trace.read_text().splitlines()], ensure_ascii=False)
    ui += '''<style>body{background:#17272a url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='54' height='54'%3E%3Cpath d='M0 54V0H54' fill='none' stroke='%2324373b'/%3E%3C/svg%3E");color:#edf2ed}footer{position:absolute;left:5%;right:5%;bottom:4%;font-size:.75em;color:#a9c3c1} audio{width:100%;margin-top:.7em;height:40px}</style><footer>警用频道试听　·　合成语音 / 实际识别记录<audio id="player" controls preload="metadata" src="data:audio/wav;base64,''' + base64.b64encode(audio.read_bytes()).decode() + '''"></audio></footer>
<script>const events='''+events+''';function sync(){const t=player.currentTime;const s=events.filter(x=>x.audio_s<=t).at(-1);if(!s){paint({});return}const d=t-s.audio_s;paint({...s,age:(s.age||0)+Math.floor(d),facts:s.facts.map(f=>({...f,age:f.age+Math.floor(d)})),translated_text:d<4.5?s.translated_text:''})}player.addEventListener('timeupdate',sync);player.addEventListener('seeked',sync);sync()</script></html>'''
    (out/'试听预览.html').write_text(ui, encoding='utf-8')
    return out


if __name__ == '__main__':
    p=argparse.ArgumentParser()
    for key in ('runtime_zip','libs','model','audio','trace','out'):
        p.add_argument(key,type=Path)
    print(build(**vars(p.parse_args())))
