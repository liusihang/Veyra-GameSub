"""Audit local RPF text exports and create a merge patch keyed by language audio_id.

Example (add --reuse-exports to reuse the checked exports):
  python3 scripts/official_text.py --game /Volumes/sata12T/Music \
    --awc /tmp/gamesub-awc --audio local/game/audio.rpf
"""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import subprocess
import sys


MASK = 0x1FFFFFFF
U32 = 0xFFFFFFFF
EPISODE = re.compile(r"^Episode\s+#\s*(\d+)\b", re.I)
ZH_EPISODE = re.compile(r"^第\s*(\d+)\s*集")
CODE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{5,100}")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def partial(label, h=0):
    for b in label.encode("ascii"):
        h = ((h + b) * 1025) & U32
        h ^= h >> 6
    return h


def final_hash(h):
    h = (h * 9) & U32
    return ((h ^ (h >> 11)) * 32769) & U32


def joaat(label, exact=False):
    return final_hash(partial(label if exact else label.lower()))


def title_key(tid, suffix):
    return f"{joaat(f'{tid}{suffix}'):08x}"


def tables(root):
    index = root / "index.jsonl"
    with index.open(encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            table = read(root / row["file"])
            if table["id"] != row["id"] or len(table["strings"]) != row["strings"]:
                raise ValueError(f"表导出与索引不一致: {row['id']}")
            yield row["id"], table["strings"]


def refresh(args):
    out, game = args.out.resolve(), args.game.resolve()
    work, raw = out / "work", out / "raw"
    index = work / "index"
    index.mkdir(parents=True, exist_ok=True)
    for name in ("audio_audio.json.gz", "audio_voices_audio.json", "audio_containers_audio.json"):
        source = (args.audio_work / "index" / name).resolve(strict=True)
        target = index / name
        if not target.exists():
            target.symlink_to(source)
        if target.resolve() != source:
            raise ValueError(f"独立目录已使用其他音频索引: {target}")
    base = [str(args.sixng.resolve()), "--game", str(game), "--work", str(work), "--quiet"]

    def run(log, *params):
        result = subprocess.run([*base, *params], check=True, stdout=subprocess.PIPE, text=True)
        (out / f"{log}.log").write_text(result.stdout, encoding="utf-8")
        if not json.loads(result.stdout).get("ok"):
            raise ValueError(f"SixNG 步骤失败: {log}")

    run("index", "index", "--no-names", "data")
    run("text", "text", "data", "-o", str(raw))
    run("ui-flow", "ui-flow", "--srt", "data", "-o", str(raw))
    run("rbf", "rbf", "data", "-o", str(raw))
    run("audio-data", "audio", "data", "--limit", "1")
    run("dialogue-data", "dialogue-links", "--conversations", "data", "--out", str(raw / "dialogue-data.json"))


def check_audio(manifest, archive, awc_root):
    sys.path.insert(0, str(awc_root.resolve() / "extractor"))
    from awc_config import read_config_strings
    from awc_core import AwcFile
    from awc_gamedata import read_podcasts

    game_lists = read_podcasts(str(archive))
    groups = defaultdict(list)
    for row in manifest:
        for r in row["refs"]:
            if r["category"] == "podcast":
                groups[r["station"]].append(row)
    if groups.keys() != game_lists.keys():
        raise ValueError("节目列表与音频归档不一致")
    effective = {}
    for name, rows in groups.items():
        rows.sort(key=lambda r: r["playlist_position"])
        if len(rows) != len(game_lists[name]):
            raise ValueError(f"播客集数与音频归档不一致: {name}")
        for position, (r, (_, wave)) in enumerate(zip(rows, game_lists[name]), 1):
            awc = AwcFile(str(archive), int(r["bank"], 16), r["bank_size"])
            sid = int(r["stream_id"], 16)
            if (r["playlist_position"] != position or wave & MASK != sid & MASK or
                    awc.streams[r["stream_index"]].id != sid or awc.tid != r["trackid"]):
                raise ValueError(f"播客集序、声波或 TRACKID 与归档不一致: {r['audio_id']}")
        bases = {r["trackid"] - r["playlist_position"] for r in rows if r["trackid"] is not None}
        observed = sum(r["trackid"] is not None for r in rows)
        for r in rows:
            tid = r["trackid"]
            if tid is None:
                if len(bases) != 1 or observed < 2:
                    raise ValueError(f"没有足够证据推断 TRACKID: {r['audio_id']}")
                tid = next(iter(bases)) + r["playlist_position"]
            effective[r["audio_id"]] = tid
    return groups, effective, read_config_strings(str(archive))[0]


def spoken_keys(manifest, config_strings):
    by_mask = defaultdict(set)
    candidates = defaultdict(set)
    unproven_dj = set()
    for row in manifest:
        aid, sid = row["audio_id"], int(row["stream_id"], 16)
        by_mask[sid & MASK].add(aid)

        def add(h, origin):
            if h & MASK == sid & MASK:
                candidates[f"{h:08x}"].add((aid, origin))

        if row.get("original_name") and row["original_name"].isascii():
            add(joaat(row["original_name"]), "audio_name")
        for ref in row["refs"]:
            method = ref["method"]
            if method == "awc-radio-bank" and ref["kind"] and ref["extra"] and ref["extra"][0]:
                parts = ("dj", ref["kind"], ref["program"], f"{ref['extra'][0]:02}")
                add(joaat("_".join(p for p in parts if p)), "awc_dj_name")
            if method in ("voice-table+container", "voice-table+bank-vote"):
                h = final_hash(partial(f"_{ref['take']:02}", int(ref["context_hash"], 16)))
                if method == "voice-table+container":
                    add(h, "voice_context_and_bank_container")
                elif h & MASK == sid & MASK:
                    unproven_dj.add(f"{h:08x}")
    for s in config_strings:
        for name in {s, s[1:], s[2:], s.rsplit(".", 1)[-1]}:
            if CODE_NAME.fullmatch(name):
                h = joaat(name)
                candidates_for_id = by_mask.get(h & MASK)
                if candidates_for_id:
                    candidates[f"{h:08x}"].update((aid, "audio_config_name_candidate") for aid in candidates_for_id)
    return by_mask, candidates, unproven_dj


def select_locales(complete, first_tid):
    # Locale records have the same full label set. English comes first;
    # identify the two Chinese variants by the first localized Drunk Kings title.
    expected = {
        "en": re.compile(r"^Episode #403 - The Real Dimez$"),
        "zh-Hans": re.compile(r"^第403集[：:]美金多姿$"),
        "zh-Hant": re.compile(r"^第 403 集[：:]正港迪梅茲$"),
    }
    first = next(iter(complete.values()))
    key = title_key(first_tid, "s")
    chosen = {}
    for locale, regex in expected.items():
        matches = [(table_id, tab) for table_id, tab in complete.items() if tab.keys() == first.keys() and regex.fullmatch(tab[key])]
        if len(matches) != 1:
            raise ValueError(f"无法唯一验证 {locale} 表: {[i for i, _ in matches]}")
        chosen[locale] = matches[0]
    if chosen["en"][0] != next(iter(complete)):
        raise ValueError("英语表的归档位置与 AWC-Tool 和 RadioSim 的识别方式不一致")
    return chosen


def audit(args):
    out = args.out
    data = args.game.resolve() / "data.rpf"
    archive = (args.audio or args.game / "audio.rpf").resolve(strict=True)
    indexed = read(out / "work" / "index" / "data.json")
    if indexed["size"] != data.stat().st_size or indexed["mtime"] != int(data.stat().st_mtime):
        raise ValueError("导出索引和当前 data.rpf 不一致，请刷新")
    manifest = read(args.language)
    groups, effective, config_strings = check_audio(manifest, archive, args.awc)
    mask, candidates, bank_vote = spoken_keys(manifest, config_strings)
    if len(effective) != len(set(effective.values())):
        raise ValueError("不同播客资源使用同一 TRACKID，无法确定标题")
    needed = {title_key(tid, "s") for tid in effective.values()}
    movie = read(out / "raw" / "ui_flow" / "ui_flow.json")
    movies = movie["movie_subtitles"]
    movie_names = {s for m in movies for s in (m["text_block"], *(c.get(k) for c in m["cues"] for k in ("label", "actor"))) if s and s.isascii()}
    movie_audio = mask.keys() & {joaat(n) & MASK for n in movie_names}
    labels = {c["label"] for m in movies for c in m["cues"] if c["label"].isascii()}
    movie_cue_keys = {f"{joaat(n, exact):08x}" for n in labels for exact in (False, True)}
    dialog = read(out / "raw" / "dialogue-data.json")["links"]
    speech_addresses = {(r["archive"], int(r["bank"], 16), int(r["stream_id"], 16), r["stream_index"]) for r in manifest if r["layout"] == "speech"}
    stem_addresses = {(r["archive"], int(r["bank"], 16), int(r["parent_stream_id"], 16), int(r["stream_id"], 16)) for r in manifest if r["layout"] == "stem"}
    audio_links = [r["audio"] for r in dialog if r.get("audio")]

    def matches_language(r):
        base = r["archive"], r["bank_offset"], r["stream_id"]
        if r.get("stem"):
            return (*base, r["stem"]["channel_id"]) in stem_addresses
        return (*base, r["stream_index"]) in speech_addresses

    radio_links = [r for r in audio_links if matches_language(r)]

    count = Counter()
    complete, exact_hits, movie_hits, vote_hits, mask_hits = {}, defaultdict(set), set(), set(), set()
    for table_id, tab in tables(out / "raw" / "text" / "data"):
        keys = tab.keys()
        if needed <= keys and all(tab[k] for k in needed):
            complete[table_id] = tab
        for k in keys & candidates.keys():
            exact_hits[k].add(table_id)
        movie_hits.update(keys & movie_cue_keys)
        vote_hits.update(keys & bank_vote)
        mask_hits.update(k for k in keys if int(k, 16) & MASK in mask)
        count.update(tables=1, strings=len(tab), inline_timed_tables=any("~sl:" in v for v in tab.values()))

    if not complete:
        raise ValueError("找不到可覆盖全部播客的节目标题表")
    first_tid = effective[groups["Drunk Kings"][0]["audio_id"]]
    locales = select_locales(complete, first_tid)
    patch = {}
    episodes = []

    def localized(tid):
        keys = {"title": title_key(tid, "s"), "program": title_key(tid, "a")}
        return (
            {k: {locale: tab.get(h, "") for locale, (_, tab) in locales.items()} for k, h in keys.items()},
            {"archive": "data.rpf", "tables": {locale: table_id for locale, (table_id, _) in locales.items()}, "keys": keys},
        )

    for name, rows in sorted(groups.items()):
        collected = []
        program_ids = [effective[r["audio_id"]] for r in rows]
        known_programs = {tid: localized(tid) for tid in program_ids}
        for locale in locales:
            names = {fields["program"][locale] for fields, _ in known_programs.values()} - {""}
            if len(names) != 1:
                raise ValueError(f"{locale} 的节目名称缺失或不一致: {name}")
        for row in rows:
            aid = row["audio_id"]
            tid = effective[aid]
            fields, provenance = known_programs[tid]
            if not any(fields["program"].values()):
                neighbor = next(n for n in program_ids if all(known_programs[n][0]["program"].values()))
                fields["program"] = known_programs[neighbor][0]["program"]
                provenance["keys"]["program"] = title_key(neighbor, "a")
                provenance["program_name_from_trackid"] = neighbor
            en_title = fields["title"]["en"]
            m = EPISODE.match(en_title)
            number = int(m[1]) if m else None
            for locale in ("zh-Hans", "zh-Hant"):
                m = ZH_EPISODE.match(fields["title"][locale])
                if (int(m[1]) if m else None) != number:
                    raise ValueError(f"语言版本给出不同集号: {name} / {tid}")
            if re.sub(r"[^a-z]", "", fields["program"]["en"].lower()) != re.sub(r"[^a-z]", "", name.lower()):
                raise ValueError(f"节目名称和播客配置不一致: {name} / {tid}")
            patch[aid] = {
                "display_title": en_title, "official_titles": fields["title"], "official_program_names": fields["program"],
                "episode_number": number, "trackid_effective": tid,
                "trackid_status": "observed" if row["trackid"] is not None else "inferred_from_playlist",
                "official_metadata_source": provenance,
            }
            collected.append(row)
        numbers = [patch[r["audio_id"]]["episode_number"] for r in collected]
        if all(n is not None for n in numbers) and len(set(numbers)) == len(numbers):
            collected.sort(key=lambda r: patch[r["audio_id"]]["episode_number"])
            order_source = "official_episode_number"
        else:
            order_source = "audio_config_playlist"
        for position, row in enumerate(collected, 1):
            aid = row["audio_id"]
            patch[aid].update(episode_order=position, episode_order_source=order_source)
            episodes.append({"audio_id": aid, "program": name, "playlist_position": row["playlist_position"],
                             "trackid": row["trackid"], "duration": row.get("duration"), **patch[aid]})

    for row in manifest:
        aid, tid = row["audio_id"], row["trackid"]
        if aid in patch or tid is None:
            continue
        fields, provenance = localized(tid)
        if fields["program"]["en"] and not any(fields["title"].values()):
            patch[aid] = {"official_program_names": fields["program"], "official_metadata_source": provenance}

    text_log, link_log, rbf_log, index_log = (read(out / f"{n}.log") for n in ("text", "dialogue-data", "rbf", "index"))
    if count["tables"] != text_log["tables"] or count["strings"] != text_log["strings"]:
        raise ValueError("文本表计数与工具日志不一致")
    write(out / "podcasts.json", episodes)
    write(out / "metadata_patch.json", patch)
    summary = {
        "scope": "The supplied data.rpf and audio.rpf only; carving and known label/address links, not a full TOC census.",
        "data_archive_bytes": indexed["size"], "data_archive_covered_bytes": index_log["indexed"][0]["stats"]["compressed_bytes"],
        "audio_archive_bytes": archive.stat().st_size, "language_audio_resources": len(manifest),
        "text": {**count, "text_decode_errors": text_log["errors"], "complete_radio_table_copies": list(complete),
                 "locale_tables": {loc: tid for loc, (tid, _) in locales.items()}},
        "metadata": {"podcasts": len(episodes), "missing_marker": [ep["audio_id"] for ep in episodes if ep["trackid"] is None],
                     "program_names_only": len(patch) - len(episodes)},
        "speech": {"known_full_wave_keys": len(candidates),
                   "audio_resources_with_full_wave_key": len({aid for found in candidates.values() for aid, _ in found}),
                   "full_wave_key_hits": {k: sorted(v) for k, v in exact_hits.items()},
                   "bank_vote_key_hits": sorted(vote_hits), "unverified_29_bit_keys": sorted(mask_hits - exact_hits.keys()),
                   "conversation_files": link_log["conversations"], "conversation_audio_links": len(audio_links),
                   "conversation_language_audio_links": len(radio_links)},
        "movie": {**movie["summary"], "rbf_decode_errors": rbf_log["failed"],
                  "matching_cue_text_keys": sorted(movie_hits), "matching_text_block_actor_or_cue_29_bit_wave_ids": sorted(movie_audio)},
    }
    write(out / "audit.json", summary)
    print(json.dumps(summary, ensure_ascii=False))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--game", type=Path, required=True, help="Directory containing data.rpf and audio.rpf")
    p.add_argument("--awc", type=Path, required=True, help="Checkout containing the AWC-Tool extractor directory")
    p.add_argument("--audio", type=Path, help="Optional local copy of the same audio.rpf")
    p.add_argument("--audio-work", type=Path, default=Path("local/six"), help="Existing read-only SixNG audio workspace")
    p.add_argument("--sixng", type=Path, default=Path("local/tools/sixng-cli"))
    p.add_argument("--language", type=Path, default=Path("local/language/language.json"))
    p.add_argument("--out", type=Path, default=Path("local/official"))
    p.add_argument("--reuse-exports", action="store_true")
    args = p.parse_args()
    if not args.reuse_exports:
        refresh(args)
    audit(args)


if __name__ == "__main__":
    main()
