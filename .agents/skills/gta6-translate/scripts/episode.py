"""Prepare, validate and render one GameSub episode without calling a model."""

import argparse
import bisect
from collections import Counter, defaultdict
from contextlib import closing
from difflib import SequenceMatcher
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile

SKILL = Path(__file__).resolve().parents[1]
ROOT = SKILL.parents[2]
sys.path.insert(0, str(ROOT))

from scripts.localization_memory import connect, glossary, normalized
from scripts.translation_srt import Cue, load_source, parse_srt, render_srt
from scripts.translate_subtitles import metadata, translation_memory, validate_source

CFG = json.loads((SKILL / "config.json").read_text(encoding="utf-8"))
ASSETS = {key: ROOT / path for key, path in CFG["assets"].items()}
DEFAULT_OUTPUT = ROOT / CFG["output"]
ARTIFACTS = {
    0: ("source_en.txt", "cue_map.jsonl", "official_context.json", "word_times.jsonl", "input.json"),
    1: ("corrected_en.txt", "bilingual_draft.jsonl", "translation_notes.md", "asr_corrections.jsonl"),
    2: ("bilingual_polished.jsonl",),
    3: ("bilingual_verified.jsonl", "factcheck_report.md", "factcheck_changes.jsonl"),
    4: ("bilingual_draft.srt",),
    5: ("final_bilingual.srt", "segmentation_report.md", "segmentation.jsonl", "final_cue_map.jsonl"),
}
ROLE = {1: "translator", 2: "dialogue_editor", 3: "translator", 5: "subtitle_editor"}
WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
TOKEN = re.compile(r"\w+(?:['’]\w+)*|[^\w\s]", re.UNICODE)
ZH_TOKEN = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)*|[^\s]")
INLINE_GLOSS = re.compile(r"[A-Za-z][A-Za-z0-9.'’ -]*[（(][^）)\n]*[\u3400-\u9fff][^）)\n]*[）)]")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def rows(path):
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            if line.strip():
                item = json.loads(line)
                require(isinstance(item, dict), f"{path.name}:{number}: 需要 JSON 对象")
                yield item


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".writing-", delete=False) as temp:
        target = Path(temp.name)
        try:
            temp.write(text.encode("utf-8"))
            temp.close()
            target.replace(path)
        finally:
            target.unlink(missing_ok=True)


def put_json(path, data):
    put(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def put_rows(path, data):
    put(path, "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in data))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def job_path(base, audio_id):
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", audio_id), "无效的 audio_id")
    return (base.expanduser().resolve() / audio_id)


def folder(job, stage):
    return job / f"stage{stage}"


def compact_inputs(job, input_meta=None):
    if input_meta is None:
        input_meta = read_json(folder(job, 0) / "input.json")
    return input_meta.get("artifact_schema", 1) >= 4


def artifact_names(job, stage, input_meta=None):
    names = ARTIFACTS[stage]
    if stage in (1, 2, 4, 5):
        if input_meta is None:
            input_meta = read_json(folder(job, 0) / "input.json")
    if stage in (4, 5) and len(input_meta.get("tracks", ())) > 1:
        names = tuple(srt_file(stage, t["audio_id"]) for t in input_meta["tracks"]) + names[1:]
    if stage == 2:
        # Completed runs predating the polish report are still valid.
        if input_meta.get("artifact_schema", 1) >= 2 or (folder(job, 2) / "polish_report.md").exists():
            names += ("polish_report.md",)
        if compact_inputs(job, input_meta) or (folder(job, 2) / "polish_edits.jsonl").is_file():
            names += ("polish_edits.jsonl",)
    if stage in (1, 2, 4) and compact_inputs(job, input_meta):
        names += {1: ("polish_input.jsonl", "official_context_refreshed.json"),
                  2: ("polish_diff.md",), 4: ("seg_view.jsonl",)}[stage]
    return names


def srt_file(stage, audio_id=None):
    name = ARTIFACTS[stage][0]
    if audio_id is not None:
        require(re.fullmatch(r"audio_[a-z0-9_]+", audio_id), "无效的分段 audio_id")
        return f"parts/{audio_id}/{name}"
    return name


def final_srt_names(job):
    tracks = read_json(folder(job, 0) / "input.json").get("tracks", ())
    return tuple(srt_file(5, t["audio_id"]) for t in tracks) if len(tracks) > 1 else (srt_file(5),)


def source_unchanged(input_meta):
    path, expected = ((input_meta["source"], input_meta["source_sha256"]) if "source" in input_meta else
                      (input_meta["srt"], input_meta["srt_sha256"]))
    require(digest(Path(path)) == expected, "原始 SRT 或 JSONL 自提取后发生变化")


def plain(text):
    return " ".join(text.split())


def millis(seconds):
    require(isinstance(seconds, (int, float)) and math.isfinite(seconds), "无效的时间")
    return round(seconds * 1000)


def parse_ms(stamp):
    h, m, s, ms = map(int, re.split(r"[:,]", stamp))
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def timecode(start, end):
    def stamp(ms):
        return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"
    return f"{stamp(start)} --> {stamp(end)}"


def duration_from_audio(path):
    cp = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True, timeout=20,
    )
    return millis(float(cp.stdout.strip()))


def word_split_points(cue_map, qwen_path):
    """Only derive cut points from contiguous, exact lexical matches to Qwen words."""
    if not qwen_path.is_file():
        return []
    timed = []
    for sentence in read_json(qwen_path)["cues"]:
        offset = sentence["chunk_offset"]
        sentence_start = millis(sentence["start_time"])
        sentence_end = millis(sentence["end_time"])
        for word in sentence["provider_sentence"].get("words", []):
            begin, end, word_text = word.get("begin_time"), word.get("end_time"), word.get("text")
            if begin is None or end is None or not word_text:
                continue
            start, stop = max(sentence_start, millis(offset) + begin), min(sentence_end, millis(offset) + end)
            if start < stop:
                timed.append((start, stop, word_text + (word.get("punctuation") or "")))
    timed.sort(key=lambda entry: entry[0])
    starts = [x[0] for x in timed]
    result = []
    for cue in cue_map:
        start, end = cue["start_ms"], cue["end_ms"]
        lo, hi = bisect.bisect_left(starts, start - 1), bisect.bisect_left(starts, end)
        visible = [w for w in timed[lo:hi] if w[1] <= end + 1]
        full = "".join(w[2] for w in visible)
        if not visible or word_keys(full) != word_keys(cue["original_en"]):
            continue
        cursor = 0
        spans = list(WORD.finditer(full))
        for left, right in zip(visible, visible[1:]):
            cursor += len(left[2])
            # A provider token boundary inside a lexical word is never a valid cut.
            if any(m.start() < cursor < m.end() for m in spans):
                continue
            after = sum(m.end() <= cursor for m in spans)
            if 0 < after < len(spans) and start < left[1] <= right[0] < end:
                result.append({"id": cue["id"], "after_words": after,
                               "left_end_ms": left[1], "right_start_ms": right[0]})
    # Several punctuation-only provider tokens can point to one lexical cut.
    unique = {}
    for item in result:
        unique.setdefault((item["id"], item["after_words"]), item)
    return list(unique.values())


def official_context(segments, assembly=None):
    official_db = ASSETS["official_memory"]
    with closing(connect(official_db)) as db:
        terms, exact = {}, {}
        for resource, original in segments:
            names, lines = translation_memory(resource, original, {}, db)
            for en, zh in names.items():
                require(en not in terms or terms[en] == zh, f"整集的锁定译名不一致：{en}")
                terms[en] = zh
            exact.update(lines)
        series = read_json(ASSETS["series_terms"])
        provenance = [dict(zip(("en", "zh", "origin", "source", "table_id", "label_hash"), r))
                      for r in db.execute(
                          "SELECT english,zh_hans,origin,source,table_id,label_hash FROM term "
                          "WHERE accepted=1 ORDER BY origin,confidence DESC"
                      ) if terms.get(r[0]) == r[1]]
    return {"program": assembly if assembly else metadata(segments[0][0]),
            "locked_terms": terms, "term_sources": provenance,
            "locked_cues": exact, "series_terms": series, "database": str(official_db),
            "references": [str(ASSETS[n]) for n in ("localization_readme", "translation_research")]}


def write_stage0(stage, cue_map, words, source_info, context):
    # One sequence per episode (including all tracks). Only the map retains
    # the original corpus IDs, which can have gaps and repeat cue numbers.
    ids = {cue["id"]: str(i) for i, cue in enumerate(cue_map, 1)}
    require(len(ids) == len(cue_map), "整集原始字幕 ID 重复")
    cue_map = [dict(c, id=ids[c["id"]], source_id=c["id"]) for c in cue_map]
    words = [dict(w, id=ids[w["id"]]) for w in words]
    track_ranges = []
    last = object()
    for cue in cue_map:
        track = cue.get("audio_id")
        if track != last:
            track_ranges.append({"track": len(track_ranges) + 1, "start_id": cue["id"]})
            last = track
        track_ranges[-1]["end_id"] = cue["id"]
    context = dict(context, locked_cues={ids[key]: dict(hit, cue_id=ids[key])
                                        for key, hit in context["locked_cues"].items()}, track_ranges=track_ranges)
    put(stage / "source_en.txt", "".join(f"{c['id']}\t{c['original_en']}\n" for c in cue_map))
    put_rows(stage / "cue_map.jsonl", cue_map)
    put_rows(stage / "word_times.jsonl", words)
    put_json(stage / "official_context.json", context)
    put_json(stage / "input.json", {**source_info, "artifact_schema": 4})


def prepare(base, audio_id, srt=None, audio=None, duration_ms=None):
    job = job_path(base, audio_id)
    stage = folder(job, 0)
    corpus = ASSETS["corpus"]
    srt = (srt or corpus / "srt" / f"{audio_id}.srt").expanduser().resolve(strict=True)
    resource_path = corpus / "resources.jsonl"
    matches = [r for r in rows(resource_path) if r["audio_id"] == audio_id] if resource_path.is_file() else []
    require(len(matches) < 2, "原语料包含重复 audio_id")
    explicit_audio = audio is not None
    audio = audio or ASSETS["audio"] / f"{audio_id}.opus"
    audio = audio.expanduser().resolve()
    if matches:
        resource = matches[0]
        original = [r for r in rows(corpus / "source_cues.jsonl") if r["audio_id"] == audio_id]
        validate_source(resource, original)
        _, cues = load_source(srt, original)
        limit = millis(resource["duration"])
        require(duration_ms is None or duration_ms == limit, "指定时长与 GameSub 原音频坐标不一致")
        if explicit_audio:
            require(audio.is_file() and abs(duration_from_audio(audio) - limit) <= 30,
                    "指定音频与 GameSub 素材时长不符")
    else:
        cues = parse_srt(srt.read_text(encoding="utf-8-sig"))
        resource = {"audio_id": audio_id}
        require(audio.is_file() or duration_ms is not None, "独立 SRT 需要 --audio 或确证的 --duration-ms")
        if audio.is_file():
            limit = duration_from_audio(audio)
            require(duration_ms is None or abs(limit - duration_ms) <= 1, "指定时长与音频不一致")
        else:
            limit = duration_ms
        original = []
        for cue in cues:
            a, b = map(parse_ms, cue.timecode.split(" --> "))
            original.append({"cue_id": f"{audio_id}:{int(cue.number):05}", "audio_id": audio_id,
                             "start_time": a / 1000, "end_time": b / 1000, "source_text": plain(cue.text)})
    require(limit > 0 and cues, "没有音频时长或字幕")
    source_info = {"audio_id": audio_id, "srt": str(srt), "srt_sha256": digest(srt),
                   "audio": str(audio) if audio.is_file() else None, "duration_ms": limit}
    if (stage / "input.json").exists():
        stored = read_json(stage / "input.json")
        require({key: stored.get(key) for key in source_info} == source_info,
                "本集工作目录对应的原稿或音频已经变更")
        require(all((stage / p).is_file() for p in ARTIFACTS[0]), "Stage 0 文件缺失")
        return job
    cue_map, previous_end = [], 0
    for cue, row in zip(cues, original, strict=True):
        start, end = map(parse_ms, cue.timecode.split(" --> "))
        require(previous_end <= start < end <= limit, f"原 SRT 非递增或超出音频：{cue.number}")
        previous_end = end
        cue_map.append({"id": row["cue_id"], "number": cue.number, "timecode": cue.timecode,
                        "start_ms": start, "end_ms": end, "original_en": plain(cue.text),
                        "speaker": row.get("speaker")})
    # Independent SRTs may not refer to the local Qwen episode even when names look similar.
    qwen_path = ASSETS["qwen"] / f"{audio_id}.json"
    words = word_split_points(cue_map, qwen_path) if matches else []
    write_stage0(stage, cue_map, words, source_info, official_context([(resource, original)]))
    return job


def clean_text(value):
    return (isinstance(value, str) and value == value.strip() and bool(value)
            and all(line.strip() and " --> " not in line for line in value.split("\n"))
            and not any(c in value for c in ("\r", "\0", "\t")))


def note_text(value):
    return isinstance(value, str) and bool(value.strip()) and "\0" not in value


def bilingual(path, cue_map):
    result = list(rows(path))
    require([r.get("id") for r in result] == [c["id"] for c in cue_map],
            f"{path.name} 的 ID 缺失、重复或顺序错误")
    for item in result:
        require(set(item) == {"id", "en", "zh"} and all(clean_text(item.get(k)) for k in ("en", "zh")),
                f"无效的中英文文本：{item.get('id')}")
    return result


def check_report(path):
    require(bool(path.read_text(encoding="utf-8").strip()), f"{path.name} 不能为空")


def locked_cues(job, stage_rows):
    context = read_json(folder(job, 0) / "official_context.json")
    locks = context["locked_cues"]
    approved = context.get("approved_cues", {})
    decisions = non_dialogue(job)
    for row in stage_rows:
        if row["id"] in approved:
            require(row == approved[row["id"]], f"用户定稿的双语字幕被修改：{row['id']}")
            continue
        if row["id"] in locks:
            zh = plain(row["zh"])
            if decisions.get(row["id"], {}).get("action") == "keep":
                zh = zh.strip("♪ ")
            require(zh == plain(locks[row["id"]]["text"]), f"锁定的官方整句被修改：{row['id']}")


def corrected_text(draft):
    return "".join(f"{r['id']}\t{plain(r['en'])}\n" for r in draft)


def non_dialogue(job):
    if not compact_inputs(job):
        return {}
    return {r["id"]: r for r in rows(folder(job, 1) / "asr_corrections.jsonl") if r.get("status") == "non_dialogue"}


def polish_view(job, draft, cue_map):
    context = read_json(folder(job, 0) / "official_context.json")
    locked = context["locked_cues"].keys() | context.get("approved_cues", {}).keys()
    decisions = non_dialogue(job)
    last = object()
    track = 0
    for row, cue in zip(draft, cue_map, strict=True):
        if cue.get("audio_id") != last:
            last = cue.get("audio_id")
            track += 1
        decision = decisions.get(row["id"], {})
        if decision.get("action") != "drop":
            yield dict(row, track=track, **({"fixed": True} if decision or row["id"] in locked else {}))


def new_official_terms(job, draft, cue_map):
    context = read_json(folder(job, 0) / "official_context.json")
    by_audio, found = defaultdict(list), {}
    base_audio = read_json(folder(job, 0) / "input.json")["audio_id"]
    program = context.get("program") or {}
    title = (program.get("official_titles") or {}).get("en")
    decisions = non_dialogue(job)
    for row, cue in zip(draft, cue_map, strict=True):
        if (row["id"] not in decisions and row["id"] not in context["locked_cues"]
                and row["id"] not in context.get("approved_cues", {})):
            by_audio[cue.get("audio_id", base_audio)].append((row["id"], " " + normalized(row["en"]) + " "))
    known = {normalized(en) for en in context["locked_terms"]}
    with closing(connect(ASSETS["official_memory"])) as db:
        for audio_id, subtitles in by_audio.items():
            corrected = "\n".join(text for _, text in subtitles)
            for en, zh in glossary(db, corrected, audio_id, title).items():
                needle = normalized(en)
                if needle not in known:
                    ids = [id_ for id_, text in subtitles if f" {needle} " in text]
                    if ids:
                        found.setdefault((en, zh), []).extend(ids)
    return {"newly_matched_terms": [{"en": en, "zh": zh, "ids": ids} for (en, zh), ids in found.items()]}


def polished_rows(job, cue_map):
    draft = bilingual(folder(job, 1) / "bilingual_draft.jsonl", cue_map)
    known = {row["id"]: row["zh"] for row in draft}
    compact = compact_inputs(job)
    editable = ({r["id"] for r in polish_view(job, draft, cue_map) if not r.get("fixed")}
                if compact else known)
    edits = {}
    for edit in rows(folder(job, 2) / "polish_edits.jsonl"):
        id_ = edit.get("id")
        require(set(edit) == {"id", "zh"} and isinstance(id_, str) and id_ in editable
                and id_ not in edits and clean_text(edit.get("zh")),
                f"润色改动的 ID 或中文无效、重复或该行已锁定：{id_}")
        if compact:
            require(not any(edit["zh"].count(c) > known[id_].count(c) for c in "；;")
                    and not (Counter(INLINE_GLOSS.findall(edit["zh"])) - Counter(INLINE_GLOSS.findall(known[id_]))),
                    f"润色新增分号或正文括注：{id_}")
        edits[id_] = edit["zh"]
    return [dict(row, zh=edits.get(row["id"], row["zh"])) for row in draft]


def review_scope(job, draft, polished):
    terms = read_json(folder(job, 1) / "official_context_refreshed.json")["newly_matched_terms"]
    terms_by_id = defaultdict(dict)
    for hit in terms:
        for id_ in hit["ids"]:
            terms_by_id[id_][hit["en"]] = hit["zh"]
    changed = {a["id"] for a, b in zip(draft, polished, strict=True) if a["zh"] != b["zh"]}
    return changed | terms_by_id.keys(), terms_by_id


def polish_diff(job, draft, polished, cue_map):
    review, terms = review_scope(job, draft, polished)
    tagged = list(polish_view(job, draft, cue_map))
    current = {row["id"]: row["zh"] for row in polished}
    include = set()
    for i, row in enumerate(tagged):
        if row["id"] in review:
            include.update(j for j in range(max(0, i - 2), min(len(tagged), i + 3))
                           if tagged[j]["track"] == row["track"])
    lines = ["# 润色后待审条目", "", "只有含 `polished_zh` 或 `official` 的行需要审校；其余是同段上下文。", ""]
    lines.append("```jsonl")
    for j in sorted(include):
        row = dict(tagged[j])
        id_ = row["id"]
        if current[id_] != row["zh"]:
            row["polished_zh"] = current[id_]
        if id_ in terms:
            row["official"] = terms[id_]
        lines.append(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
    lines.extend(["```", ""])
    return "\n".join(lines)


def verified_rows(job, cue_map):
    draft = bilingual(folder(job, 1) / "bilingual_draft.jsonl", cue_map)
    polished = bilingual(folder(job, 2) / "bilingual_polished.jsonl", cue_map)
    scope, _ = review_scope(job, draft, polished)
    before = {row["id"]: row["zh"] for row in polished}
    changes = list(rows(folder(job, 3) / "factcheck_changes.jsonl"))
    require(all(isinstance(r.get("id"), str) and r["id"] in scope and clean_text(r.get("after")) for r in changes),
            "事实核查改动超出待审范围，或修正文本无效")
    edits = {r["id"]: r["after"] for r in changes}
    reconcile(changes, before, {**before, **edits}, "factcheck")
    return [dict(row, zh=edits.get(row["id"], row["zh"])) for row in polished]


def reconcile(log, before, after, kind):
    seen, touched = set(), set()
    require(all(r.get("id") in before for r in log), "修改记录引用了未知字幕 ID")
    for r in log:
        key = r["id"]
        category = r.get("status") if kind == "asr" else r.get("type")
        allowed = {"corrected", "uncertain", "non_dialogue"} if kind == "asr" else {
            "meaning", "omission", "addition", "name", "wordplay", "negation", "number", "fact",
        }
        require(category in allowed, f"无效的 {kind} 修改类型：{key}")
        unique = (key, category) if kind == "asr" else key
        require(unique not in seen and note_text(r.get("reason")), f"重复或没有理由的 {kind} 记录：{key}")
        seen.add(unique)
        if category == "non_dialogue":
            require((r.get("kind"), r.get("action")) in {("lyric", "keep"), ("lyric", "drop"), ("hallucination", "drop")}
                    and isinstance(r.get("sources"), list) and r["sources"] and all(note_text(s) for s in r["sources"]),
                    f"非对白处理缺少合法分类、决定或证据：{key}")
        elif category != "uncertain":
            require(r.get("before") == before[key] and r.get("after") == after[key] and before[key] != after[key],
                    f"{kind} 修改与实际差异不符：{key}")
            if kind == "asr":
                require(isinstance(r.get("sources"), list) and r["sources"] and
                        all(note_text(e) for e in r["sources"]), f"ASR 修正缺少证据：{key}")
            touched.add(key)
    require(touched == {key for key in before if before[key] != after[key]}, f"{kind} 记录没有覆盖全部实际修改")


def draft_srt(job, cue_map, multi):
    verified = bilingual(folder(job, 3) / "bilingual_verified.jsonl", cue_map)
    decisions = non_dialogue(job)
    groups = {}
    for cue, row in zip(cue_map, verified, strict=True):
        name = srt_file(4, cue["audio_id"] if multi else None)
        group = groups.setdefault(name, [])
        if decisions.get(cue["id"], {}).get("action") != "drop":
            group.append(Cue(cue["number"], cue["timecode"], f"{row['zh']}\n{row['en']}"))
    return {name: render_srt(cues, [c.text for c in cues]) for name, cues in groups.items()}


def word_keys(s):
    return [m.casefold().replace("’", "'") for m in WORD.findall(s)]


def zh_tokens(s):
    return ZH_TOKEN.findall(s)


def word_points(job):
    return {(r["id"], r["after_words"]): (r["left_end_ms"], r["right_start_ms"])
            for r in rows(folder(job, 0) / "word_times.jsonl")}


def word_anchors(cue, en, points, local):
    source, corrected = word_keys(cue["original_en"]), word_keys(en)
    if source == corrected:
        blocks = [(0, 0, len(source))]
    elif local:
        blocks = SequenceMatcher(None, source, corrected, autojunk=False).get_matching_blocks()
    else:
        blocks = []
    # A cut is valid only *inside* an unchanged block, with both neighboring
    # words preserved. The time is carried over; nothing is interpolated.
    return {b + offset: (*pt, f"qwen:{cue['id']}:{a + offset}")
            for a, b, length in blocks for offset in range(1, length)
            if (pt := points.get((cue["id"], a + offset))) is not None}


def segmentation_view(job, cue_map):
    verified = bilingual(folder(job, 3) / "bilingual_verified.jsonl", cue_map)
    decisions, points = non_dialogue(job), word_points(job)
    approved = read_json(folder(job, 0) / "official_context.json").get("approved_cues", {})
    last, track, prev_end = object(), 0, None
    for cue, row in zip(cue_map, verified, strict=True):
        audio = cue.get("audio_id")
        if audio != last:
            last, track, prev_end = audio, track + 1, None
        decision = decisions.get(row["id"], {})
        if decision.get("action") == "drop":
            continue
        fixed = decision or row["id"] in approved
        cuts = [] if fixed else sorted(word_anchors(cue, row["en"], points, True))
        start, end = cue["start_ms"], cue["end_ms"]
        item = dict(row, track=track, start_ms=start, end_ms=end,
                    gap_prev_ms=None if prev_end is None else start - prev_end, cuts_after_words=cuts)
        if cue.get("speaker") is not None:
            item["speaker"] = cue["speaker"]
        if fixed:
            item["fixed"] = True
        yield item
        prev_end = end


def layout(job, cue_map, multi):
    """Apply sparse layout groups. Timecode numbers never come from a Worker."""
    verified = bilingual(folder(job, 3) / "bilingual_verified.jsonl", cue_map)
    decisions, points = non_dialogue(job), word_points(job)
    approved = read_json(folder(job, 0) / "official_context.json").get("approved_cues", {})
    source_positions = {c["id"]: i for i, c in enumerate(cue_map)}
    rendered = {srt_file(5, c["audio_id"] if multi else None): [] for c in cue_map}
    dropped, active = [], []
    for cue, row in zip(cue_map, verified, strict=True):
        if (decision := decisions.get(cue["id"], {})).get("action") == "drop":
            item = {"source_ids": [cue["id"]], "dropped_reason": decision["reason"], "kind": decision["kind"],
                    "start_ms": cue["start_ms"], "end_ms": cue["end_ms"]}
            if multi:
                item["audio_id"] = cue["audio_id"]
            dropped.append(item)
        else:
            active.append((cue, row))
    cue_map = [c for c, _ in active]
    verified = [r for _, r in active]
    by_id = {c["id"]: i for i, c in enumerate(cue_map)}
    local = compact_inputs(job)
    edits, used = {}, set()
    for row in rows(folder(job, 5) / "segmentation.jsonl"):
        ids, parts = row.get("source_ids"), row.get("parts")
        require(isinstance(ids, list) and ids and all(isinstance(x, str) and x in by_id for x in ids),
                "切分方案中的原字幕 ID 无效")
        loc = [by_id[x] for x in ids]
        require(loc == list(range(loc[0], loc[0] + len(loc))) and not used.intersection(ids),
                f"切分方案不是彼此独立的连续区间：{ids}")
        require(not set(ids).intersection(decisions) and not set(ids).intersection(approved) and
                [source_positions[i] for i in ids] == list(range(source_positions[ids[0]], source_positions[ids[0]] + len(ids))),
                f"不可调整用户定稿、已锁定的歌词或跨过已省略的条目：{ids}")
        if multi:
            require(len({cue_map[n]["audio_id"] for n in loc}) == 1, f"不能跨音频分段调整切分：{ids}")
        require(isinstance(parts, list) and parts and note_text(row.get("reason"))
                and all(isinstance(p, dict) and set(p) == {"en", "zh"} and
                        all(clean_text(p[k]) for k in ("en", "zh")) for p in parts),
                f"切分方案缺少双语文本或理由：{ids}")
        used.update(ids)
        edits[loc[0]] = (len(ids), parts)

    mapping = []
    i = 0
    while i < len(cue_map):
        length, parts = edits.get(i, (1, [{k: verified[i][k] for k in ("en", "zh")}]))
        cues = cue_map[i:i+length]
        audio_id = cues[0]["audio_id"] if multi else None
        output = rendered.setdefault(srt_file(5, audio_id), [])
        original = verified[i:i+length]
        english = lambda seq: [t for r in seq for t in TOKEN.findall(r["en"])]
        chinese = lambda seq: [t for r in seq for t in zh_tokens(r["zh"])]
        require(english(parts) == english(original) and chinese(parts) == chinese(original),
                f"切分改变了英文或中文内容：{cues[0]['id']}")
        en_offset = zh_offset = 0
        anchors, cue_edges, prefixes = {}, {}, [0]
        for j, (cue, row) in enumerate(zip(cues, original, strict=True)):
            after = word_keys(row["en"])
            anchors.update({en_offset + k: pt for k, pt in word_anchors(cue, row["en"], points, local).items()})
            en_offset += len(after)
            zh_offset += len(zh_tokens(row["zh"]))
            prefixes.append(en_offset)
            if j + 1 < len(cues):
                cue_edges[en_offset] = (cue["end_ms"], cues[j+1]["start_ms"], zh_offset,
                                        f"original:{cue['id']}")
        start, start_basis = cues[0]["start_ms"], "original"
        en_offset = zh_offset = 0
        for j, part in enumerate(parts):
            first_word = en_offset
            en_offset += len(word_keys(part["en"]))
            zh_offset += len(zh_tokens(part["zh"]))
            if len(parts) > 1 or len(cues) > 1:
                require(en_offset > first_word, f"跨条目切分缺少可定位的原语词：{cues[0]['id']}")
            for left, right, boundary in zip(cues[:-1], cues[1:], prefixes[1:-1], strict=True):
                if first_word < boundary < en_offset:
                    a, b = left["speaker"], right["speaker"]
                    require(not any("+" in str(s) for s in (a, b)) and (a is None or b is None or a == b),
                            f"不允许合并不同说话人的字幕：{left['id']}")
            if j == len(parts) - 1:
                end, next_start, basis = cues[-1]["end_ms"], None, "original"
            elif en_offset in cue_edges:
                end, next_start, expected_zh, basis = cue_edges[en_offset]
                require(zh_offset == expected_zh, f"沿原时间切点但中英不对应：{cues[0]['id']}")
            else:
                require(en_offset in anchors, f"没有可核实的切点：{cues[0]['id']} 的第 {en_offset} 个词")
                end, next_start, basis = anchors[en_offset]
            require(start < end, f"切分得到零长或倒序时间：{cues[0]['id']}")
            used_ids = [c["id"] for c in cues if c["start_ms"] < end and c["end_ms"] > start]
            number = str(len(output) + 1)
            output.append(Cue(number, timecode(start, end), f"{part['zh']}\n{part['en']}"))
            item = {"number": int(number), "source_ids": used_ids, "start_ms": start, "end_ms": end,
                    "start_basis": start_basis, "end_basis": basis}
            if multi:
                item["audio_id"] = audio_id
            mapping.append(item)
            start, start_basis = next_start, basis
        i += length
    return {name: render_srt(cues, [c.text for c in cues]) for name, cues in rendered.items()}, mapping + dropped


def validate(job, stage):
    root0 = folder(job, 0)
    cue_map = list(rows(root0 / "cue_map.jsonl"))
    input_meta = read_json(root0 / "input.json")
    multi = len(input_meta.get("tracks", ())) > 1
    dest = folder(job, stage)
    names = artifact_names(job, stage, input_meta)
    for name in names:
        require((dest / name).is_file(), f"Stage {stage} 缺少 {name}")
    if stage == 0:
        source_unchanged(input_meta)
        if input_meta.get("artifact_schema", 1) >= 3:
            ids = [c["id"] for c in cue_map]
            require(ids == list(map(str, range(1, len(cue_map) + 1)))
                    and len({c["source_id"] for c in cue_map}) == len(cue_map), "字幕 ID 映射不唯一或不连续")
            require((dest / "source_en.txt").read_text(encoding="utf-8") ==
                    "".join(f"{c['id']}\t{c['original_en']}\n" for c in cue_map), "纯文本与原字幕映射不一致")
    if stage == 1:
        draft = bilingual(dest / "bilingual_draft.jsonl", cue_map)
        require((dest / "corrected_en.txt").read_text(encoding="utf-8") == corrected_text(draft),
                "校准英文全文与对照稿不一致；使用 corrected 子命令生成")
        log = list(rows(dest / "asr_corrections.jsonl"))
        from_correction_pack = "corrected_source" in read_json(root0 / "official_context.json")
        if from_correction_pack:
            require(not any(r.get("status") == "non_dialogue" for r in log), "Omni 纠错稿保留所有原条目")
        decisions = non_dialogue(job)
        kept = {id_ for id_, item in decisions.items() if item.get("action") == "keep"}
        require(all(all(r[k].startswith("♪") and r[k].endswith("♪") and r[k].strip("♪ ")
                        for k in ("en", "zh")) for r in draft if r["id"] in kept),
                "保留的歌词必须为双语标注 ♪")
        source = {c["id"]: c["original_en"] for c in cue_map}
        updated = {r["id"]: r["en"] for r in draft}
        if not from_correction_pack:
            updated = {id_: plain(en).strip("♪ ") if id_ in kept else plain(en) for id_, en in updated.items()}
        reconcile(log, source, updated, "asr")
        if compact_inputs(job, input_meta):
            require(list(rows(dest / "polish_input.jsonl")) == list(polish_view(job, draft, cue_map)),
                    "润色输入与初译稿或非对白决定不一致")
        check_report(dest / "translation_notes.md")
        locked_cues(job, draft)
    if stage in (2, 3):
        previous_name = "bilingual_draft.jsonl" if stage == 2 else "bilingual_polished.jsonl"
        previous = bilingual(folder(job, stage-1) / previous_name, cue_map)
        updated = bilingual(dest / ARTIFACTS[stage][0], cue_map)
        require([r["en"] for r in previous] == [r["en"] for r in updated], "润色或事实核查改动了原语")
        locked_cues(job, updated)
        if stage == 2 and "polish_report.md" in names:
            check_report(dest / "polish_report.md")
        if stage == 2 and "polish_edits.jsonl" in names:
            require(updated == polished_rows(job, cue_map), "润色稿与改动清单不一致")
        if stage == 2 and compact_inputs(job, input_meta):
            require((dest / "polish_diff.md").read_text(encoding="utf-8") == polish_diff(job, previous, updated, cue_map),
                    "待审差异与润色稿不一致")
        if stage == 3:
            check_report(dest / "factcheck_report.md")
            reconcile(list(rows(dest / "factcheck_changes.jsonl")),
                      {r["id"]: r["zh"] for r in previous}, {r["id"]: r["zh"] for r in updated}, "factcheck")
            if compact_inputs(job, input_meta):
                require(updated == verified_rows(job, cue_map), "最终核查稿与事实核查补丁不一致")
    if stage == 4:
        for name, text in draft_srt(job, cue_map, multi).items():
            require((dest / name).read_text(encoding="utf-8") == text, "映射版没有使用原时间行或核查文本")
        if compact_inputs(job, input_meta):
            require(list(rows(dest / "seg_view.jsonl")) == list(segmentation_view(job, cue_map)), "切分视图与待映射字幕不一致")
    if stage == 5:
        check_report(dest / "segmentation_report.md")
        final, mapping = layout(job, cue_map, multi)
        for aid, evidence in read_json(root0 / "official_context.json").get("approved_tracks", {}).items():
            name = srt_file(5, aid if multi else None)
            require(name in final and hashlib.sha256(final[name].encode("utf-8")).hexdigest() == evidence["sha256"],
                    f"最终 SRT 未逐字节保留用户定稿：{aid}")
        require(list(rows(dest / "final_cue_map.jsonl")) == mapping, "最终字幕来源映射不符")
        require({id_ for r in mapping for id_ in r["source_ids"]} == {c["id"] for c in cue_map}, "有原字幕未被覆盖")
        limits = ({srt_file(5, t["audio_id"]): t["duration_ms"] for t in input_meta["tracks"]}
                  if multi else {srt_file(5): input_meta["duration_ms"]})
        require(final.keys() == limits.keys(), "最终字幕没有覆盖全部音频分段")
        for name, text in final.items():
            require((dest / name).read_text(encoding="utf-8") == text, "最终 SRT 不等于经核查的切分")
            previous_end = 0
            for cue in parse_srt(text) if text else []:
                start, end = map(parse_ms, cue.timecode.split(" --> "))
                require(previous_end <= start < end <= limits[name], "最终 SRT 重叠或超出音频")
                previous_end = end
    return {name: digest(dest / name) for name in names}


def restore_approved_cues(job, cue_map):
    context = read_json(folder(job, 0) / "official_context.json")
    if not (approved := context.get("approved_cues")):
        return
    stage = folder(job, 1)
    draft_path, log_path = stage / "bilingual_draft.jsonl", stage / "asr_corrections.jsonl"
    received = list(rows(draft_path))
    all_ids = [c["id"] for c in cue_map]
    actual_ids = [r.get("id") for r in received]
    log = list(rows(log_path))
    trusted = [
        {"id": c["id"], "status": "corrected", "before": c["original_en"], "after": approved[c["id"]]["en"],
         "reason": "沿用用户定稿里的英文听写及排版。",
         "sources": [context["approved_tracks"][c["audio_id"]]["source"]]}
        for c in cue_map if c["id"] in approved and c["original_en"] != approved[c["id"]]["en"]
    ]
    require(len(approved) == sum(id_ in approved for id_ in all_ids), "用户定稿引用未知字幕 ID")
    if actual_ids == all_ids:
        require(all(r == approved[r["id"]] for r in received if r["id"] in approved)
                and [r for r in log if r.get("id") in approved] in ([], trusted), "用户定稿的文字或听写记录被改动")
    else:
        require(actual_ids == [id_ for id_ in all_ids if id_ not in approved]
                and all(r.get("id") not in approved for r in log), "待译字幕缺失、重复、乱序或改动了用户定稿")
    by_id = {r["id"]: r for r in received}
    by_id.update(approved)
    put_rows(draft_path, (by_id[id_] for id_ in all_ids))
    put_rows(log_path, [r for r in log if r.get("id") not in approved] + trusted)


def local_action(job, action):
    cue_map = list(rows(folder(job, 0) / "cue_map.jsonl"))
    input_meta = read_json(folder(job, 0) / "input.json")
    multi = len(input_meta.get("tracks", ())) > 1
    compact = compact_inputs(job, input_meta)
    if action == "corrected":
        dest = folder(job, 1)
        restore_approved_cues(job, cue_map)
        draft = bilingual(dest / "bilingual_draft.jsonl", cue_map)
        put(dest / "corrected_en.txt", corrected_text(draft))
        if compact:
            put_rows(dest / "polish_input.jsonl", polish_view(job, draft, cue_map))
            put_json(dest / "official_context_refreshed.json", new_official_terms(job, draft, cue_map))
    elif action == "polish":
        dest = folder(job, 2)
        polished = polished_rows(job, cue_map)
        put_rows(dest / "bilingual_polished.jsonl", polished)
        if compact:
            draft = bilingual(folder(job, 1) / "bilingual_draft.jsonl", cue_map)
            put(dest / "polish_diff.md", polish_diff(job, draft, polished, cue_map))
    elif action == "verified":
        put_rows(folder(job, 3) / "bilingual_verified.jsonl", verified_rows(job, cue_map))
    elif action == "map":
        for name, text in draft_srt(job, cue_map, multi).items():
            put(folder(job, 4) / name, text)
        if compact:
            put_rows(folder(job, 4) / "seg_view.jsonl", segmentation_view(job, cue_map))
    elif action == "render":
        final, mapping = layout(job, cue_map, multi)
        dest = folder(job, 5)
        for name, text in final.items():
            put(dest / name, text)
        put_rows(dest / "final_cue_map.jsonl", mapping)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    command = cli.add_subparsers(dest="command", required=True)
    prep = command.add_parser("prepare")
    prep.add_argument("audio_id")
    prep.add_argument("--srt", type=Path)
    prep.add_argument("--audio", type=Path)
    prep.add_argument("--duration-ms", type=int)
    prep.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    for name in ("corrected", "map", "render", "finish", "validate"):
        sub = command.add_parser(name)
        sub.add_argument("job", type=Path)
        if name == "validate":
            sub.add_argument("stage", type=int, choices=ARTIFACTS)
    args = cli.parse_args()
    try:
        if args.command == "prepare":
            if args.srt:
                print(prepare(args.output, args.audio_id, args.srt, args.audio, args.duration_ms))
            else:
                from batch import prepare_job, resolve_requests
                require(not (args.audio or args.duration_ms), "自定义音频和时长需同时指定 --srt")
                for item in resolve_requests([args.audio_id]):
                    print(prepare_job(args.output, *item))
        elif args.command == "validate":
            print(json.dumps(validate(args.job, args.stage), ensure_ascii=False))
        elif args.command == "finish":
            local_action(args.job, "render")
            validate(args.job, 5)
            print(json.dumps({"validated": True, "files": [str(folder(args.job, 5) / name)
                                                         for name in final_srt_names(args.job)]}, ensure_ascii=False))
        else:
            local_action(args.job, args.command)
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        cli.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
