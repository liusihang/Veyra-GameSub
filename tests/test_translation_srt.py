from unittest.mock import Mock

import pytest

from scripts.translate_subtitles import run_srt_stage
from scripts.translation_srt import load_source, parse_srt, read_reply, render_srt
from scripts.translation_sub2api import OutputLimit


EN = ("1\n00:00:00,125 --> 00:00:01,573\nRemember the grass?\n\n"
      "2\n00:00:01,690 --> 00:00:02,259\nThe kind you smoke.\n\n")
CUES = parse_srt(EN)
DRAFT = render_srt(CUES, ["还记得那草吗？", "能抽的那种。"])
CONTEXT = {"program": "Full episode", "locked_terms": {}, "official_cues": {}}


@pytest.mark.parametrize("broken", [
    DRAFT.replace("02,259", "02,260"),
    DRAFT.replace("\n2\n", "\n1\n"),
    DRAFT.replace("能抽的那种。", ""),
    DRAFT.split("\n\n", 1)[0],
    render_srt(CUES[::-1], ["能抽的那种。", "还记得那草吗？"]),
])
def test_reject_moved_times_duplicate_missing_empty_and_reordered_cues(broken):
    with pytest.raises(ValueError):
        read_reply(broken, CUES)


def test_source_is_read_in_full_and_verified_against_audio_index(tmp_path):
    path = tmp_path / "episode.srt"
    path.write_text(EN, encoding="utf-8")
    rows = [dict(start_time=.125, end_time=1.573, source_text=CUES[0].text),
            dict(start_time=1.690, end_time=2.259, source_text=CUES[1].text)]
    assert load_source(path, rows) == (EN, CUES)
    rows[1]["end_time"] += .001
    with pytest.raises(ValueError, match="时间码不一致"):
        load_source(path, rows)


def test_full_review_and_fallback_requests_always_receive_both_complete_srts(tmp_path):
    reviewed = ["还记得那草吗？", "就是能卷起来抽的大麻。"]
    api = Mock(model="review-model", effort="high")

    def answer(prompt, *_args, **_kwargs):
        if "Review all 2 cues" in prompt:
            raise OutputLimit()
        if "ONLY cues 1 through 1" in prompt:
            return "NO_CHANGES"
        return render_srt(CUES[1:], reviewed[1:])

    api.ask.side_effect = answer

    args = EN, CUES, CONTEXT, tmp_path, api, "review"
    assert run_srt_stage(*args, draft=DRAFT) == (reviewed, {}, ["1-1", "2-2"])
    prompts = [call.args[0] for call in api.ask.call_args_list]
    assert len(prompts) == 3
    assert all(EN in prompt and DRAFT in prompt for prompt in prompts)
    assert "Review all 2 cues" in prompts[0]
    assert {prompt.split("Review ONLY cues ")[1].split(",")[0] for prompt in prompts[1:]} == {"1 through 1", "2 through 2"}

    api.ask.reset_mock()
    assert run_srt_stage(*args, draft=DRAFT) == (reviewed, {}, ["1-1", "2-2"])
    api.ask.assert_not_called()


def test_sparse_review_can_only_change_text_at_known_coordinates():
    draft, _ = read_reply(DRAFT, CUES)
    patch = render_srt(CUES[1:], ["就是能抽的大麻。"])
    assert read_reply(patch, CUES, baseline=draft)[0] == [draft[0], "就是能抽的大麻。"]
    with pytest.raises(ValueError, match="时间码不符"):
        read_reply(patch.replace("02,259", "02,260"), CUES, baseline=draft)
    with pytest.raises(ValueError, match="范围外"):
        read_reply(patch, CUES[:1], baseline=draft[:1])


def test_invalid_whole_output_is_not_silently_retimed_or_split(tmp_path):
    api = Mock(model="draft-model", effort="high")
    api.ask.return_value = DRAFT.replace("02,259", "02,260")
    with pytest.raises(ValueError, match="时间码不符"):
        run_srt_stage(EN, CUES, CONTEXT, tmp_path, api, "draft")
    assert len(api.ask.call_args_list) == 2
    assert all(EN in call.args[0] and "all 2 cues" in call.args[0] for call in api.ask.call_args_list)
    assert not list(tmp_path.iterdir())
