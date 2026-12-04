"""Song-only routing, acoustic lifetime, lyric boundaries and transport clearing."""
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gamesub.config import Config
from gamesub.live import Display
from gamesub.music import song_metadata, presentation_key
from gamesub.multi import MultiEngine, channel_presentation
from gamesub.tracker import Timeline
from gamesub import veyra_worker as worker


def display():
    d = Display()
    d.music = song_metadata(json.dumps(dict(categories=['music'], title='Game recording', artist='Singer')))
    d.duration = 30
    d.cues = [(1., 2., 'First', '第一句', None), (3., 4., 'Second', '第二句', None),
              (5., 6., 'Third', '第三句', None)]
    match = SimpleNamespace(capture_timestamp=10., offset_seconds=0., confidence=20., matched_hash_count=20)
    d.line = Timeline(state='LOCKED', audio_id='song', pos=0, stamp=10, expires=20, match=match)
    return d


class MusicTests(unittest.TestCase):
    def test_only_explicit_music_metadata_enters_song_hud(self):
        for info in ('{}', 'null', '[]', '{', '{"categories":null}',
                     '{"categories":["talk"],"title":"A","artist":"B"}'):
            with self.subTest(info=info): self.assertIsNone(song_metadata(info))
        self.assertEqual(song_metadata('{"categories":["music"],"title":" A ","artist":" B "}'),
                         dict(title='A', artist='B', instrumental=False))

    def test_song_identity_survives_intro_and_gaps_without_promoting_future_lyrics(self):
        d = display()
        for now in (10.5, 12., 12.8, 16.2):
            with self.subTest(now=now):
                song = d.snapshot(now)['music']
                self.assertEqual(song['title'], 'Game recording')
                self.assertEqual(song['current_index'], -1)
                self.assertEqual(song['cues'], [])
        first = d.snapshot(11.5)['music']
        self.assertEqual(first['current_index'], 0)
        self.assertEqual([c['index'] for c in first['cues']], [0, 1])
        self.assertEqual(first['valid_until_us'], 12_000_000)
        middle = d.snapshot(13.5)['music']
        self.assertEqual([c['index'] for c in middle['cues']], [0, 1, 2])
        self.assertEqual(middle['current_index'], 1)

    def test_offset_applies_once_to_cues_and_their_deadline(self):
        d = display(); d.offset = .5
        song = d.snapshot(10.6)['music']
        self.assertEqual(song['current_index'], 0)
        self.assertEqual(song['valid_until_us'], 11_500_000)
        self.assertAlmostEqual(song['position_seconds'], 1.1)

    def test_expiry_switching_reset_and_audio_end_do_not_retain_metadata(self):
        d = display()
        self.assertIsNone(d.snapshot(20.)['music'])
        d.line = Timeline(state='SWITCHING')
        self.assertIsNone(d.snapshot(11.)['music'])
        d.line = Timeline()
        self.assertIsNone(d.snapshot(11.)['music'])
        d = display(); d.duration = .25
        self.assertIsNone(d.snapshot(10.5)['music'])

    def test_wire_is_deduplicated_without_per_frame_updates_and_clears_on_gap(self):
        d = display(); stream = worker._Stream(Config()); stream.epoch = 7
        with patch.object(worker, '_write') as emit:
            stream.publish(d, 11_100_000)
            stream.publish(d, 11_400_000)
            songs = [c for c in emit.call_args_list if c.args[0] == 'music']
            self.assertEqual(len(songs), 1)
            self.assertEqual(songs[0].kwargs['epoch'], 7)
            self.assertEqual(songs[0].kwargs['music']['current_index'], 0)
            stream._accept(worker.FrameType.GAP, 7, 0, b'')
            songs = [c for c in emit.call_args_list if c.args[0] == 'music']
            self.assertIsNone(songs[-1].kwargs['music'])
            self.assertEqual(songs[-1].kwargs['reason'], 'gap')
        self.assertEqual(presentation_key(d.snapshot(11.1)['music']), presentation_key(d.snapshot(11.4)['music']))

    def test_channel_caption_adapter_never_emits_a_second_music_transport(self):
        presenter = channel_presentation(Config())
        with patch.object(worker, '_write') as emit:
            presenter.publish(display(), 11_100_000)
        emit.assert_not_called()

    def test_multi_song_state_is_independent_of_empty_caption_channels(self):
        engine = MultiEngine([])
        song = display().snapshot(10.5)['music']
        engine.channels = [SimpleNamespace(resource=SimpleNamespace(id='music', priority=20),
            caption=lambda now,offset:None, music=lambda now,offset:song,
            cv=threading.Condition(), published=SimpleNamespace(police_report=None),
            error='', processed_windows=1, replaced_windows=0)]
        snapshot = engine.snapshot(10.5)
        self.assertEqual(snapshot['captions'], [])
        self.assertEqual(snapshot['music']['audio_id'], 'song')


if __name__ == '__main__':
    unittest.main()
