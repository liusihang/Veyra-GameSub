"""Exercise the edit gates with synthetic inputs, never provider lyric text."""
import unittest

from correction_rules import confirm, confirm_local, confirm_short, proposals, proposals_short


OLD = "<i>We left the plain Grain folder</i>\nbeside the door near town!"
REF = "We left the plain green folder beside the door near town"


def _fixture(old=OLD,ref=REF):
    samples = [
        "The office above us is dark today",
        "A driver stopped outside under the sign",
        old,
        "They took the shortcut past the garden",
        "Someone rang twice then walked away",
    ]
    cues = [(i*5+1,i*5+5,txt) for i,txt in enumerate(samples)]
    source = [(i*5+8,ref if i==2 else txt) for i,txt in enumerate(samples)]
    alignment = {
        "cues":[
            {
                "cue_index":i,"status":"close" if i==2 else "exact","score":.94 if i==2 else 1.,
                "reference_span":[i,i+1],"offset_seconds":-7.
            } for i in range(5)
        ],
        "metrics":{"offset_jumps":[]},
    }
    return cues,source,alignment


def _words(text=REF, *, probability=.96, origin=10.55):
    return {
        "text":text,"origin_seconds":origin,
        "words":[{"word":s,"start":i*.25,"end":i*.25+.24,"probability":probability}
                 for i,s in enumerate(text.split())],
    }


class CorrectionTests(unittest.TestCase):
    def test_positive_preserves_markup_case_punctuation_and_newline(self):
        [proposal] = proposals(*_fixture())
        self.assertEqual(proposal["changed_positions"],[4])
        result = confirm(proposal,_words())
        self.assertTrue(result["accepted"],result)
        self.assertEqual(result["corrected_text"],OLD.replace("Grain","Green"))
        self.assertTrue(result["timing_checked"])

    def test_release_words_without_audio_support_do_not_overwrite(self):
        [proposal] = proposals(*_fixture())
        self.assertFalse(confirm(proposal,"We left the plain grain folder beside the door near town")["accepted"])
        self.assertFalse(confirm(proposal,"green")["accepted"])

    def test_repeat_or_competing_old_audio_is_ambiguous(self):
        [proposal] = proposals(*_fixture())
        self.assertFalse(confirm(proposal,f"{REF}. {REF}.")["accepted"])
        self.assertFalse(confirm(proposal,f"{REF}. {OLD}.")["accepted"])

    def test_omitted_explicit_word_is_not_inserted(self):
        clean = "We put the darn cardboard folder beside the door near town"
        explicit = clean.replace("darn","damn")
        [proposal] = proposals(*_fixture(old=clean,ref=explicit))
        self.assertFalse(confirm(proposal,clean)["accepted"])
        self.assertFalse(confirm(proposal,explicit.replace("damn ",""))["accepted"])
        self.assertFalse(proposals(*_fixture(old=clean.replace("darn ",""),ref=explicit)))

    def test_local_timing_has_to_be_stable_on_both_sides(self):
        cues,source,align = _fixture()
        align["metrics"]["offset_jumps"] = [{"cue_before":1,"cue_after":3}]
        self.assertFalse(proposals(cues,source,align))
        cues,source,align = _fixture()
        align["cues"][4]["offset_seconds"] -= 1.2
        self.assertFalse(proposals(cues,source,align))
        cues,source,align = _fixture()
        align["cues"][1]["status"]="unmatched"
        self.assertFalse(proposals(cues,source,align))

    def test_shared_reference_and_non_one_to_one_are_ineligible(self):
        cues,source,align = _fixture()
        align["cues"][1]["reference_span"]=[1,3]
        self.assertFalse(proposals(cues,source,align))
        cues,source,align = _fixture()
        align["cues"][2]["reference_span"]=[2,4]
        self.assertFalse(proposals(cues,source,align))

    def test_low_confidence_or_outside_cue_rejected(self):
        [proposal] = proposals(*_fixture())
        bad = _words()
        bad["words"][4]["probability"]=.69
        self.assertFalse(confirm(proposal,bad)["accepted"])
        self.assertFalse(confirm(proposal,_words(origin=3.))["accepted"])

    def test_spelling_and_slang_styles_remain_unchanged(self):
        a = "We keep walking toward the red bridge beside the pier every day"
        self.assertFalse(proposals(*_fixture(old=a.replace("walking","walkin'"),ref=a)))
        b = "We found Johns lost phone beneath the wooden picnic table at noon"
        self.assertFalse(proposals(*_fixture(old=b,ref=b.replace("Johns","John's"))))

    def test_local_context_ignores_audio_disagreement_away_from_target(self):
        [proposal] = proposals(*_fixture())
        audio = _words(REF.replace("door","port"))
        self.assertFalse(confirm(proposal,audio)["accepted"])
        decision = confirm_local(proposal,audio)
        self.assertTrue(decision["accepted"],decision)
        self.assertEqual(decision["corrected_text"],OLD.replace("Grain","Green"))
        self.assertEqual(decision["context_word_count"],5)

    def test_local_rejects_edge_or_single_word_support(self):
        [edge] = proposals(*_fixture(old=REF.replace("left","lift"),ref=REF))
        self.assertFalse(confirm_local(edge,_words())["accepted"])
        [proposal] = proposals(*_fixture())
        self.assertFalse(confirm_local(proposal,_words("green"))["accepted"])
        self.assertFalse(confirm_local(proposal,_words(REF.replace("green","blue")))["accepted"])

    def test_local_rejects_repeats_and_conflicting_contexts(self):
        [proposal] = proposals(*_fixture())
        self.assertFalse(confirm_local(proposal,_words(REF+" "+REF))["accepted"])
        self.assertFalse(confirm_local(proposal,_words(REF+" "+REF.replace("green","grain")))["accepted"])

    def test_local_requires_strict_audio_word_support_and_timing(self):
        [proposal] = proposals(*_fixture())
        self.assertFalse(confirm_local(proposal,_words(probability=.79))["accepted"])
        self.assertFalse(confirm_local(proposal,_words(origin=9.))["accepted"])
        self.assertFalse(confirm_local(proposal,REF)["accepted"])

    def test_local_accepts_two_nonadjacent_edits_with_consistent_overlap(self):
        ref = "The huge grey clouds rolled above our open fields at noon yesterday before drifting out toward the deep blue lake"
        noisy = ref.replace("rolled","ruled").replace("open","often")
        [proposal] = proposals(*_fixture(old=noisy,ref=ref))
        self.assertEqual(proposal["changed_positions"],[4,7])
        audio = _words(ref.replace("lake","road"))
        decision = confirm_local(proposal,audio)
        self.assertTrue(decision["accepted"],decision)
        self.assertEqual(decision["corrected_text"],ref)

    def test_short_five_word_review_can_pass_with_fresh_audio(self):
        cue,ref = "Move the Grain crate west!", "Move the green crate west"
        c,r,align = _fixture(old=cue,ref=ref)
        align["cues"][2].update(status="review",score=.82)
        self.assertFalse(proposals(c,r,align))
        [proposal] = proposals_short(c,r,align)
        self.assertEqual(proposal["score"],.8)
        self.assertEqual(proposal["changed_positions"],[2])
        decision = confirm_short(proposal,_words(ref))
        self.assertTrue(decision["accepted"],decision)
        self.assertEqual(decision["corrected_text"],"Move the Green crate west!")
        self.assertEqual(decision["confirmation_method"],"short_context")

    def test_short_rejects_unsupported_conflicting_or_weak_audio(self):
        old,new = "Move the grain crate west", "Move the green crate west"
        [proposal] = proposals_short(*_fixture(old=old,ref=new))
        for observed in (old,"green",new+" "+old,new+" "+new):
            self.assertFalse(confirm_short(proposal,_words(observed))["accepted"])
        self.assertFalse(confirm_short(proposal,_words(new,probability=.84))["accepted"])
        self.assertFalse(confirm_short(proposal,_words(new,origin=7.))["accepted"])

    def test_short_needs_one_real_interior_change_and_stable_mapping(self):
        for old,new in [
            ("Drag the green crate west","Move the green crate west"),
            ("Move the brown box west","Move the green crate west"),
            ("Keep the sailin boat safe","Keep the sailing boat safe"),
        ]:
            self.assertFalse(proposals_short(*_fixture(old=old,ref=new)))
        self.assertFalse(proposals_short(*_fixture()))
        c,r,align = _fixture(old="Move the grain crate west",ref="Move the green crate west")
        align["cues"][2]["status"]="ambiguous"
        self.assertFalse(proposals_short(c,r,align))
        align["cues"][2]["status"]="review"
        align["cues"][4]["offset_seconds"]=-4.
        self.assertFalse(proposals_short(c,r,align))


if __name__ == "__main__":
    unittest.main()
