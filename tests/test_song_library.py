"""Checks for full-mix duration and subtitle mapping in the music builder."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import soundfile as sf

from gamesub.config import Config
from gamesub.fingerprint import Library
from scripts.build_song_library import assemble, extract, initialize_worker, public_cues, unique_audio_records


class SongLibraryTests(unittest.TestCase):
    def test_internal_review_state_does_not_change_final_lyrics(self):
        track = dict(cues=[
            dict(start_ms=1000, end_ms=2000, text='Existing lyric', translation='已有歌词', uncertain=True),
            dict(start_ms=2000, end_ms=3000, text='', translation='', uncertain=False),
            dict(start_ms=3000, end_ms=4000, text='粤语原词', translation='', uncertain=False)])
        self.assertEqual(public_cues(track), [
            (1., 2., 'Existing lyric', '已有歌词', None),
            (3., 4., '粤语原词', '', None)])

    def test_full_audio_including_instrumental_tail_is_searchable(self):
        cfg = Config()
        initialize_worker(cfg)
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / 'hashes').mkdir()
            rate, seconds = cfg.rate, 65
            rng = np.random.default_rng(325)
            pcm = rng.normal(0., .1, (rate * seconds, 2)).astype('float32')
            pcm[:rate * 28] = 0  # Long instrumental opening silence must not truncate the file.
            audio = work / 'full-original.wav'
            sf.write(audio, pcm, rate, subtype='FLOAT')
            record = dict(n=1, id='1234abcd', title='Instrumental', artist='Performer',
                          instrumental=True, has_final_subtitle=False, cues=None,
                          source=dict(hash='1234abcd'), original_audio=str(audio),
                          cached_audio=str(audio), audio_sha256='test-original')
            stats = extract(record, work, cfg)
            self.assertEqual(stats['frames'], seconds * rate)
            self.assertEqual(stats['processed_until_frame'], seconds * rate)
            self.assertEqual(stats['channels'], 2)
            self.assertGreater(stats['last_hash_seconds'], 63.)
            alias = dict(record, n=2, id='abcd1234', title='Instrumental Night')
            alias_stats = dict(stats, id=alias['id'])
            with np.load(work / 'hashes' / f"{record['id']}.npz", allow_pickle=False) as cached:
                np.savez_compressed(work / 'hashes' / f"{alias['id']}.npz", hashes=cached['hashes'], stats=json.dumps(alias_stats))
            coverage = {record['id']: stats, alias['id']: alias_stats}
            retained, removed = unique_audio_records([record, alias], coverage, work)
            self.assertEqual(removed, {alias['id']: record['id']})
            self.assertEqual(retained, [record])
            summary = dict(input_signature='test-full-original')
            path = assemble(retained, coverage, work, cfg, summary)
            lib = Library(path, cfg, readonly=True)
            try:
                match = lib.match(pcm[rate * 60:round(rate * 62.35)].mean(axis=1), 62.35)
                self.assertIsNotNone(match)
                self.assertEqual(match.audio_id, record['id'])
                self.assertLess(abs(match.offset_seconds - 62.35), .2)
                self.assertEqual(lib.cues(record['id']), [(0., 65., '', '纯音乐，请欣赏', None)])
                info = json.loads(lib.db.execute('SELECT info FROM tracks').fetchone()[0])
                self.assertEqual(info['source_audio_kind'], 'game_original_full_mix')
                self.assertTrue(info['full_length'])
                self.assertTrue(info['instrumental'])
                self.assertEqual(len(lib.by_id), 1)
                self.assertNotIn(alias['id'], lib.by_id)
                self.assertEqual(lib.db.execute('SELECT count(*) FROM cue WHERE n=2').fetchone()[0], 0)
                self.assertFalse(lib.db.execute("SELECT name FROM sqlite_master WHERE name='music_audio_alias'").fetchall())
            finally:
                lib.close()


if __name__ == '__main__':
    unittest.main()
