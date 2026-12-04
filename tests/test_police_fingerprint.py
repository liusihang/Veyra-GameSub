"""Preparation acceleration must preserve the radio hash format exactly."""
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
import sqlite3

import numpy as np

from gamesub.police_fingerprint import fast_analyzer, preparation_mono
from gamesub.fingerprint import mono
from gamesub.vendor.landmark import Analyzer, landmarks2hashes


class PolicePreparationTest(unittest.TestCase):
    def test_merge_preserves_different_streams_with_same_bank_id(self):
        from gamesub.config import Config
        from scripts.build_police_fingerprints import merge
        with TemporaryDirectory() as td:
            root = Path(td)
            (root/'work/banks').mkdir(parents=True)
            (root/'out').mkdir()
            np.savez(root/'work/banks/123.npz',sid=np.array([0x42,0x42]),
                     samples=np.array([32000,64000]),sha=np.array([[1]*32,[2]*32],np.uint8),
                     fp=np.array([[0,0,100],[1,1,101]]))
            merge(root,root/'work',root/'out',root/'scratch',
                  [dict(offset_hex='123',group='dispatch_central')],Config())
            db = sqlite3.connect(root/'out/police-library.sqlite')
            self.assertEqual(db.execute('SELECT count(*) FROM tracks').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT count(*) FROM aliases').fetchone()[0],2)
            self.assertEqual(len(set(r[0] for r in db.execute('SELECT id FROM tracks'))),2)
            db.close()

    def test_cached_resampling_equals_radio_sample_for_sample(self):
        rng = np.random.default_rng(72)
        for n in (12389, 58880, 199680, 333440):
            pcm = rng.integers(-32768,32767,n,dtype=np.int16)
            for rate in (11025,16000):
                np.testing.assert_array_equal(preparation_mono(pcm,32000,rate),
                    mono(pcm.astype(np.float32)/32768,32000,rate))

    def test_accelerated_hashes_equal_stock_for_varied_audio(self):
        rng = np.random.default_rng(142)
        for density in (70, 140):
            stock = Analyzer(density)
            fast = fast_analyzer(density)
            for seconds in (.07, .4, 1.5, 3.8, 8):
                t = np.arange(round(seconds*11025))/11025
                for y in (rng.normal(0, .03, len(t)),
                          np.sin(2*np.pi*(150*t+190*t*t)) * (np.sin(4*t) > 0),
                          np.zeros(len(t))):
                    a = landmarks2hashes(stock.peaks2landmarks(stock.find_peaks(y, 11025)))
                    b = landmarks2hashes(fast.peaks2landmarks(fast.find_peaks(y, 11025)))
                    np.testing.assert_array_equal(a, b)

    def test_pruning_ties_and_negative_values_match_stock(self):
        rng = np.random.default_rng(51)
        for s in (rng.integers(-3, 4, (256, 100)).astype(float),
                  np.full((256, 12), -2.), np.ones((256, 15))):
            a = Analyzer(70)
            b = fast_analyzer(70)
            p = a._decaying_threshold_fwd_prune(s, .98)
            q = b._decaying_threshold_fwd_prune(s, .98)
            np.testing.assert_array_equal(p, q)
            np.testing.assert_array_equal(a._decaying_threshold_bwd_prune_peaks(s, p, .98),
                                          b._decaying_threshold_bwd_prune_peaks(s, q, .98))


if __name__ == '__main__':
    unittest.main()
