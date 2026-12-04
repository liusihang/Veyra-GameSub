"""Prepare GameSub translation jobs from the Omni-corrected source release."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import re
from urllib.parse import quote, unquote, urlsplit

from episode import (
    ARTIFACTS, ASSETS, DEFAULT_OUTPUT, digest, folder, job_path, load_source, millis, official_context,
    parse_ms, put, read_json, require, rows, source_unchanged, validate, validate_source, word_split_points,
    write_stage0,
)


CATEGORIES = {"播客": "podcast", "电台谈话": "talk", "新闻": "news", "广告": "advert"}
CHECKBOX = re.compile(r"- \[([ xX])\]\s+\[(.*)\]\(([^()]*)\) — (\d+) 条字幕(.*)")
UNIT_ID = re.compile(r"[0-9]{3}")
AUDIO_ID = re.compile(r"audio_[0-9a-f]+_[0-9a-f]+_[0-9a-f]+")


@dataclass
class Entry:
    category: str
    label: str
    path: Path
    count: int


def release_entries(corpus):
    entries = {}
    with (corpus / "index.tsv").open(encoding="utf-8-sig", newline="") as stream:
        for item in csv.DictReader(stream, delimiter="\t"):
            unit = item["unit_id"]
            rel = f"按单元/{unit}.jsonl"
            require(UNIT_ID.fullmatch(unit) and item["file"] == rel and unit not in entries,
                    f"纠错包单元索引无效：{unit}")
            entries[unit] = (Entry(item["category"], item["title"], corpus / rel, int(item["cues"])),
                             json.loads(item["missing_parts"]))
    return entries


def refresh_checklist(manifest, corpus):
    release = release_entries(corpus)
    checked = set()
    if manifest.exists():
        for line in manifest.read_text(encoding="utf-8-sig").splitlines():
            m = CHECKBOX.fullmatch(line)
            if m and m[1].lower() == "x":
                checked.add((manifest.parent / unquote(m[3])).resolve())
    ready = [e for e, gaps in release.values() if not gaps]
    deferred = [(e, gaps) for e, gaps in release.values() if gaps]
    gaps_note = f"；另有 {len(deferred)} 集缺段，列在末尾" if deferred else ""
    lines = [
        "# GameSub 待翻译文件清单", "",
        f"原文以 Omni 纠错包为准。**{len(ready)} 个可翻译单元、{sum(e.count for e in ready):,} 条字幕{gaps_note}。**", "",
        "- 每个主链接是纠错包的整集或独立录音 JSONL；翻译使用 `source_text` 和稳定的 `cue_id`。新闻、广告可直接打开同一条目的 SRT。",
        "- 多段节目的各段时间轴独立；包内已确认的改动已纳入正文。"
        " [待回听记录](GameSub-纠错最终版/待回听.jsonl) 和"
        " [未完整复核单元](GameSub-纠错最终版/未完整复核单元.json) 单独保留。", "",
    ]

    def link(path):
        return quote(str(path.relative_to(manifest.parent)), safe="/")

    def line_for(e, label, suffix=""):
        return f"- [{'x' if e.path in checked else ' '}] [{label}]({link(e.path)}) — {e.count} 条字幕{suffix}"

    for label, category in CATEGORIES.items():
        items = [e for e in ready if e.category == category]
        lines.extend([f"## {label}｜{len(items)} {'集' if category in {'podcast', 'talk'} else '条'}", ""])
        for n, e in enumerate(items, 1):
            if category in {"news", "advert"}:
                unit_rows = rows(e.path)
                with closing(unit_rows):
                    header, first = next(unit_rows), next(unit_rows)
                snippet = first["source_text"].replace("[", "［").replace("]", "］")
                preview = snippet if len(snippet) <= 56 else snippet[:55].rstrip() + "…"
                aid = header["parts"][0]["aid"]
                lines.append(line_for(e, f"{label} {n:03} · {preview}",
                                      f" · [SRT]({link(corpus / 'srt' / (aid + '.srt'))}) · `{aid}`"))
            else:
                lines.append(line_for(e, e.label))
        lines.append("")
    if deferred:
        lines.extend([f"## 暂缓｜{len(deferred)} 集缺段", ""])
        lines.extend(line_for(e, e.label, " · 缺第 " + "、".join(map(str, gaps)) + " 段") for e, gaps in deferred)
    put(manifest, "\n".join(lines) + "\n")


def read_checklist(manifest):
    entries, skipped = [], Counter()
    section = None
    for n, line in enumerate(manifest.read_text(encoding="utf-8-sig").splitlines(), 1):
        if line.startswith("## "):
            section = line[3:].split("｜", 1)[0]
        if not line.startswith("- ["):
            continue
        found = CHECKBOX.fullmatch(line)
        require(found, f"第 {n} 行不是有效的清单条目")
        checked, label, href, count, _ = found.groups()
        if section == "暂缓":
            skipped["deferred"] += 1
            continue
        require(section in CATEGORIES, f"第 {n} 行没有受支持的栏目")
        if checked.lower() == "x":
            skipped["checked"] += 1
            continue
        url = urlsplit(href)
        require(not (url.scheme or url.netloc or url.query or url.fragment), f"第 {n} 行必须是本地相对链接")
        rel = Path(unquote(url.path))
        source = (manifest.parent / rel).resolve()
        require(not rel.is_absolute() and source.is_relative_to(manifest.parent) and source.is_file(),
                f"第 {n} 行链接缺失或超出清单目录：{rel}")
        entries.append(Entry(CATEGORIES[section], label, source, int(count)))
    return entries, skipped


def load_indexes(corpus):
    resources = {}
    for row in rows(ASSETS["retranscribed_corpus"] / "resources.jsonl"):
        key = row["audio_id"]
        require(key not in resources, f"录音元数据重复：{key}")
        resources[key] = row
    cues, ids = defaultdict(list), set()
    for row in rows(corpus / "source_cues.jsonl"):
        key = row["cue_id"]
        require(key not in ids, f"纠错字幕索引重复：{key}")
        ids.add(key)
        cues[row["audio_id"]].append(row)
    return resources, cues


def resolve_entry(entry, corpus, indexes):
    unit_id = entry.path.stem
    require(UNIT_ID.fullmatch(unit_id) and entry.path == corpus / "按单元" / f"{unit_id}.jsonl",
            "清单必须指向纠错包的单元 JSONL")
    records = list(rows(entry.path))
    require(records and records[0].get("type") == "unit", "纠错 JSONL 缺少 unit 行")
    unit = records[0]
    require(unit["unit_id"] == unit_id and unit["category"] == entry.category and not unit["missing_parts"],
            "单元编号或栏目不符，或节目仍有缺段")
    audio_ids = [p["aid"] for p in unit["parts"]]
    require(audio_ids and len(audio_ids) == len(set(audio_ids)), "单元录音为空或重复")
    next_part = 1
    for p in unit["parts"]:
        span = p.get("parts_covered", [p["part"]])
        require(p["part"] == next_part and span and span == list(range(next_part, next_part + len(span))),
                "单元分段顺序有误")
        next_part += len(span)
    require(entry.category in ("talk", "podcast") or len(audio_ids) == 1, "新闻或广告应只有一份录音")

    resources, index = indexes
    tracks, cue_map, materials, expected_rows = [], [], [], []
    for i, aid in enumerate(audio_ids, 1):
        require(AUDIO_ID.fullmatch(aid) and aid in resources and aid in index, f"缺少录音信息或纠错字幕：{aid}")
        resource, original = resources[aid], index[aid]
        require(entry.category in resource["categories"] and all(r["unit_id"] == unit_id for r in original),
                f"录音与单元不符：{aid}")
        validate_source(resource, original)
        expected_rows.extend(original)
        _, srt_cues = load_source(corpus / "srt" / f"{aid}.srt", original)
        audio = ASSETS["audio"] / f"{aid}.opus"
        require(audio.is_file(), f"缺少原始录音：{aid}")
        duration = millis(resource["duration"])
        tracks.append({"audio_id": aid, "part": i, "duration_ms": duration, "audio": str(audio)})
        materials.append((resource, original))
        for cue, row in zip(srt_cues, original, strict=True):
            start, end = map(parse_ms, cue.timecode.split(" --> "))
            require(0 <= start < end <= duration and re.fullmatch(re.escape(aid) + r":\d{5}", row["cue_id"]),
                    f"非法字幕 ID 或时间：{row['cue_id']}")
            cue_map.append({"id": row["cue_id"], "audio_id": aid, "number": cue.number, "timecode": cue.timecode,
                            "start_ms": start, "end_ms": end, "original_en": cue.text,
                            "speaker": row["speaker_label"] if row["speaker_status"] in {"single", "multiple"} else None,
                            "asr_status": row["asr_correction_status"]})
    require(records[1:] == expected_rows, f"单元 JSONL 与纠错总索引不一致：{unit_id}")
    require(len(cue_map) == entry.count == unit["cues"], f"单元字幕条数与清单不一致：{unit_id}")
    info = {"audio_id": f"corrected-{unit_id}", "source": str(entry.path), "source_sha256": digest(entry.path),
            "label": unit["title"], "category": entry.category, "tracks": tracks}
    if len(tracks) == 1:
        info.update(audio=tracks[0]["audio"], duration_ms=tracks[0]["duration_ms"])
    return info, cue_map, materials, unit


def resolve_selection(key, corpus, indexes, release):
    if key.startswith("corrected-"):
        unit = key.removeprefix("corrected-")
    else:
        require(AUDIO_ID.fullmatch(key) and key in indexes[1], f"纠错包没有此录音或任务：{key}；独立字幕请传 --srt")
        unit = indexes[1][key][0]["unit_id"]
    require(unit in release, f"纠错包没有此单元：{unit}")
    entry, missing = release[unit]
    require(not missing, f"{entry.label} 缺第 {'、'.join(map(str, missing))} 段，保留暂缓")
    return resolve_entry(entry, corpus, indexes)


def resolve_requests(keys):
    corpus = ASSETS["corrected_corpus"].resolve(strict=True)
    indexes, release = load_indexes(corpus), release_entries(corpus)
    plan = {}
    for key in keys:
        item = resolve_selection(key, corpus, indexes, release)
        plan[item[0]["audio_id"]] = item
    return plan.values()


def prepare_job(output, info, cue_map, materials, unit):
    job = job_path(output, info["audio_id"])
    stage = folder(job, 0)
    source_unchanged(info)
    if (stage / "input.json").exists():
        current = read_json(stage / "input.json")
        require({k: current.get(k) for k in info} == info, f"同名任务的输入已变化：{info['audio_id']}")
        require(all((stage / name).is_file() for name in ARTIFACTS[0]), f"Stage 0 文件缺失：{info['audio_id']}")
        return job
    partitions = defaultdict(list)
    for cue in cue_map:
        partitions[cue["audio_id"]].append(cue)
    times = [word for aid, cues in partitions.items() for word in
             word_split_points(cues, ASSETS["retranscribed_qwen"] / f"{aid}.json")]
    first_resource = materials[0][0]
    program_ref = next((r for r in first_resource["refs"] if r["category"] == unit["category"]), {})
    context = official_context(materials, {"unit_id": unit["unit_id"], "kind": unit["category"],
                                           "title": unit["title"], "program": program_ref.get("program"),
                                           "station": program_ref.get("station"),
                                           "official_program_names": first_resource.get("official_program_names"),
                                           "official_titles": first_resource.get("official_titles")})
    context["corrected_source"] = {"omni_status": unit["omni_status"],
                                   "pending_ids": [str(i) for i, cue in enumerate(cue_map, 1)
                                                   if cue["asr_status"] in {"pending_review", "corrected_with_remaining_question"}]}
    write_stage0(stage, cue_map, times, info, context)
    validate(job, 0)
    return job


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", type=Path, default=ASSETS["translation_list"])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--category", choices=CATEGORIES.values(), action="append")
    parser.add_argument("--unit", action="append", help="按纠错包单元号选择，例如 022")
    parser.add_argument("--limit", type=int)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--refresh-list", action="store_true", help="从纠错包更新 Markdown 清单")
    action.add_argument("--prepare", action="store_true", help="生成 Stage 0 文件，不入队")
    action.add_argument("--enqueue", action="store_true", help="通过检查后入队，不启动翻译")
    parser.add_argument("--show-jobs", action="store_true", help="列出任务 ID、原文件和各段音频 ID")
    args = parser.parse_args()
    try:
        manifest, output = args.list.resolve(), args.output.resolve()
        corpus = ASSETS["corrected_corpus"].resolve(strict=True)
        if args.refresh_list:
            refresh_checklist(manifest, corpus)
            print(manifest)
            return
        entries, skipped = read_checklist(manifest)
        selected = [e for e in entries if (not args.category or e.category in args.category)
                    and (not args.unit or e.path.stem in args.unit)]
        require(not args.unit or set(args.unit) <= {e.path.stem for e in selected}, "指定的待翻单元未找到")
        require(args.limit is None or args.limit > 0, "--limit 必须大于 0")
        selected = selected[:args.limit]
        require(selected, "没有符合范围的待翻条目")
        indexes = load_indexes(corpus)
        plan, jobs, audio_ids = [], set(), set()
        for entry in selected:
            try:
                item = resolve_entry(entry, corpus, indexes)
                info = item[0]
                ids = {t["audio_id"] for t in info["tracks"]}
                require(info["audio_id"] not in jobs and not (ids & audio_ids), "清单重复单元或音频")
            except (OSError, ValueError, KeyError) as exc:
                raise ValueError(f"{entry.label} ({entry.path.name})：{exc}") from exc
            plan.append(item)
            jobs.add(info["audio_id"])
            audio_ids.update(ids)
        mode = "enqueue" if args.enqueue else "prepare" if args.prepare else "check"
        result = {"mode": mode, "entries": len(plan), "cues": sum(len(item[1]) for item in plan),
                  "audio_tracks": len(audio_ids), "by_category": dict(Counter(e.category for e in selected)),
                  "deferred": skipped["deferred"], "already_checked_in_list": skipped["checked"]}
        if args.enqueue or args.prepare:
            from workflow import STATE, lock, register_prepared
            prepared = queued = 0
            with lock(output):
                for item in plan:
                    key = item[0]["audio_id"]
                    prepared += not (folder(job_path(output, key), 0) / "input.json").is_file()
                    job = prepare_job(output, *item)
                    if args.enqueue:
                        queued += not (job / STATE).is_file()
                        register_prepared(job, key)
            result["newly_prepared"] = prepared
            if args.enqueue:
                result.update(queued=queued, existing_jobs=len(plan) - queued)
        if args.show_jobs:
            result["jobs"] = [{"id": i["audio_id"], "source": i["source"], "label": i["label"],
                               "tracks": [t["audio_id"] for t in i["tracks"]]} for i, *_ in plan]
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
