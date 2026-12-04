import sqlite3

from scripts.localization_memory import SCHEMA, add_term, glossary, observe, pair_tables, text_sha
from scripts.search_official_subtitles import official_for_cues
from scripts.translate_subtitles import export, validate_source


def test_table_pairing_uses_hashes_and_allows_a_verified_subset():
    common = {f"{i:08x}": str(i) for i in range(45)}
    source = {"src-b": {"eeeeeeee": "same"}, "src-a": common}
    target = {"dst-a": dict(reversed(list(common.items())[:35])), "dst-b": {"eeeeeeee": "相同"}}
    pairs = pair_tables(source, target)
    assert pairs == {"src-b": ("dst-b", "same_label_set", 1),
                     "src-a": ("dst-a", "unique_partial_label_set", 35)}
    target["ambiguous-a"] = target["dst-a"]
    assert "src-a" not in pair_tables(source, target)


def test_glossary_uses_provenance_and_keeps_unrelated_titles_out():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    name = "Vice City"
    for zh, origin in (("机器城", "model_generated"), ("旧城", "gta_series_official"),
                       ("罪恶城", "gta6_archive")):
        add_term(db, name, zh, None, "place", origin, origin, None, None, text_sha(name), 1, True)
    add_term(db, "Family", "家庭", None, "episode", "gta6_archive", "official",
             "table-A", "00000001", text_sha("Family"), 1, True)
    assert glossary(db, "My family lives in Vice City.") == {"Vice City": "罪恶城"}
    rows = [{"cue_id": f"audio_X:{i}", "source_text": "Foster Valley is no Silicon Valley."} for i in (1, 2)]
    observe(db, rows, {"Foster Valley": "福斯特谷", name: "机器城"},
            {r["cue_id"]: "福斯特谷" for r in rows}, "test-model")
    assert glossary(db, "Foster Valley again.", audio_id="audio_Y") == {"Foster Valley": "福斯特谷"}
    assert glossary(db, "Foster Valley again.", audio_id="audio_X") == {}
    assert db.execute("select origin from term where english='Foster Valley'").fetchone() == ("model_generated",)


def test_full_official_text_needs_corroborating_distinct_cues():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    src = ["The half empty train finally pulled into the abandoned station after closing.",
           "The suspicious station worker immediately locked the green door behind the driver."]
    rows = [{"cue_id": f"audio:test:{i}", "source_text": s, "start_time": float(i)}
            for i, s in enumerate(src)]
    for i, s in enumerate(src):
        db.execute("INSERT INTO tm VALUES (?,?,?,?,?,?)", ("voice-table", str(i), "~sl:00~" + s,
                                                            "本地化译文", None, text_sha(s)))
        db.execute("INSERT INTO phrase VALUES(?,?,?,0)",
                   (s.casefold().strip("."), "voice-table", str(i)))
    assert not official_for_cues(db, rows[:1])
    assert set(official_for_cues(db, rows)) == {r["cue_id"] for r in rows}
    db.execute("INSERT INTO tm VALUES (?,?,?,?,?,?)", ("other-table", "0", src[0], "别的译法", None, "sha")
    )
    db.execute("INSERT INTO phrase VALUES (?,?,?,0)", (src[0].casefold().strip("."), "other-table", "0"))
    assert not official_for_cues(db, rows)


def test_export_keeps_original_audio_coordinates(tmp_path):
    resource = {"audio_id": "asset", "duration": 630, "transcript_status": "ready"}
    original = [{"audio_id": "asset", "cue_id": "asset:00001", "start_time": 609.122, "end_time": 610.015,
                 "source_text": "First line"}, {"audio_id": "asset", "cue_id": "asset:00002",
                 "start_time": 610.015, "end_time": 612.001, "source_text": "Second line"}]
    validate_source(resource, original)
    tr = {"asset:00002": "第二行", "asset:00001": "第一行"}
    export(tmp_path, original, tr, tr)
    import srt
    parsed = list(srt.parse((tmp_path / "zh-Hans.srt").read_text()))
    assert [(p.start.total_seconds(), p.end.total_seconds(), p.content) for p in parsed] == [
        (609.122, 610.015, "第一行"), (610.015, 612.001, "第二行")]
