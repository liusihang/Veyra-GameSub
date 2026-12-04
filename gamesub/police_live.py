"""Local streaming police-radio subtitles for an OBS browser source."""
import argparse
from contextlib import chdir
import json
from pathlib import Path
import sys
import time
import wave

from .police import Channel, Grammar
from .web import Server

BASE = Path(__file__).resolve().parents[1]


class Listener:
    def __init__(self, rec, grammar, channel, emit):
        self.rec, self.grammar, self.channel, self.emit = rec, grammar, channel, emit
        self.pending = ''
        self.shown = None
        self.since = 0.
        self.rec.SetWords(True)

    def update(self, result, final, elapsed):
        text = result.get('text' if final else 'partial', '').strip()
        if final:
            hit = self.grammar.match(text)
            words = result.get('result', [])
            if not words or min(w['conf'] for w in words) < .55 or sum(w['conf'] for w in words)/len(words) < .83:
                hit = None
            self.channel.put(hit, text, final=True)
            self.pending, self.shown = '', None
            if hit:
                self.emit(elapsed, 'confirmed', hit, text)
        elif text != self.pending:
            self.pending, self.since, self.shown = text, elapsed, None
            self.channel.put(None, '', final=False)
        elif text and elapsed-self.since >= .18:
            if self.shown is None:
                self.shown = self.grammar.match(text) or False
                if self.shown:
                    self.channel.put(self.shown, text, final=False)
                    self.emit(elapsed, 'preview', self.shown, text)
            if self.shown:
                self.channel.put(self.shown, text, final=False)

    def feed(self, pcm, elapsed):
        final = self.rec.AcceptWaveform(pcm)
        self.update(json.loads(self.rec.Result() if final else self.rec.PartialResult()), final, elapsed)

    def end(self, elapsed):
        self.update(json.loads(self.rec.FinalResult()), True, elapsed)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument('--wav', type=Path, help='单声道 16-bit PCM WAV')
    source.add_argument('--device', type=int, help='采集卡或游戏混音输入端点编号')
    source.add_argument('--devices', action='store_true')
    source.add_argument('--pick', action='store_true', help='列出音频输入设备并选择本次监听端点')
    p.add_argument('--model', type=Path, default=BASE/'models/vosk-model-small-en-us-0.15')
    p.add_argument('--grammar', type=Path, default=BASE/'data/police/dispatch.csv')
    p.add_argument('--port', type=int, default=8766)
    p.add_argument('--fast', action='store_true', help='离线测评：按音频时间输出，不启动浏览器源')
    p.add_argument('--loop', action='store_true', help='重复回放 WAV')
    args = p.parse_args(argv)
    if args.devices or args.pick:
        import sounddevice as sd
        inputs = set()
        for n,dev in enumerate(sd.query_devices()):
            if dev['max_input_channels']:
                inputs.add(n)
                print(n, dev['name'], sd.query_hostapis(dev['hostapi'])['name'], int(dev['default_samplerate']))
        if args.devices:
            return 0
        choice = input('输入游戏混音或采集卡对应的设备编号：').strip()
        if not choice.isascii() or not choice.isdecimal() or int(choice) not in inputs:
            p.error('没有对应的录音端点')
        args.device = int(choice)
    if (args.fast or args.loop) and not args.wav:
        p.error('--fast / --loop 只适用于 --wav')
    if args.loop and args.fast:
        p.error('--fast 和 --loop 不能同时启用')
    if not args.model.is_dir():
        p.error('找不到本地英文语音模型；用 --model 指定解压后的 Vosk 英文模型目录')
    from vosk import Model, KaldiRecognizer, SetLogLevel
    SetLogLevel(-1)
    grammar = Grammar(args.grammar)
    # Some Windows Vosk builds open model files through narrow Win32 APIs.
    # Change cwd via Unicode Python before starting any threads; the DLL sees only ASCII paths.
    with chdir(args.model):
        model = Model('.')
    now = [0.]
    channel = Channel(clock=(lambda: now[0]) if args.fast else time.monotonic)
    def emit(elapsed, phase, hit, en):
        print(json.dumps(dict(audio_s=round(elapsed,3), phase=phase, rule=hit.rule,
                              en=en, **channel.snapshot()) , ensure_ascii=False), flush=True)
    def listener(rate):
        return Listener(KaldiRecognizer(model, rate), grammar, channel, emit)

    server = None
    try:
        if not args.fast:
            server = Server(channel, port=args.port, html=Path(__file__).with_name('police_overlay.html').read_text(encoding='utf-8'))
            print(f'OBS 浏览器源 http://127.0.0.1:{server.http.server_port}/', file=sys.stderr, flush=True)
        if args.wav:
            while True:
                channel.reset()
                with wave.open(str(args.wav), 'rb') as f:
                    rate = f.getframerate()
                    if f.getsampwidth()!=2 or f.getnchannels()!=1 or rate<16000 or f.getcomptype()!='NONE':
                        p.error('WAV 需为至少 16 kHz 单声道 16-bit PCM')
                    engine, start = listener(rate), time.monotonic()
                    while block := f.readframes(round(rate*.08)):
                        now[0] = f.tell()/rate
                        if not args.fast:
                            time.sleep(max(0, start+now[0]-time.monotonic()))
                        engine.feed(block, now[0])
                    engine.end(now[0])
                if not args.fast:
                    time.sleep(4.6)
                if not args.loop:
                    break
        else:
            import sounddevice as sd
            rate = int(sd.query_devices(args.device,'input')['default_samplerate'])
            channels = 1
            try:
                sd.check_input_settings(device=args.device, channels=1, samplerate=rate, dtype='int16')
            except sd.PortAudioError:
                channels = 2
                sd.check_input_settings(device=args.device, channels=2, samplerate=rate, dtype='int16')
            engine, start = listener(rate), time.monotonic()
            with sd.RawInputStream(device=args.device, channels=channels, samplerate=rate, dtype='int16', latency='low') as stream:
                frames = round(rate*.08)
                while True:
                    block, overflow = stream.read(frames)
                    if overflow:
                        channel.reset()
                        engine = listener(rate)
                        continue
                    if channels == 2:
                        from array import array
                        v = memoryview(block).cast('h')
                        block = array('h', ((l+r)//2 for l,r in zip(v[::2],v[1::2]))).tobytes()
                    engine.feed(bytes(block), time.monotonic()-start)
    except KeyboardInterrupt:
        return 0
    finally:
        if server:
            server.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
