import json
from pathlib import Path
import os
import queue
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

from gamesub.config import Config
from gamesub.fingerprint import Match, mono
from gamesub.tracker import Timeline
from gamesub import veyra_worker as worker

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT/'outputs'/'GameSub-library.sqlite'
WAV = ROOT/'local'/'windows-real-check.wav'
EXPECTED_ID = 'audio_1d154d000_00000000_18c39e4a'
# Written independently of the worker's parser using Veyra's C++ wire layout.
HEADER = struct.Struct('<4sIQqII')
CONFIG, RESET, AUDIO, QUIT, GAP = 1, 2, 3, 4, 5
INPUT_RATE = 16000


def frame(kind, epoch=0, playout_us=0, pcm=b''):
    return HEADER.pack(b'VASR', kind, epoch, playout_us, len(pcm), 0)+pcm


def clock_us():
    if sys.platform != 'win32':
        return time.monotonic_ns()//1000
    import ctypes
    qpc, frequency = ctypes.c_longlong(), ctypes.c_longlong()
    ctypes.windll.kernel32.QueryPerformanceCounter(ctypes.byref(qpc))
    ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(frequency))
    return qpc.value*1_000_000//frequency.value


class WorkerProtocolTest(unittest.TestCase):
    def test_independent_backend_versions_and_legacy_config(self):
        stream = worker._Stream(Config())
        for settings in ({'offset_ms': 50}, {'protocol': 1, 'offset_ms': 70, 'future_optional_field': True}):
            stream._accept(worker.FrameType.CONFIG, 0, 0, json.dumps(settings).encode())
            self.assertEqual(stream.offset_ms, settings['offset_ms'])
        for incompatible in (0, 2, None, True, '1', 1.5):
            with self.subTest(version=incompatible), self.assertRaises(worker.ProtocolError):
                stream._accept(worker.FrameType.CONFIG, 0, 0,
                               json.dumps({'protocol': incompatible, 'offset_ms': 99}).encode())
            self.assertEqual(stream.offset_ms, 70)

    def test_reset_invalidates_match_in_flight_but_input_keeps_its_credit(self):
        entered = threading.Event()
        release = threading.Event()
        events = queue.Queue()

        class Engine:
            def __init__(self, lib, display):
                self.display = display

            def reset(self):
                self.display.line = Timeline()

            def step(self, pcm, end):
                entered.set()
                if not release.wait(5):
                    raise AssertionError('test did not release a blocked match')
                d = self.display
                d.duration = 600
                d.cues = [(0, 600, 'stale source', '失效译文', None)]
                d.line = Timeline('LOCKED', 'old', 10, end, end+10,
                                  Match('old', 10, end, .9, 24, 0, 0))

        def record(event, **fields):
            events.put(dict(event=event, **fields))

        # A fixed clock lets the test fill a match window in one write without
        # sleeping. The child-side reader and recognition still run separately.
        from types import SimpleNamespace
        fake = SimpleNamespace(cfg=Config(interval=.04, warmup=.05, window=.1, fresh=.08))
        start_us = 1_000_000
        fd_read, fd_write = os.pipe()
        try:
            with (patch.object(worker, 'Engine', Engine), patch.object(worker, '_write', record),
                  patch.object(worker, '_clock_us', return_value=start_us+410_000)):
                failure = queue.Queue()

                def serve():
                    try:
                        worker._serve(fake, fd_read)
                    except Exception as exc:
                        failure.put(exc)

                thread = threading.Thread(target=serve, daemon=True)
                thread.start()
                self.assertEqual(events.get(timeout=4)['event'], 'ready')
                pcm = np.ones(1600, dtype='<f4').tobytes()
                os.write(fd_write, frame(RESET, 7))
                self.assertEqual(events.get(timeout=4)['reason'], 'reset')
                os.write(fd_write, frame(AUDIO, 7, start_us+100_000, pcm))
                self.assertEqual(events.get(timeout=4), {'event':'credit','bytes':len(pcm)})
                self.assertTrue(entered.wait(3))
                os.write(fd_write, frame(RESET, 8))
                clear = events.get(timeout=4)
                self.assertEqual((clear['event'], clear['epoch'], clear['source'], clear['translation']),
                                 ('caption', 8, '', ''))
                # An older-epoch block that completes after reset is refunded,
                # while its content must not feed the new timeline.
                os.write(fd_write, frame(AUDIO, 7, start_us+200_000, pcm))
                self.assertEqual(events.get(timeout=4), {'event':'credit','bytes':len(pcm)})
                release.set()
                os.write(fd_write, frame(QUIT, 8))
                clear = events.get(timeout=4)
                self.assertEqual((clear['reason'], clear['source']), ('quit', ''))
                thread.join(4)
                self.assertFalse(thread.is_alive())
                self.assertTrue(failure.empty())
                self.assertTrue(events.empty())
        finally:
            release.set()
            os.close(fd_write)
            os.close(fd_read)

    def test_bad_frame_reports_protocol_error_after_ready(self):
        # Empty headers with an invalid magic should fail before consuming payload.
        import tempfile
        from gamesub.fingerprint import Library
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'input.sqlite'
            lib = Library(db, Config())
            with lib.db:
                lib.db.execute("insert into tracks(id,title,duration,info) values ('x','x',1,'{}')")
            lib.db.close()
            args = [sys.executable, '-m', 'gamesub', '--db', str(db), 'veyra-worker']
            p = subprocess.run(args, input=b'x'*HEADER.size, capture_output=True, cwd=ROOT, timeout=12)
        self.assertEqual(p.returncode, 2, p.stderr)
        events = [json.loads(line) for line in p.stdout.splitlines()]
        self.assertEqual(events[0], {'event':'ready', 'protocol':1, 'audio_protocols':[1,2]})
        self.assertEqual((events[-1]['event'], events[-1]['message']), ('error', 'invalid VASR header'))

    def test_subtitle_and_translation_use_same_playout_deadline(self):
        stream = worker._Stream(Config())
        stream.epoch = 3
        display = worker.Display()
        display.duration = 120
        display.cues = [(10, 10.2, 'Hello.', '你好。', 'Announcer')]
        display.line = Timeline('LOCKED', 'radio', 10, 17, 17.5, Match('radio', 10, 17, .9, 24, 0, 0))
        with patch.object(worker, '_write') as emit:
            stream.publish(display, 17_100_000)
        self.assertEqual(emit.call_args.args, ('caption',))
        fields = emit.call_args.kwargs
        self.assertEqual((fields['source'], fields['translation'], fields['speaker']),
                         ('Hello.', '你好。', 'Announcer'))
        self.assertEqual(fields['offset_ms'], 0)
        self.assertEqual((fields['playout_us'], fields['valid_until_us']), (17_000_000, 17_200_000))

    def test_config_changes_cue_and_expiry_without_changing_playout_clock(self):
        stream = worker._Stream(Config())
        display = worker.Display()
        display.duration = 120
        display.cues = [(9.75, 10.0, 'Previous', '', None),
                        (10.0, 10.2, 'Current', '', None),
                        (10.3, 10.6, 'Next', '', None)]
        display.line = Timeline('LOCKED', 'radio', 10, 17, 17.5, Match('radio', 10, 17, .9, 24, 0, 0))
        with patch.object(worker, '_write') as emit:
            for offset, source, expires in [(0, 'Current', 17_200_000),
                                             (250, 'Next', 17_350_000),
                                             (-250, 'Previous', 17_250_000)]:
                stream._accept(worker.FrameType.CONFIG, 3, 0, json.dumps({'offset_ms': offset}).encode())
                stream.publish(display, 17_100_000)
                fields = emit.call_args.kwargs
                self.assertEqual((fields['offset_ms'], fields['source'], fields['valid_until_us']),
                                 (offset, source, expires))
                self.assertEqual((fields['epoch'], fields['offset_seconds'], fields['playout_us']),
                                 (3, 10.1, 17_000_000))
            stream._accept(worker.FrameType.RESET, 4, 0, b'')
            fields = emit.call_args.kwargs
            self.assertEqual((fields['epoch'], fields['offset_ms'], fields['source'], fields['valid_until_us']),
                             (4, -250, '', None))
            stream._accept(worker.FrameType.CONFIG, 3, 0, b'{"offset_ms":5000}')
            stream._accept(worker.FrameType.CONFIG, 4, 0, b'{}')
            self.assertEqual(stream.offset_ms, -250)

    def test_config_offset_change_is_reported_even_if_cue_expiry_is_unchanged(self):
        stream = worker._Stream(Config())
        display = worker.Display()
        display.duration = 120
        display.cues = [(5, 20, 'Same cue', '', None)]
        display.line = Timeline('LOCKED', 'radio', 10, 17, 17.5, Match('radio', 10, 17, .9, 24, 0, 0))
        with patch.object(worker, '_write') as emit:
            for offset in (0, -5000, 5000):
                stream._accept(worker.FrameType.CONFIG, 3, 0, json.dumps({'offset_ms': offset}).encode())
                stream.publish(display, 17_100_000)
            self.assertEqual([event.kwargs['offset_ms'] for event in emit.call_args_list], [0, -5000, 5000])
            self.assertTrue(all(event.kwargs['valid_until_us'] == 17_500_000 for event in emit.call_args_list))
            stream.publish(display, 17_150_000)
            self.assertEqual(emit.call_count, 3)

    def test_config_rejects_out_of_range_or_noninteger_offsets(self):
        stream = worker._Stream(Config())
        for invalid in (-5001, 5001, False, "250", 250.5, None):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(worker.ProtocolError, 'offset_ms'):
                stream._accept(worker.FrameType.CONFIG, 3, 0, json.dumps({'offset_ms': invalid}).encode())
        self.assertIsNone(stream.epoch)
        self.assertEqual(stream.offset_ms, 0)


@unittest.skipUnless(DB.is_file() and WAV.is_file(), 'requires the delivered reference WAV and full caption DB')
class RealPcmPipeTest(unittest.TestCase):
    def test_real_program_timing_bilingual_contract_and_gap(self):
        data, rate = sf.read(WAV, dtype='float32', always_2d=True)
        pcm = mono(data, rate, INPUT_RATE).astype('<f4')
        # The child must not load PortAudio or libsndfile for PCM input. A
        # sounddevice import alone initializes PortAudio.
        guard = '''
import builtins, os, runpy, sys
original_import = builtins.__import__
def pcm_only_import(name, *args, **kwargs):
    if name.partition('.')[0] in ('sounddevice', 'soundfile'):
        raise RuntimeError('PCM worker unexpectedly imported '+name)
    return original_import(name, *args, **kwargs)
builtins.__import__ = pcm_only_import
sys.path.insert(0, os.getcwd())
sys.argv = ['gamesub', *sys.argv[1:]]
runpy.run_module('gamesub', run_name='__main__')
'''
        cmd = [sys.executable, '-X', 'utf8', '-u', '-c', guard, '--db', str(DB),
               '--config', str(ROOT/'engine.json'), 'veyra-worker']
        with subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            seen = []
            events = queue.Queue()

            def output():
                for line in process.stdout:
                    events.put((clock_us(), json.loads(line)))

            thread = threading.Thread(target=output, daemon=True)
            thread.start()

            def wait(predicate, timeout=5):
                deadline = time.monotonic()+timeout
                while time.monotonic() < deadline:
                    try:
                        entry = events.get(timeout=max(0, deadline-time.monotonic()))
                    except queue.Empty:
                        break
                    seen.append(entry)
                    if entry[1]['event'] == 'error':
                        self.fail(entry[1])
                    if predicate(entry[1]):
                        return entry
                self.fail(f'worker event not observed; last events: {seen[-8:]}')

            def send(packet, *, partial=False):
                if partial:
                    process.stdin.write(packet[:11])
                    process.stdin.flush()
                    packet = packet[11:]
                process.stdin.write(packet)
                process.stdin.flush()

            def inject(epoch, clip):
                lead_us = 170_000
                anchor = clock_us()+lead_us
                sent = 0
                sizes = (320, 640, 544, 1024)
                part = 0
                while sent < len(clip):
                    samples = clip[sent:sent+sizes[part % len(sizes)]]
                    pts = anchor+sent*1_000_000//INPUT_RATE
                    time.sleep(max(0, (pts-lead_us-clock_us())/1_000_000))
                    send(frame(AUDIO, epoch, pts, samples.tobytes()), partial=part==0)
                    sent += len(samples)
                    part += 1
                return anchor

            def caption(event, epoch, reason=None, *, nonempty=False):
                return (event['event'] == 'caption' and event['epoch'] == epoch
                        and (reason is None or event['reason'] == reason)
                        and bool(event['source'] or event['translation']) == nonempty)

            try:
                wait(lambda ev: ev['event'] == 'ready', timeout=15)
                send(frame(CONFIG, 80, pcm=b'{}'))
                send(frame(RESET, 81))
                wait(lambda ev: caption(ev, 81, 'reset'))
                first_clip = pcm[:int(3.35*INPUT_RATE)]
                origin = inject(81, first_clip)
                received, first = wait(lambda ev: caption(ev, 81, nonempty=True))
                self.assertEqual(first['audio_id'], EXPECTED_ID)
                self.assertEqual(first['offset_ms'], 0)
                self.assertLessEqual(first['playout_us'], received)
                self.assertGreater(first['valid_until_us'], received)
                reference = 45+(first['playout_us']-origin)/1_000_000
                self.assertAlmostEqual(first['matched_offset_seconds'], reference, delta=.045)
                self.assertLessEqual(first['cue_start_seconds'], first['offset_seconds']+.001)
                self.assertGreater(first['cue_end_seconds']+.001, first['offset_seconds'])
                with sqlite3.connect(DB.as_uri()+'?mode=ro', uri=True) as db:
                    expected, translated = db.execute('''select src,zh from cue join tracks on tracks.n=cue.n
                                               where id=? and a=? and b=?''',
                                           (EXPECTED_ID, first['cue_start_seconds'], first['cue_end_seconds'])).fetchone()
                self.assertEqual(first['source'], expected)
                self.assertEqual(first['translation'], translated)

                send(frame(CONFIG, 81, pcm=b'{"offset_ms":-5000}'))
                wait(lambda ev: ev['event'] == 'caption' and ev['epoch'] == 81 and ev['offset_ms'] == -5000)
                send(frame(CONFIG, 81, pcm=b'{"offset_ms":0}'))
                wait(lambda ev: ev['event'] == 'caption' and ev['epoch'] == 81 and ev['offset_ms'] == 0)
                send(frame(GAP, 81))
                wait(lambda ev: caption(ev, 81, 'gap'))
                gap_index = len(seen)
                send(frame(RESET, 82))
                wait(lambda ev: caption(ev, 82, 'reset'))
                stale = pcm[:320].tobytes()
                send(frame(AUDIO, 81, clock_us(), stale))
                clip = pcm[int(4.0*INPUT_RATE):int(7.3*INPUT_RATE)]
                inject(82, clip)
                wait(lambda ev: caption(ev, 82, nonempty=True))
                wait(lambda ev: caption(ev, 82) and ev.get('state') == 'LOST')
                self.assertFalse(any(caption(ev, 81, nonempty=True) for _, ev in seen[gap_index:]))
                send(frame(QUIT, 82))
                wait(lambda ev: caption(ev, 82, 'quit'))
                # The clear on Quit is an input-pipe barrier; an earlier LOST
                # event can precede credits that have already reached stdout.
                self.assertEqual(sum(ev['bytes'] for _, ev in seen if ev['event']=='credit'),
                                 first_clip.nbytes+len(stale)+clip.nbytes)
                self.assertEqual(process.wait(timeout=5), 0, process.stderr.read())
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=4)
                thread.join(timeout=4)


if __name__ == '__main__':
    unittest.main()
