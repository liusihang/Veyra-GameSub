"""Capture end timestamps are exclusive; the last captured sample owns the label."""
import unittest

from scripts.smoke_npc_library import clip_at_capture_end


class CaptureEndpointTest(unittest.TestCase):
    def test_real_group_final_windows_still_contain_the_last_clip(self):
        for start, end in [(50.8345, 53.748), (13.2605, 17.954)]:
            clip = (start, end, 123, 123)
            with self.subTest(end=end):
                self.assertEqual(clip_at_capture_end([clip], end, 48000), clip)

    def test_endpoint_at_next_clip_start_still_belongs_to_preceding_gap(self):
        clips = [(0, 2, 1, 1), (2.3, 5, 2, 2)]
        self.assertIsNone(clip_at_capture_end(clips, 2.3, 48000))
        self.assertIsNone(clip_at_capture_end(clips, 2.1, 48000))
        self.assertEqual(clip_at_capture_end(clips, 2.5, 48000), clips[1])


if __name__ == '__main__':
    unittest.main()
