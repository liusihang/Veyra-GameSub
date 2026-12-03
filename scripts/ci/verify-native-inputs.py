"""Allow packaging retries only when all compiled source and pins are unchanged."""
import json
import os
import re
import subprocess


def api(path):
    return json.loads(subprocess.check_output(['gh', 'api', path], text=True))


repo = os.environ['GITHUB_REPOSITORY']
run_id = os.environ['NATIVE_RUN']
assert re.fullmatch(r'[0-9]+', run_id)
run = api(f'repos/{repo}/actions/runs/{run_id}')
sha = run['head_sha']
assert re.fullmatch(r'[0-9a-f]{40}', sha)
assert run['name'] == 'Windows build (reproducible)' and run['status'] == 'completed' and run['conclusion'] == 'success'
subprocess.run(['git', 'merge-base', '--is-ancestor', sha, 'HEAD'], check=True)
subprocess.run(['git', 'diff', '--exit-code', sha, 'HEAD', '--', 'src', 'include', 'apps', 'qml',
                'shaders', 'cmake', 'CMakeLists.txt', 'CMakePresets.json', 'vcpkg.json',
                'scripts/gamesub', 'scripts/remoteplay', 'scripts/moonlight', 'scripts/xbox',
                'scripts/ci/build-streaming.py', 'scripts/ci/fetch-sdks.ps1',
                'scripts/ci/make-ffmpeg-overlay.py', 'scripts/ci/fetch-streaming.py'], check=True)
required = {'Build player, launcher, virtual camera, shaders and native tests',
            'Exercise streaming protocols, local mock hosts and subtitle policies',
            'Exercise offline fingerprint backend',
            'Exercise the packaged player and bundled caption worker',
            'Preserve compiled inputs before packaging'}
jobs = api(f'repos/{repo}/actions/runs/{run_id}/jobs?per_page=100')['jobs']
passed = {step['name'] for job in jobs for step in job['steps'] if step['conclusion'] == 'success'}
assert required <= passed, required - passed
with open(os.environ['GITHUB_ENV'], 'a', encoding='utf-8') as out:
    out.write(f'NATIVE_SOURCE_SHA={sha}\n')
print('Verified native source, dependency pins and passing test steps:', sha)
