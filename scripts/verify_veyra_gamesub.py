"""Run the actual Veyra PE with disposable settings and preserve its verdicts."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time


EDITION = 'Veyra GameSub Edition'


def run(command, *, env, cwd, out, seconds):
    out.mkdir()
    began = time.monotonic()
    result = {'timeout': False, 'exit': None}
    with (out / 'stdout.log').open('wb') as stdout, (out / 'stderr.log').open('wb') as stderr:
        try:
            proc = subprocess.Popen(command, cwd=cwd, env=env, stdout=stdout, stderr=stderr,
                                    stdin=subprocess.DEVNULL, start_new_session=os.name != 'nt')
        except OSError as exc:
            result['error'] = str(exc)
        else:
            try:
                result['exit'] = proc.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                result['timeout'] = True
                # The group is created above solely for this test; never stop wineserver.
                if os.name == 'nt':
                    proc.kill()
                else:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                result['exit'] = proc.wait(timeout=5)
    result['elapsed_ms'] = round((time.monotonic() - began) * 1000)
    return result


def read_log(path):
    return path.read_text(encoding='utf-8', errors='replace') if path.is_file() else ''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exe', required=True, type=Path, help='Actual veyra_qml_ui.exe from the bundle')
    p.add_argument('--out', required=True, type=Path, help='New, private directory for logs and settings')
    p.add_argument('--mode', choices=('both', 'startup', 'self-test', 'donor'), default='both')
    p.add_argument('--version', default='2.2.2-GameSub.1')
    p.add_argument('--catalog-sha256', help='Expected edition catalog identity from the build')
    p.add_argument('--wav', type=Path, help='Known 48 kHz stereo PCM16, maximum 20 seconds')
    p.add_argument('--expected-id', help='Expected audio_id for the fixture')
    p.add_argument('--require-translation', action='store_true')
    p.add_argument('--wine', type=Path)
    p.add_argument('--wine-prefix', type=Path, help='Dedicated Wine prefix with normal Z: root mapping')
    a = p.parse_args()
    want_pcm = a.mode in ('both', 'self-test')
    exe, out = a.exe.resolve(), a.out.resolve()
    if not exe.is_file() or exe.name.lower() != 'veyra_qml_ui.exe':
        p.error('--exe must be an existing veyra_qml_ui.exe')
    if want_pcm and (not a.wav or not a.wav.is_file()):
        p.error('self-test requires an existing --wav')
    if a.wine:
        if not a.wine.is_file() or not a.wine_prefix or (a.wine_prefix / 'dosdevices/z:').resolve() != Path('/'):
            p.error('Wine requires an executable and a dedicated --wine-prefix using Z: for the host root')
    elif os.name != 'nt':
        p.error('Use --wine and --wine-prefix on this host')
    out.mkdir(parents=True, exist_ok=False)
    prefix = [str(a.wine.resolve())] if a.wine else []
    command = prefix + [str(exe)]

    def win(path):
        path = str(path.resolve())
        return 'Z:' + path.replace('/', '\\') if a.wine else path

    env = dict(os.environ)
    if a.wine:
        env.update(WINEPREFIX=str(a.wine_prefix.resolve()), WINEDEBUG='-all', WINEDLLOVERRIDES='mscoree,mshtml=')
    for name in ('profile', 'cache', 'tmp'):
        (out / name).mkdir()
    env.update(TEMP=win(out / 'tmp'), TMP=win(out / 'tmp'),
               VEYRA_LOG_FILE=win(out / 'engine.log'), VEYRA_TEST_QML_CACHE_ROOT=win(out / 'cache'))
    with exe.open('rb') as f:
        receipt = {'executable': str(exe), 'exe_sha256': hashlib.file_digest(f, 'sha256').hexdigest(),
                   'mode': a.mode, 'expected_version': a.version}
    if a.mode in ('both', 'startup', 'donor'):
        result = run(command + ['--portable-update-probe', a.version.split('-', 1)[0],
                                '--data-dir', win(out / 'profile'), '--exit-after', '1000'],
                     env=env, cwd=exe.parent, out=out / 'startup', seconds=35)
        log = read_log(out / 'engine.log')
        marker = re.search(r'GameSub Edition i18n sha256=([0-9a-f]{64})', log)
        result['qml_ready'] = 'stage=qml-window-ready' in log
        result['startup_completed'] = 'QML startup completed' in log
        result['edition_catalog_sha256'] = marker.group(1) if marker else None
        edition_ok = (not marker) if a.mode == 'donor' else (
            bool(marker) and (not a.catalog_sha256 or marker.group(1) == a.catalog_sha256))
        result['pass'] = result['exit'] == 0 and not result['timeout'] and result['qml_ready'] and result['startup_completed'] and edition_ok
        result['engine_tail'] = log.splitlines()[-10:]
        receipt['startup'] = result
    if want_pcm:
        self_report = out / 'host-self-test.json'
        result = run(command + ['--gamesub-self-test', win(a.wav), win(self_report)],
                     env=env, cwd=exe.parent, out=out / 'self-test', seconds=95)
        try:
            report = json.loads(self_report.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            report = {}
        result['wav'] = str(a.wav.resolve())
        result['host_report'] = report
        result['pass'] = (result['exit'] == 0 and not result['timeout'] and report.get('pass') is True
                          and report.get('edition') == EDITION and report.get('version') == a.version
                          and report.get('tap_started') is True and report.get('pause_clears_and_detaches') is True
                          and report.get('worker_ready_ms', -1) >= 0 and report.get('pcm_before_caption_ms', 0) > 0
                          and report.get('original_chars', 0) > 0
                          and (not a.expected_id or report.get('audio_id') == a.expected_id)
                          and (not a.require_translation or report.get('translation_chars', 0) > 0))
        receipt['self_test'] = result
    receipt['pass'] = all(r['pass'] for name, r in receipt.items() if name in ('startup', 'self_test'))
    (out / 'receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f"{'PASS' if receipt['pass'] else 'FAIL'} {out / 'receipt.json'}")
    return 0 if receipt['pass'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
