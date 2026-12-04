import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.asr_hints import load_profiles, select_hints


def test_hotwords_follow_program_and_resource_but_not_ads_or_shared_stations():
    profiles = load_profiles(Path('data/asr-hints.json'))
    track = {'audio_id': 'audio_1de03e000_00000000_06d9c657',
             'official_program_names': {'en': 'Vice City True Stories'},
             'refs': [{'category': 'podcast', 'station': 'Vice City True Stories'}]}
    hints = select_hints(track, profiles, 'both')
    assert hints['vocabulary']['Skunk Ape'] == 3
    assert hints['vocabulary']['Vice City True Stories'] == 3
    assert 'Grass Rivers' in hints['context']
    assert 'Cocoteo FM' not in hints['vocabulary']
    dj = {'audio_id': 'other', 'refs': [{'category': 'banter', 'station': 'COCOTEO FM'}]}
    assert select_hints(dj, profiles, 'hotwords') == {'vocabulary': {'Cocoteo FM': 3}}
    dj['refs'].append({'category': 'speech', 'station': 'Vice City FM'})
    assert select_hints(dj, profiles, 'both') == {}
    dj['refs'] = [{'category': 'advert', 'station': 'Cocoteo FM'}]
    assert select_hints(dj, profiles, 'both') == {}


def test_retranscription_preserves_timestamps_and_keeps_profiles_separate(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path('scripts').resolve()))
    asr = importlib.import_module('qwen_asr')
    wav = tmp_path / 'asset.wav'
    asr.sf.write(wav, asr.np.zeros(16000, dtype='float32'), 16000)
    monkeypatch.setattr(asr, 'setup_provider', lambda: None)
    hints = {'vocabulary': {'Weazel News': 3}, 'context': 'This is a news bulletin.'}

    def recognize(chunk, options):
        assert options == hints and chunk.is_file()
        sentence = {'text': 'Weazel News.', 'begin_time': 200, 'end_time': 720}
        return SimpleNamespace(status_code=200, get_sentence=lambda: sentence), 'test-request'

    monkeypatch.setattr(asr, 'recognize_chunk', recognize)
    out = tmp_path / 'out'
    asr.one(wav, out, hints=hints)
    data = json.loads((out / 'asset.json').read_text())
    assert data['asr_hints'] == hints
    cue = data['cues'][0]
    assert (cue['source_text'], cue['start_time'], cue['end_time']) == ('Weazel News.', .2, .72)
    with pytest.raises(ValueError, match='新输出目录'):
        asr.one(wav, out)
