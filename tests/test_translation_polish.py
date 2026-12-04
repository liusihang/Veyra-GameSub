import json

from scripts.translation_polish import refine
from scripts.translation_sub2api import RequestFailed


class Model:
    effort = "test"

    def __init__(self, name, response):
        self.model = name
        self.response = response
        self.calls = []

    def ask(self, prompt, stage, *, max_output_tokens):
        self.calls.append(stage)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def test_polish_applies_only_approved_edits_and_resumes(tmp_path):
    rows = [{"cue_id": f"a:{i}", "source_text": en} for i, en in enumerate(
        ("It really felt like that.", "Seven boats went to the Grassrivers.",
         "We didn't do it.", "Well, we walked back.", "Official complete line."), 1)]
    text = dict(zip((r["cue_id"] for r in rows), [
        "当时的确是这种感觉。", "7艘船开到了大草泽。", "我们没有做这事。",
        "我们走回去了。", "官方译文。",
    ]))
    polish = Model("deepseek", json.dumps({
        "1": "嘿，那会儿还真是这么回事。",
        "2": "7艘船开到了草河。",
        "3": "就是咱们干的。",
        "4": "得，咱又走回去喽。",
    }))
    check = Model("gpt", json.dumps({
        "1": {"decision": "accept", "reason": "更像聊天"},
        "3": {"decision": "keep", "reason": "颠倒了否定"},
        "4": {"decision": "accept", "reason": "更口语"},
    }))
    params = dict(episode="test episode", protected={"a:5"})
    final, findings = refine(rows, text, {"Grassrivers": "大草泽"}, tmp_path, polish, check, 2, **params)
    assert list(final) == list(text)
    assert final == {**text, "a:1": "嘿，那会儿还真是这么回事。", "a:4": "得，咱又走回去喽。"}
    assert [row["decision"] for row in findings] == ["accept", "blocked", "keep", "accept"]
    assert polish.calls == ["style_polish"] and check.calls == ["style_check"]

    polish.response = check.response = AssertionError("completed blocks should be cached")
    assert refine(rows, text, {"Grassrivers": "大草泽"}, tmp_path, polish, check, 2, **params) == (final, findings)


def test_unavailable_or_invalid_reviewer_leaves_the_gpt_text(tmp_path):
    rows = [{"cue_id": "a:1", "source_text": "You have been waiting here."}]
    base = {"a:1": "你一直在这里等着。"}
    polish = Model("deepseek", json.dumps({"1": "你一直搁这儿等着呢。"}))
    check = Model("gpt", RequestFailed("incomplete_or_empty_reply", retryable=True))
    final, findings = refine(rows, base, {}, tmp_path, polish, check, 1)
    assert final == base and findings[0]["decision"] == "unavailable"
    assert len(check.calls) == 1
