"""Deterministic controlled mixes, never label these PS5 captures."""
import argparse,sqlite3,json
from pathlib import Path
import numpy as np,soundfile as sf
from scipy.signal import butter,sosfilt
from gamesub.fingerprint import mono

def baseline(a):
    db=sqlite3.connect(a.db)
    items=[(i,d,json.loads(info)) for i,d,info in db.execute('SELECT id,duration,info FROM tracks ORDER BY id')]; db.close()
    def pick(cat,minsec):
        return next(id for id,d,info in items if d>minsec and any(r['category']==cat for r in info['refs']))
    podcast=pick('podcast',300); p2=next(id for id,d,info in items if d>300 and id!=podcast and any(r['category']=='podcast' for r in info['refs']))
    rng=np.random.default_rng(2408); sr=16000; cache={}
    def ref(id,start,n):
        if id not in cache:
            with sf.SoundFile(a.directory/'audio'/(id+'.opus')) as f: cache[id]=mono(f.read(dtype='float32',always_2d=True),f.samplerate,sr)
        y=cache[id][round(sr*start):round(sr*start)+n];assert len(y)==n
        return y/(np.sqrt(np.mean(y**2))+1e-7)*.14
    mix=[]; regions=[];at=0
    def add(id,off,sec,scenario,mode='',event='lock'):
        nonlocal at
        n=round(sec*sr); t=np.arange(n)/sr
        y=ref(id,off,n).copy() if id else np.zeros(n)
        noise=rng.normal(size=n); rumble=np.sin(2*np.pi*83*t+3*np.sin(t))+.6*np.sin(2*np.pi*164*t)
        if mode=='drive':y=sosfilt(butter(3,[180,3400],fs=sr,btype='bandpass',output='sos'),y)*.7+.12*rumble+.013*noise
        if mode=='busy':
            other=ref(p2,180,n); decay=np.exp(-(t%.83)*29)
            y=.7*y+.055*rumble+.38*other+.17*noise*decay+.015*noise
        if mode=='negative':y=.2*rumble+.06*noise
        if mode=='fade':
            a=min(n,sr); ramp=np.linspace(0,1,a);y[:a]=ref(podcast,42,a)*(1-ramp)+y[:a]*ramp
        mix.append(np.clip(y,-.98,.98)); regions.append(dict(start=at,end=at+sec,audio_id=id,offset=off,scenario=scenario,event=event));at+=sec
    add(None,0,4,'negative','negative')
    add(podcast,24,15,'stationary_reference',event='first')
    add(p2,46,15,'driving_model','drive','switch')
    add(podcast,118,15,'speech_and_transients','busy','switch')
    add(None,0,5,'pause_silence')
    add(podcast,133,10,'resume','','recovery')
    add(p2,75,7,'crossfade','fade','switch')
    for i in range(4): add([podcast,p2][i%2],17+9*i,4,'frequent_switch','','switch')
    add(None,0,6,'negative','negative')
    a.output.mkdir(parents=True,exist_ok=True);sf.write(a.output/'mix.wav',np.concatenate(mix),sr);(a.output/'truth.json').write_text(json.dumps(regions,indent=2))


def extended(a):
    with sqlite3.connect(f'{a.db.resolve().as_uri()}?mode=ro', uri=True) as db:
        items = [(i, d, {r['category'] for r in json.loads(info)['refs']})
                 for i, d, info in db.execute('SELECT id,duration,info FROM tracks ORDER BY id')]
    ids = {i for i, _, _ in items}
    p1 = 'audio_1d31b0000_00000000_105a2f88'
    p2 = 'audio_1d3727000_00000000_1b8a3f6b'
    repeated = 'audio_1d49f2000_00000000_1c64f651'
    long_program = 'audio_1d154d000_00000000_18c39e4a'
    if not {p1, p2, repeated, long_program} <= ids:
        raise ValueError('extended 场景需要全库及其参考音频')
    rng = np.random.default_rng(2408)
    sr = 48000
    mix = []
    regions = []
    at = 0

    def ref(id, start, n):
        with sf.SoundFile(a.directory/'audio'/(id+'.opus')) as f:
            f.seek(round(start*f.samplerate))
            y = mono(f.read(round(n*f.samplerate/sr), dtype='float32', always_2d=True), f.samplerate, sr)
        if len(y) < n:
            raise ValueError(f'{id} 在 {start} 没有足够样本')
        y = y[:n]
        return y/(np.sqrt(np.mean(y**2))+1e-7)*.14

    def add(id, off, sec, scenario, *, mode='', event=None, outgoing=None, ambiguous=False):
        nonlocal at
        n = round(sec*sr)
        t = np.arange(n)/sr
        y = ref(id, off, n) if id else np.zeros(n)
        noise = rng.normal(size=n)
        rumble = np.sin(2*np.pi*83*t+3*np.sin(t))+.6*np.sin(2*np.pi*164*t)
        if mode == 'drive':
            y = (sosfilt(butter(3, [180, 3400], fs=sr, btype='bandpass', output='sos'), y)*.7
                 + .12*rumble + .013*noise)
        elif mode == 'busy':
            y = .7*y + .055*rumble + .38*ref(p2, 180.31, n) + .17*noise*np.exp(-(t%.83)*29) + .015*noise
        elif mode == 'white':
            y = .13*noise
        elif mode == 'rumble':
            y = .2*rumble + .06*noise
        if outgoing:
            length = min(n, sr)
            ramp = np.linspace(0, 1, length)
            y[:length] = ref(*outgoing, length)*(1-ramp)+y[:length]*ramp
        mix.append(np.clip(y, -.98, .98))
        r = dict(start=at/sr, end=(at+n)/sr, audio_id=None if ambiguous else id, offset=off, scenario=scenario)
        if event:
            r['event'] = event
        if ambiguous:
            r.update(ambiguous=True, repeated_source=id)
        if outgoing:
            r['crossfade_seconds'] = length/sr
        regions.append(r)
        at += n

    add(None, 0, 5, 'white_noise', mode='white')
    add(p1, 24.42, 13, 'stationary_reference', event='first')
    add(p2, 46.22, 13, 'driving_model', mode='drive', event='switch')
    add(p2, 79.47, 8, 'same_asset_seek', event='seek')
    add(p2, 79.47, 9, 'same_excerpt_replay', event='seek')
    add(p1, 118.66, 14, 'speech_and_transients', mode='busy', event='switch')
    add(None, 0, 5, 'pause_silence')
    add(p1, 132.66, 10, 'resume', event='recovery')
    add(p2, 75.31, 11, 'crossfade', event='switch', outgoing=(p1, 142.66))
    for i in range(4):
        add((p1, p2)[i%2], 17.14+9*i, 4, 'frequent_switch', event='switch')
    add(None, 0, 6, 'non_reference_rumble', mode='rumble')
    add(long_program, 409.37, 12, 'long_offset', event='recovery')
    for category, length in [('news', 9), ('talk', 9), ('show', 8), ('advert', 8),
                             ('banter', 7), ('ident', 6), ('speech', 5)]:
        choices = [id for id, duration, cats in items if category in cats and duration > length+3]
        add(rng.choice(choices).item(), 2.37, length, category, event='switch')
    add(None, 0, 4, 'pause_silence')
    add(repeated, 43.4, 7, 'ambiguous_repeated_motif', ambiguous=True)
    add(repeated, 55.1, 11, 'after_repeated_motif', event='recovery')
    add(None, 0, 5, 'white_noise', mode='white')

    a.output.mkdir(parents=True, exist_ok=True)
    sf.write(a.output/'mix.wav', np.concatenate(mix), sr)
    (a.output/'truth.json').write_text(json.dumps(regions, indent=2)+'\n', encoding='utf-8')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('db', type=Path)
    p.add_argument('directory', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--profile', choices=('baseline', 'extended'), default='baseline')
    a = p.parse_args()
    (extended if a.profile == 'extended' else baseline)(a)


if __name__ == '__main__':
    main()
