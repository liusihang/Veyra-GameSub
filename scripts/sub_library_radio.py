"""Load the accepted radio editions onto their independent audio timelines."""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from scripts.translation_srt import parse_srt


def _json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _jsonl(path):
    with path.open(encoding="utf-8-sig") as file:
        return [json.loads(line) for line in file if line.strip()]


def _indexed(rows, key):
    output = {}
    for row in rows:
        if row[key] in output:
            raise ValueError(f"duplicate {key}: {row[key]}")
        output[row[key]] = row
    return output


def _group(rows, key):
    output = defaultdict(list)
    for row in rows:
        output[row[key]].append(row)
    return output


def _tsv(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file, delimiter="\t"))


def _ms(stamp):
    h, m, s, ms = map(int, stamp.replace(",", ":").split(":"))
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def _require(condition, path, reason):
    if not condition:
        raise ValueError(f"{path}: {reason}")


def _cue_ids(rows):
    return {k for row in rows for k in row["source_ids"]}


def _read_cues(path, duration, source_rows, display_map, *, bilingual=True, sha256=None):
    raw = path.read_bytes()
    _require(not sha256 or hashlib.sha256(raw).hexdigest() == sha256, path, "SHA-256 mismatch")
    cues = parse_srt(raw.decode("utf-8-sig"))
    rows = [row for row in display_map if not row.get("dropped_reason")]
    _require(len(cues) == len(rows), path, "display cue count differs from its source map")
    _require(_cue_ids(display_map) == source_rows.keys(), path, "source cue coverage differs")
    output = []
    last = 0
    for number, (cue, row) in enumerate(zip(cues, rows, strict=True), 1):
        a, b = map(_ms, cue.timecode.split(" --> "))
        _require(
            int(cue.number) == row["number"] == number
            and (a, b) == (row["start_ms"], row["end_ms"])
            and last <= a < b <= duration, path, f"invalid local time or cue number at block {number}",
        )
        speakers = {source_rows[k].get("speaker") for k in row["source_ids"]}
        _require(bool(speakers), path, f"no source IDs at block {number}")
        if bilingual:
            lines = cue.text.splitlines()
            # Stage 5 writes Chinese first. In reviewed dialogue blocks each language
            # preserves the same number of speaker turns, grouped by language.
            mid = len(lines) // 2
            _require(len(lines) >= 2 and len(lines) % 2 == 0, path, f"incomplete bilingual block {number}")
            zh, source = "\n".join(lines[:mid]), "\n".join(lines[mid:])
        else:
            source, zh = cue.text, ""
        output.append((a, b, source, zh, next(iter(speakers)) if len(speakers) == 1 else None))
        last = b
    return output


def _original_entry(root, path, duration, source_rows, *, quality, **meta):
    source = _indexed(source_rows, "cue_id")
    mapping = [
        {"number": number, "start_ms": round(row["start_time"] * 1000),
         "end_ms": round(row["end_time"] * 1000), "source_ids": [row["cue_id"]]}
        for number, row in enumerate(source_rows, 1)
    ]
    cues = _read_cues(path, duration, source, mapping, bilingual=False)
    _require(all(cue[2] == row["source_text"] for cue, row in zip(cues, source_rows, strict=True)),
             path, "corrected source SRT differs from its source index")
    return dict(meta, source=path.relative_to(root).as_posix(), quality=quality, cues=cues, duration_ms=duration)


def _accepted_entry(root, path, duration, stage0, mapping, *, map_path, quality, sha256=None, **meta):
    cues = _read_cues(path, duration, _indexed(stage0, "id"), mapping, sha256=sha256)
    return dict(meta, source=path.relative_to(root).as_posix(), source_map=map_path.relative_to(root).as_posix(),
                quality=quality, cues=cues, duration_ms=duration)


def _check_original_ids(stage0, indexed_originals, path):
    # Multi-recording task IDs are ordinal within a batch, not stable source IDs.
    # The extra workflow preserves the original cue number for its recording.
    aid = stage0[0]["audio_id"]
    originals = [
        (row["cue_id"], round(row["start_time"] * 1000), round(row["end_time"] * 1000))
        for row in indexed_originals
    ]
    actual = [
        (row.get("source_id", f"{aid}:{int(row['number']):05d}"), row["start_ms"], row["end_ms"])
        for row in stage0
    ]
    _require(actual == originals, path, f"stage0 does not match all source cues for {aid}")


def _resource_details(resource, station, category=None):
    refs = resource["refs"]
    ref = next((r for r in refs if r.get("station") == station and (not category or r["category"] == category)), refs[0])
    label = (resource.get("official_program_names") or {}).get("en") or ref.get("program") or ref.get("kind")
    return {
        "title": " · ".join(dict.fromkeys(filter(None, (station, label or category, resource["stream_id"])))),
        "category": category or ref["category"],
    }


def load_radio(root: Path):
    """Return (entries, notes) for priority, extra and four mixed-radio recordings."""
    root = root.resolve()
    outputs = root / "outputs"
    workflow = outputs / "gta6-translate"
    priority = workflow / "radio-priority-user-reviewed-2026-12-02"
    extra = outputs / "GameSub-电台补充纠错版"
    mix = outputs / "GameSub-混音电台精校版"
    short_review = outputs / "GameSub-短内容用户精校-2026-12-02"
    omni_review = outputs / "GameSub-短内容Omni修订-2026-12-02" / "已发布索引.json"
    extra_delivery = workflow / "radio-extra-delivery" / "coverage-audit.json"
    source_pack = outputs / "GameSub-source-retranscribed"
    base_cues = _group(_jsonl(source_pack / "source_cues.jsonl"), "audio_id")
    resources = _indexed(_jsonl(source_pack / "resources.jsonl"), "audio_id")
    extras = _indexed(_tsv(extra / "index.tsv"), "audio_id")
    extra_cues = _group(_jsonl(extra / "source_cues.jsonl"), "audio_id")
    mix_cues = _group(_jsonl(mix / "source_cues.jsonl"), "audio_id")
    short_index = _indexed(
        (r for r in _json(short_review / "交付索引.json") if r["task"].startswith("radio-extra-")),
        "audio_id",
    )
    omni_index = _indexed(
        (r for r in _json(omni_review) if r["task"].startswith("radio-extra-")),
        "audio_id",
    )
    entries = {}
    review_used = set()
    omni_used = set()
    batches = _group(_json(priority / "manifest.json"), "batch")
    seen_priority = set()
    for batch, final_parts in batches.items():
        stage0 = workflow / batch / "stage0"
        tracks = _indexed(_json(stage0 / "input.json")["tracks"], "audio_id")
        sources = _group(_jsonl(stage0 / "cue_map.jsonl"), "audio_id")
        map_path = priority / "final_cue_maps" / (batch + ".jsonl")
        finals = _group(_jsonl(map_path), "audio_id")
        _require({r["audio_id"] for r in final_parts} == tracks.keys() == sources.keys() == finals.keys(),
                 stage0, "priority recording IDs differ")
        for row in final_parts:
            aid = row["audio_id"]
            _require(aid not in seen_priority, priority, f"repeated recording {aid}")
            seen_priority.add(aid)
            path = priority / row["file"]
            _check_original_ids(sources[aid], base_cues[aid], path)
            _require(len(base_cues[aid]) == row["source_cues"] and not any(
                v.get("dropped_reason") for v in finals[aid]), path, "priority final must cover the whole recording")
            entries[aid] = _accepted_entry(
                root, path, tracks[aid]["duration_ms"], sources[aid], finals[aid],
                map_path=map_path, quality="radio_priority_user_reviewed", sha256=row["sha256"],
                **_resource_details(resources[aid], tracks[aid]["station"]),
            )
            _require(len(entries[aid]["cues"]) == row["final_cues"], path, "priority display cue count differs")

    delivery = _json(extra_delivery)
    _require(delivery["ok"] and delivery["recordings"] == len(extras), extra_delivery, "extra audit scope differs")
    seen_extra = set()
    for batch in delivery["batches"]:
        job = workflow / batch["batch_id"]
        stage0 = job / "stage0"
        _require(_json(job / "workflow.json")["status"] == "complete", job, "extra translation not accepted")
        tracks = _indexed(_json(stage0 / "input.json")["tracks"], "audio_id")
        sources = _group(_jsonl(stage0 / "cue_map.jsonl"), "audio_id")
        batch_map_path = root / batch["final_cue_map"]
        finals = _group(_jsonl(batch_map_path), "audio_id")
        _require(tracks.keys() == sources.keys() == finals.keys() and len(tracks) == batch["recordings"],
                 job, "extra recording IDs differ")
        final_dir = root / batch["final_directory"]
        _require(sum(not r.get("dropped_reason") for section in finals.values() for r in section)
                 == batch["final_subtitles"], job, "extra display cue count differs")
        for aid, track in tracks.items():
            _require(aid not in entries, job, f"repeated recording {aid}")
            seen_extra.add(aid)
            item = extras[aid]
            path = final_dir / aid / "final_bilingual.srt"
            _check_original_ids(sources[aid], extra_cues[aid], path)
            _require([r["cue_id"] for r in extra_cues[aid]] == [r["cue_id"] for r in base_cues[aid]],
                     path, "extra corrected source does not cover all base IDs")
            mapping, map_path, sha = finals[aid], batch_map_path, None
            quality = "radio_extra_bilingual"
            if published := omni_index.get(aid):
                _require(published["task"] == batch["batch_id"]
                         and hashlib.sha256(path.read_bytes()).hexdigest() == published["staged_sha256"],
                         omni_review, f"published revision differs for {aid}")
                quality = "radio_extra_omni_reviewed"
                omni_used.add(aid)
            if review := short_index.get(aid):
                # In revised batches, unaffected Stage 5 files are copied verbatim
                # into delivery. The review may refer to either byte-identical path.
                _require(review["task"] == batch["batch_id"]
                         and hashlib.sha256(path.read_bytes()).hexdigest() == review["baseline_sha256"],
                         short_review, f"user review baseline differs for {aid}")
                path = short_review / "字幕" / review["relative_path"]
                map_path = path.with_suffix(".编号映射.json")
                mapping = _json(map_path)
                _require(len(mapping) == review["blocks_after"], path, "user review display cue count differs")
                quality, sha = "radio_extra_user_reviewed", review["sha256"]
                review_used.add(aid)
            entries[aid] = _accepted_entry(
                root, path, track["duration_ms"], sources[aid], mapping, map_path=map_path, quality=quality, sha256=sha,
                **_resource_details(resources[aid], item["station"], item["category"]),
            )
    _require(review_used == short_index.keys(), short_review, "some extra user reviews were not applied")
    _require(omni_used == omni_index.keys(), omni_review, "some published extra reviews were not applied")
    _require(seen_extra == extras.keys(), extra_delivery, "some indexed corrected recordings lack accepted finals")

    for row in _tsv(mix / "index.tsv"):
        aid = row["audio_id"]
        _require(aid not in entries, mix, f"repeated recording {aid}")
        job = workflow / f"mixed-radio-{Path(row['srt']).stem}"
        info = _json(job / "stage0/input.json")
        duration = round(float(row["source_duration_seconds"]) * 1000)
        audio = root / row["source_audio"]
        _require(info["source_audio_id"] == aid and info["duration_ms"] == duration
                 and Path(info["audio"]) == audio and audio.is_file(), job, "mixed recording address differs")
        meta = {"title": row["title"], "category": "mixed_radio", "audio_path": row["source_audio"]}
        if _json(job / "workflow.json")["status"] == "complete":
            source = _jsonl(job / "stage0/cue_map.jsonl")
            map_path = job / "stage5/final_cue_map.jsonl"
            final_map = _jsonl(map_path)
            path = job / "stage5/final_bilingual.srt"
            _require(len(source) == int(row["final_dialogue_cues"]), job, "corrected mix cue count differs")
            _check_original_ids(source, mix_cues[aid], path)
            entries[aid] = _accepted_entry(
                root, path, duration, source, final_map, map_path=map_path, quality="mixed_radio_bilingual", **meta,
            )
        else:
            entries[aid] = _original_entry(
                root, mix / row["srt"], duration, mix_cues[aid], quality="mixed_radio_corrected_source", **meta,
            )

    cue_counts = Counter()
    for row in entries.values():
        cue_counts[row["quality"]] += len(row["cues"])
    notes = {
        "recordings_by_quality": dict(Counter(row["quality"] for row in entries.values())),
        "cues_by_quality": dict(cue_counts),
        "published_omni_extra_revisions": len(omni_used),
        "short_user_reviewed_extra_recordings": len(review_used),
        "short_user_reviewed_extra_changed_recordings": sum(r["changed"] for r in short_index.values()),
        "mix_scope": "Accepted dialogue cues in four original full mixes; music gaps and Sniper 00:00:47.500–00:01:35.000 are omitted.",
    }
    return entries, notes
