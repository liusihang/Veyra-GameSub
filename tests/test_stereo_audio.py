"""Native PCM transport and independent per-channel target retrieval."""
from dataclasses import replace
import json
import os
from pathlib import Path
import struct
import threading
import queue
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from scipy.signal import resample_poly
import soundfile as sf

from gamesub.config import Config
from gamesub.fingerprint import Evidence, Library, Match, mono
from gamesub.live import Display, Engine
from gamesub.multi import AudioWindow
from gamesub.target_fingerprint import TargetLibrary
from gamesub.tracker import Tracker
from gamesub import veyra_worker as worker


def reference(seed, rate=11025):
    rng=np.random.default_rng(seed)
    y=np.zeros(8*rate,np.float32)
    for _ in range(180):
        first=int(rng.uniform(0,7.7)*rate)
        t=np.arange(round(rng.uniform(.06,.25)*rate))/rate
        f=rng.uniform(250,2700)
        part=np.hanning(len(t))*np.sin(2*np.pi*(f*t+rng.uniform(-1800,1800)*t*t))
        y[first:first+len(part)]+=part
    return y


def native_config(channels=2, mask=3, rate=48000):
    return json.dumps(dict(protocol=2, sample_rate=rate, channels=channels,
                           channel_mask=mask, sample_format='f32le')).encode()


class NativePcmTest(unittest.TestCase):
    def test_native_window_grid_does_not_drift_after_a_slow_query(self):
        cfg=Config();stream=worker._Stream(cfg)
        stream._accept(worker.FrameType.CONFIG,1,0,native_config())
        with patch.object(worker,'_write'), patch.object(worker,'_clock_us') as clock:
            for first in range(0,3*48000,480):
                stamp=1_000_000+first*1_000_000//48000
                clock.return_value=stamp-500_000
                t=np.arange(first,first+480,dtype='float32')/48000
                samples=np.column_stack((t,-t)).astype('<f4')
                stream._accept(worker.FrameType.AUDIO,1,stamp,samples.tobytes())
        # A late consumer must choose the 2.5 s grid, not shift all subsequent
        # query windows to 2.59, 3.09, ... depending on CPU scheduling.
        parts,end,count=stream.window(3_590_000,round(1.5*48000))
        self.assertEqual((end,count),(3_500_000,120000))
        samples=np.concatenate(parts[::-1])
        self.assertEqual(samples.shape,(round(cfg.window*48000),2))
        self.assertAlmostEqual(float(samples[0,0]),.15,places=6)
        self.assertAlmostEqual(float(samples[-1,0]),2.5-1/48000,places=6)
        self.assertIsNone(stream.window(3_990_000,count))
        self.assertEqual(stream.window(4_000_000,count)[1:],(4_000_000,144000))

    def test_native_wire_reaches_multi_resource_entry_without_losing_channels(self):
        cfg=Config(interval=.01,warmup=.01,window=.02,fresh=.01)
        events=queue.Queue(); submitted=queue.Queue(); failures=queue.Queue()
        class Multi:
            def __init__(self,resources):
                self.npc_mode,self.npc_mode_revision='precision',0
                ready=threading.Event()
                ready.set()
                self.channels=[SimpleNamespace(error='',resource=resources[0],ready=ready)]
            def reset(self):pass
            def submit(self,samples,rate,end,channel_mask=0):submitted.put((samples,rate,end,channel_mask))
            def snapshot(self,now):
                return dict(captions=[],state='SEARCHING',source_text='',translated_text='',audio_id='',valid_until_us=None)
            def close(self):pass
        read,write=os.pipe()
        y=np.column_stack((np.arange(480),-np.arange(480))).astype('<f4')/1000
        def frame(kind,payload=b'',stamp=0):
            return struct.pack('<4sIQqII',b'VASR',kind,1,stamp,len(payload),0)+payload
        try:
            with patch('gamesub.multi.MultiEngine',Multi), patch.object(worker,'_start_obs',return_value=None), \
                 patch.object(worker,'_write',side_effect=lambda event,**fields:events.put((event,fields))), \
                 patch.object(worker,'_clock_us',return_value=1_010_000):
                def serve():
                    try:worker._serve_resources([SimpleNamespace(id='police',config=cfg)],read)
                    except BaseException as exc:failures.put(exc)
                thread=threading.Thread(target=serve,daemon=True);thread.start()
                self.assertEqual(events.get(timeout=3)[0],'ready')
                os.write(write,frame(1,native_config()))
                os.write(write,frame(3,y.tobytes(),1_000_000))
                samples,rate,end,mask=submitted.get(timeout=3)
                np.testing.assert_array_equal(samples,y)
                self.assertEqual((rate,end,mask),(48000,1.01,3))
                os.write(write,frame(4));thread.join(3)
                self.assertFalse(thread.is_alive())
                if not failures.empty():raise failures.get()
        finally:
            os.close(write);os.close(read)

    def test_native_pcm_keeps_both_channels_and_counts_frames_not_floats(self):
        cfg = Config(interval=.01, warmup=.01, window=.02, fresh=.01)
        stream = worker._Stream(cfg)
        stream._accept(worker.FrameType.CONFIG, 1, 0, native_config())
        y = np.column_stack((np.linspace(-.5, .5, 480), np.linspace(.5, -.5, 480))).astype('<f4')
        with patch.object(worker, '_clock_us', return_value=1_010_000), patch.object(worker, '_write') as emit:
            stream._accept(worker.FrameType.AUDIO, 1, 1_000_000, y.tobytes())
            self.assertEqual(emit.call_args.kwargs, dict(bytes=y.nbytes))
        self.assertEqual(stream.last_end_us, 1_010_000)
        self.assertEqual(stream.frames, 480)
        parts, end, consumed = stream.window(1_010_000, 0)
        np.testing.assert_array_equal(np.concatenate(parts[::-1]), y)
        self.assertEqual((end, consumed), (1_010_000, 480))

    def test_format_change_resets_audio_but_offset_change_keeps_native_format(self):
        stream = worker._Stream(Config())
        stream._accept(worker.FrameType.CONFIG, 2, 0, native_config())
        with patch.object(worker, '_clock_us', return_value=1_000_000), patch.object(worker, '_write'):
            stream._accept(worker.FrameType.AUDIO, 2, 1_000_000, np.ones((480,2),'<f4').tobytes())
            generation = stream.generation
            stream._accept(worker.FrameType.CONFIG, 2, 0, b'{"offset_ms":25}')
            self.assertEqual((stream.rate, stream.audio_channels), (48000,2))
            self.assertEqual(stream.generation, generation)
            stream._accept(worker.FrameType.CONFIG, 2, 0, native_config(1,4))
            self.assertGreater(stream.generation, generation)
            self.assertEqual(stream.frames, 0)
            self.assertEqual(len(stream.blocks), 0)
            # An in-flight packet from the previous epoch may have another layout.
            stream._accept(worker.FrameType.RESET, 3, 0, b'')
            stream._accept(worker.FrameType.CONFIG, 3, 0, native_config(2,3))
            stream._accept(worker.FrameType.AUDIO, 2, 1_000_000, np.ones(3,'<f4').tobytes())
            self.assertEqual(stream.frames, 0)

    def test_bad_layout_partial_frames_and_nonfinite_pcm_are_rejected(self):
        for values in [(2,4,48000),(9,511,48000),(2,3,0),(True,3,48000)]:
            with self.subTest(values=values), self.assertRaises(worker.ProtocolError):
                worker._Stream(Config())._accept(worker.FrameType.CONFIG, 1, 0, native_config(*values))
        stream = worker._Stream(Config())
        stream._accept(worker.FrameType.CONFIG, 1, 0, native_config())
        for pcm in [np.ones(3,'<f4'), np.array([0,np.nan],'<f4')]:
            with self.assertRaises(worker.ProtocolError):
                stream._accept(worker.FrameType.AUDIO, 1, 0, pcm.tobytes())

    def test_independent_cpp_layout_packet_carries_eight_channel_block(self):
        # No dependency on the worker's struct or encoder for this fixture.
        pcm = np.arange(480*8,dtype='<f4').reshape(480,8)/4000
        packet = struct.pack('<4sIQqII', b'VASR', 3, 7, 1_000_000, pcm.nbytes, 0)+pcm.tobytes()
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/'frame.bin'; p.write_bytes(packet)
            with p.open('rb') as f:
                kind, epoch, stamp, payload = worker._read_frame(f.fileno())
        stream=worker._Stream(Config())
        stream._accept(worker.FrameType.CONFIG,7,0,native_config(8,0x63f))
        with patch.object(worker,'_clock_us',return_value=1_000_000), patch.object(worker,'_write'):
            stream._accept(kind,epoch,stamp,payload)
        np.testing.assert_array_equal(stream.blocks[0][2],pcm)
        self.assertEqual(stream.last_end_us,1_010_000)

    def test_window_resamples_each_channel_without_overwriting_raw_pcm(self):
        raw=np.random.default_rng(18).normal(size=(48000,2)).astype('float32')
        before=raw.copy(); window=AudioWindow(raw,48000,1,3); cfg=Config(window=1,warmup=.5)
        stereo=window.pcm(cfg,multichannel=True)
        self.assertEqual(stereo.shape,(11025,2))
        np.testing.assert_array_equal(stereo[:,0],mono(raw[:,0],48000,11025))
        np.testing.assert_array_equal(stereo[:,1],mono(raw[:,1],48000,11025))
        self.assertIs(window.pcm(cfg,multichannel=True),stereo)
        np.testing.assert_array_equal(raw,before)

    def test_surround_legacy_mix_preserves_cpp_center_and_front_weights(self):
        # FL FR FC LFE BL BR: these are the existing C++ fallback weights.
        raw=np.eye(6,dtype='float32')
        expected=np.array([.1875,.1875,.625,0,0,0],dtype='float32')
        np.testing.assert_array_equal(mono(raw,11025,11025,0x3f),expected)


class StereoMatchingTest(unittest.TestCase):
    def test_recent_channel_hint_requeries_new_pcm_and_requires_continuous_strong_match(self):
        q=np.column_stack((np.ones(2000,'float32'),-np.ones(2000,'float32')))
        for aid,position,votes,fast in [('target',2.5,9,True),('target',2.5,8,False),
                                       ('target',3.5,20,False),('other',2.5,20,False)]:
            with self.subTest(aid=aid,position=position,votes=votes):
                lib=TargetLibrary.__new__(TargetLibrary);lib.cfg=Config()
                previous=Match('target',2.,100.,1.,20,0,0)
                lib.view_hint=('ch1',previous)
                queried=[]
                def query(samples,end,*args):
                    queried.append(float(samples[0]))
                    lib.last_diagnostics=dict(stage='rescue',candidates=[],work_ms=0)
                    return Evidence(Match(aid,position,end,1.,votes,0,0)) if samples[0]==-1 else Evidence()
                with patch.object(lib,'_mono_evidence',side_effect=query):
                    result=lib.evidence(q,100.5)
                self.assertEqual(queried,[-1.] if fast else [-1.,0.,1.])
                self.assertEqual(result.discovery.capture_timestamp,100.5)
                self.assertIsNot(result.discovery,previous)

    def test_failed_or_expired_hint_cannot_override_independent_view_conflict(self):
        q=np.column_stack((np.ones(2000,'float32'),-np.ones(2000,'float32')))
        lib=TargetLibrary.__new__(TargetLibrary);lib.cfg=Config()
        lib.view_hint=('ch1',Match('old',2.,100.,1.,20,0,0))
        def query(samples,end,*args):
            lib.last_diagnostics=dict(stage='rescue',candidates=[],work_ms=0)
            return Evidence(Match('mid' if samples[0]==0 else 'channel',2.5,end,1.,20,0,0))
        with patch.object(lib,'_mono_evidence',side_effect=query):
            result=lib.evidence(q,100.5)
        self.assertIsNone(result.discovery)
        self.assertTrue(result.ambiguous)
        lib.view_hint=('ch1',Match('old',2.,100.,1.,20,0,0))
        with patch.object(lib,'_mono_evidence',side_effect=query) as verify:
            result=lib.evidence(q,102.)
        self.assertEqual(verify.call_count,1)
        self.assertEqual(result.discovery.audio_id,'mid')

    def test_optimized_offset_counts_equal_independent_brute_votes(self):
        from collections import Counter
        from gamesub.police_landmark_fast import eligible_offsets
        rng=np.random.default_rng(13)
        for minimum in [3,4,6,9]:
            for size in [0,1,25,1000]:
                keys=np.sort(rng.integers(-40,400,size=size,dtype=np.int64))
                votes=Counter(int(k)+delta for k in keys for delta in (-1,0,1))
                expected=sorted((k,n) for k,n in votes.items() if n>=minimum)
                centers,counts=eligible_offsets(keys,minimum)
                self.assertEqual(list(zip(centers.tolist(),counts.tolist())),expected)

    def test_phase_cancelled_mid_recovers_via_independently_enhanced_channels(self):
        cfg=Config(max_postings=1000)
        x=reference(711)
        with TemporaryDirectory() as tmp:
            root=Path(tmp); wav=root/'reference.wav'; db=root/'index.sqlite'
            sf.write(wav,x,cfg.rate,subtype='FLOAT')
            old=Library(db,cfg); old.add(wav,'target'); old.close()
            lib=TargetLibrary(db,cfg,lambda aid:x)
            display=Display(); engine=Engine(lib,display)
            try:
                # Force the weak-query path to establish that each channel gets
                # its own enhanced extraction rather than sharing the mid's peaks.
                with patch.object(lib,'raw',return_value=[]), patch.object(lib,'target',wraps=lib.target) as enhance:
                    for end in [3.,3.5]:
                        q=x[round((end-cfg.window)*cfg.rate):round(end*cfg.rate)]
                        engine.step(np.column_stack((q,-q)),100+end)
                        if end==3.:
                            self.assertNotEqual(display.line.state,'LOCKED')
                    self.assertEqual(display.line.audio_id,'target')
                    self.assertEqual(display.line.state,'LOCKED')
                    self.assertGreaterEqual(enhance.call_count,3)
                    calls=[call.args[0] for call in enhance.call_args_list]
                    self.assertTrue(any(np.array_equal(a,-b) for a in calls for b in calls))
                # Two unrelated sources must not gain an identity merely by
                # being presented as two channels to the larger search.
                unknown=np.column_stack((reference(124)[:3*cfg.rate],reference(413)[:3*cfg.rate]))
                self.assertIsNone(lib.evidence(unknown,110.).discovery)
            finally:lib.close()

    def test_different_channel_identities_or_positions_cannot_manufacture_confirmation(self):
        lib=TargetLibrary.__new__(TargetLibrary); lib.cfg=Config()
        lib.view_hint=None
        q=np.column_stack((np.ones(2000,'float32'),-np.ones(2000,'float32')))
        tracker=Tracker(lib.cfg)
        for other in [Match('other',2.,100.,1.,20,0,0),Match('first',3.,100.,1.,20,0,0)]:
            results=iter([Evidence(),Evidence(Match('first',2.,100.,1.,20,0,0)),Evidence(other)])
            def query(*args):
                lib.last_diagnostics=dict(stage='rescue',candidates=[],work_ms=0)
                return next(results)
            with patch.object(lib,'_mono_evidence',side_effect=query):
                ev=lib.evidence(q,100.)
            self.assertIsNone(ev.discovery)
            self.assertTrue(ev.ambiguous)
            self.assertNotEqual(tracker.update(ev,100.).state,'LOCKED')


if __name__=='__main__':unittest.main()
