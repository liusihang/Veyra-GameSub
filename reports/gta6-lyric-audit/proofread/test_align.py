"""Small behavior checks; no real song or lyric fixtures."""
import unittest

from align import align


class AlignTests(unittest.TestCase):
    def test_release_intro_and_game_cut_are_not_forced_to_one_offset(self):
        refs = [[12.0, "We block the empty calendar"], [16.0,"Now review the subject heading"],
                [20.0,"This stanza gets cut from the broadcast"], [38.0,"Send the checklist to the drummer"],
                [41.0,"Approve the calendar invitation"]]
        cues = [[0.5,3.0,refs[0][1]], [4.5,7.0,refs[1][1]],
                [15.0,17.0,refs[3][1]],[18.0,21.0,refs[4][1]]]
        translated = [[12., "第一段占位译词"], [16.03, "第二段占位译词"], [38.4,"超出安全容差"],
                      [41.01,"最后一段占位译词"]]
        result = align(cues, refs, translated)
        self.assertEqual([r["status"] for r in result["cues"]], ["exact"]*4)
        self.assertEqual([r["reference_span"] for r in result["cues"]], [[0,1],[1,2],[3,4],[4,5]])
        self.assertEqual([r["translation_indices"] for r in result["cues"]], [[0],[1],[],[3]])
        self.assertEqual(result["metrics"]["translation_linked_cues"], 3)
        self.assertEqual(len(result["metrics"]["offset_jumps"]), 1)
        self.assertNotIn("empty calendar", str(result))
        self.assertNotIn("占位译词", str(result))

    def test_split_and_merge(self):
        refs = [[10., "We send a note beside the blue folder"],
                [21., "Meet me near the red ladder"], [23., "Check the broken padlock first"]]
        cues = [[0.,1.,"We send a note"],[1.,2., "beside the blue folder"],
                [10.,14., "Meet me near the red ladder, check the broken padlock first"]]
        result = align(cues, refs, [])
        self.assertEqual([r["status"] for r in result["cues"]], ["close"]*3)
        self.assertEqual([r["reference_span"] for r in result["cues"]], [[0,1],[0,1],[1,3]])

    def test_repeat_with_no_context_declines_assignment(self):
        refs = [[8.0,"Fold up the paper airplane"],[20.0,"We lowered the flag after sunset"],
                [30.0,"Fold up the paper airplane"]]
        cues = [[1.0,3.0, "Fold up the paper airplane"]]
        result = align(cues, refs, [])
        exact = result["cues"][0]
        self.assertEqual(exact["status"], "ambiguous")
        self.assertIsNone(exact["reference_span"])
        self.assertEqual(len(exact["alternative_reference_spans"]), 1)

    def test_noise_is_unmatched_and_does_not_move_later_cue(self):
        refs = [[1.0,"Adjust the antenna today"],[5.0,"My phone is downstairs"]]
        cues = [[0.2,1.0,"Adjust the antenna today"],[3.,3.8,"purple exhaust slalom"],
                [5.0,6.0,"My phone is downstars"]]
        result = align(cues, refs, [])
        self.assertEqual([r["status"] for r in result["cues"]], ["exact","unmatched","close"])
        self.assertEqual(result["cues"][-1]["reference_span"], [1,2])

    def test_no_source(self):
        self.assertEqual(align([[1.,2.,"source line"]], [], [])["metrics"]["counts"]["unmatched"], 1)

    def test_unicode_and_credit_lines(self):
        r = align([[.5,2., "今天重新打开那扇窗"]], [[0.0,"翻译：占位姓名"],[.4,"今天重新打開那扇窗"]], [[.4,"这里是另一语言"]])
        self.assertIn(r["cues"][0]["status"], {"close", "review"})
        self.assertEqual(r["cues"][0]["reference_span"], [1,2])


if __name__ == "__main__":
    unittest.main()
