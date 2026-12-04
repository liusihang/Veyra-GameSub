"""Look for official lines from the locally transcribed GameSub corpus."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from difflib import SequenceMatcher
import json
from pathlib import Path

from scripts.localization_memory import TIME_MARK, clean, connect, normalized, words
from scripts.translate_subtitles import lines, put_json, put_lines

MIN_WORDS = 6
SEED = 6


def distinctive(tokens):
    return len(tokens) >= MIN_WORDS and len(set(tokens)) >= 5


def candidates(db, text):
    return db.execute("""SELECT p.table_id,p.label_hash,p.part,
                                t.american,t.chinesesimp,t.chinesetrad,t.en_sha256
                           FROM phrase p JOIN tm t USING(table_id,label_hash)
                           WHERE p.normalized=?""", (text,)).fetchall()


def official_for_cues(db, rows):
    """Adopt whole isolated cues only when dialogue and its setting are well corroborated."""
    exact = {}
    for r in rows:
        tokens = words(r["source_text"])
        if len(tokens) < 9 or len(set(tokens)) < 7:
            continue
        key = " ".join(tokens)
        matches = candidates(db, key)
        usable = [m for m in matches if m[2] == 0 and m[4] and TIME_MARK.search(m[3])]
        distinct = {(clean(m[4]), m[0]) for m in usable}
        # Another table or another official rendering: context is not safe to infer.
        if len(distinct) == 1 and len({(m[0], m[1]) for m in matches}) == 1:
            m = usable[0]
            exact[r["cue_id"]] = {
                "table_id": m[0], "label_hash": m[1], "en_sha256": m[6], "start_time": r["start_time"],
                "text": clean(m[4]), "cue_id": r["cue_id"], "origin": "gta6_archive_full",
            }
    return {key: hit for key, hit in exact.items() if any(
        key != other and hit["table_id"] == match["table_id"] and hit["label_hash"] != match["label_hash"]
        and abs(hit["start_time"] - match["start_time"]) <= 65 for other, match in exact.items())}


def build_queries(groups, near):
    queries, seed_map = defaultdict(list), defaultdict(set)
    for audio_id, rows in groups.items():
        tokens = [words(r["source_text"]) for r in rows]
        for i, row in enumerate(rows):
            merged = ()
            for size in (1, 2, 3):
                j = i + size - 1
                if j >= len(rows):
                    break
                if size > 1 and (rows[j]["start_time"] - rows[j-1]["end_time"] > 1.25 or
                                 (rows[j].get("speaker") is not None and rows[j-1].get("speaker") is not None
                                  and rows[j]["speaker"] != rows[j-1]["speaker"])):
                    break
                merged += tokens[j]
                if not distinctive(merged):
                    continue
                cue_ids = [r["cue_id"] for r in rows[i:j+1]]
                queries[merged].append((audio_id, cue_ids, row["start_time"], rows[j]["end_time"]))
                # A fuzzy search across one or two original cues, with a long common fixed phrase.
                # Window matches are useful evidence, but are never used to invent cue-level timing.
                if near and size <= 2 and 9 <= len(merged) <= 46:
                    for k in range(len(merged) - SEED + 1):
                        seed_map[merged[k:k+SEED]].add(merged)
    return queries, seed_map


def overlap(source, original):
    matcher = SequenceMatcher(None, source, original, autojunk=False)
    match = matcher.find_longest_match()
    if match.size == len(source) and len(set(source)) >= 7:
        return "embedded", round(2 * match.size / (len(source) + len(original)), 3)
    if match.size >= 9 and len(set(source[match.a:match.a + match.size])) >= 7:
        ratio = matcher.ratio()
        if ratio >= .78:
            return "near", round(ratio, 3)
    return None


def scan(db, corpus, dest, *, near=True):
    resources = {r["audio_id"]: r for r in lines(corpus / "resources.jsonl")}
    groups = defaultdict(list)
    for row in lines(corpus / "source_cues.jsonl"):
        r = resources[row["audio_id"]]
        if r["transcript_status"] == "ready" and r["source_language"] in ("en", "und"):
            groups[row["audio_id"]].append(row)
    queries, seeds = build_queries(groups, near)
    matches = {}
    for norm, table, label, part in db.execute("SELECT normalized,table_id,label_hash,part FROM phrase"):
        ref = tuple(norm.split())
        if ref in queries:
            for anchor in queries[ref]:
                audio_id, cue_ids, start, end = anchor
                key = (audio_id, tuple(cue_ids), table, label, part)
                matches[key] = (1.0, ("exact_cue" if len(cue_ids) == 1 else "exact_window"), start, end)
        if not seeds or not 9 <= len(ref) <= 60:
            continue
        near_hits = set()
        for k in range(len(ref) - SEED + 1):
            near_hits.update(seeds.get(ref[k:k+SEED], ()))
        for original in near_hits:
            if original == ref or min(len(ref), len(original)) / max(len(ref), len(original)) < .56:
                continue
            approx = overlap(original, ref)
            if approx:
                kind, score = approx
                for audio_id, cue_ids, start, end in queries[original]:
                    key = (audio_id, tuple(cue_ids), table, label, part)
                    matches.setdefault(key, (score, kind, start, end))
    checked, hit_counts, confirmed = Counter(), Counter(), []
    def group_name(aid):
        cat = resources[aid]["categories"]
        return "podcast" if "podcast" in cat else "talk_show" if {"talk", "show"} & set(cat) else "other_radio"
    for audio_id, cues in groups.items():
        checked[(group_name(audio_id), "resources")] += 1
        checked[(group_name(audio_id), "cues")] += len(cues)
        confirmed.extend(official_for_cues(db, cues).values())
    records = []
    for (aid, ids, table, label, part), (ratio, kind, start, end) in sorted(matches.items()):
        raw = db.execute("""SELECT american,chinesesimp,chinesetrad,en_sha256 FROM tm
                            WHERE table_id=? AND label_hash=?""", (table, label)).fetchone()
        hit_counts[(group_name(aid), kind)] += 1
        records.append({
            "audio_id": aid, "category": group_name(aid), "cue_ids": ids, "start_time": start, "end_time": end,
            "match": kind, "similarity": ratio, "table_id": table, "label_hash": label, "part": part,
            "en_sha256": raw[3], "timed_official_entry": bool(TIME_MARK.search(raw[0])),
            "has_zh_hans": raw[1] is not None, "has_zh_hant": raw[2] is not None, "american": raw[0],
        })
    dest.mkdir(parents=True, exist_ok=True)
    put_lines(dest / "text_matches.jsonl", records)
    put_lines(dest / "eligible_official_cues.jsonl", confirmed)
    result = {
        "search_scope": {name: {key: checked[name, key] for key in ("resources", "cues")}
                         for name in ("podcast", "talk_show", "other_radio")},
        "query_spans": sum(len(x) for x in queries.values()),
        "unique_queries": len(queries),
        "matches": {name: {kind: hit_counts[name, kind] for kind in
                           ("exact_cue", "exact_window", "embedded", "near")}
                    for name in ("podcast", "talk_show", "other_radio")},
        "assets_with_hits": {name: len({x["audio_id"] for x in records if x["category"] == name})
                             for name in ("podcast", "talk_show", "other_radio")},
        "eligible_exact_cues": len(confirmed),
    }
    put_json(dest / "summary.json", result)
    print(json.dumps(result, ensure_ascii=False))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("database", type=Path)
    p.add_argument("corpus", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--exact-only", action="store_true")
    args = p.parse_args()
    with closing(connect(args.database)) as db:
        scan(db, args.corpus, args.out, near=not args.exact_only)


if __name__ == "__main__":
    main()
