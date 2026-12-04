"""Compare a RadioSimulator --export schedule with the local language manifest.

Uses explicit (AWC bank offset, wave/channel id) references. A DJ overlay
is a separate reference from the music it is scheduled to play over.
"""

import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import sys

import ijson


MUSIC = {"song", "music", "music_night", "music_bed"}
SPEECH = {
    "advert", "ident", "ident_night", "ident_to_ads", "identfromads", "identfromnews", "identfromtalk",
    "talk", "talk_night", "showintro", "showintro_night", "showoutro", "showoutro_night",
    "news", "weather", "djsolo", "to_ad", "to_news",
    "dj_banter", "dj_banter_night", "dj_banter_story", "dj_banter_welcome",
    "podcast", "song_intro", "song_outro",
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def address(value):
    bank, sid = value.split(":")
    return int(bank, 16), int(sid, 16)


def schedule_refs(obj):
    refs = defaultdict(list)

    def add(src, name, kind, **meta):
        refs[address(src)].append({"category": kind, "station_or_podcast": name, **meta})

    for name, station in obj["stations"].items():
        for cat, clips in station["categories"].items():
            for clip in clips:
                if address(clip["src"])[1] != int(clip["stream"], 16):
                    raise ValueError(f"RadioSimulator 导出的流 ID 不一致: {clip}")
                add(clip["src"], name, cat, title=clip["title"], duration=clip["duration"])
        for kind, lines in station["dj"]["lines"].items():
            for src in lines:
                add(src, name, f"dj_line:{kind}")
        for song in station["songs"]:
            label = " - ".join(v for v in (song["artist"], song["title"]) if v)
            add(song["src"], name, "song", title=label, duration=song["duration"], is_dj_mix="tracks" in song)
            for kind in ("intro", "outro"):
                for src in song[kind + "s"]:
                    add(src, name, f"song_{kind}", for_song=label, song_src=song["src"])
    for name, episodes in obj["podcasts"].items():
        for order, ep in enumerate(episodes, 1):
            if address(ep["src"])[1] != int(ep["stream"], 16):
                raise ValueError(f"RadioSimulator 导出的播客流 ID 不一致: {ep}")
            add(ep["src"], name, "podcast", title=ep["title"], duration=ep["duration"], order=order)
    return dict(sorted(refs.items()))


def get_banks(path, wanted, archive):
    # The compact index has the archive identity before the banks.
    top = {}
    with gzip.open(path) as f:
        for key, value in ijson.kvitems(f, ""):
            if key == "banks":
                break
            top[key] = value
            if set(top) >= {"archive", "archive_size"}:
                break
    if top.get("archive") != "audio.rpf" or top.get("archive_size") != archive.stat().st_size:
        raise ValueError("现有音频索引和要核对的归档不一致")
    with gzip.open(path) as f:
        return {b["off"]: b for b in ijson.items(f, "banks.item") if b["off"] in wanted}


def location(bank, sid, load_awc):
    indexed = [] if bank is None else [(i, s) for i, s in enumerate(bank["streams"]) if s[0] == sid]
    if len(indexed) != 1:
        return None
    index, s = indexed[0]
    common = {"archive": "audio.rpf", "bank": f"{bank['off']:x}", "bank_size": bank["size"], "stream_id": f"{sid:08x}"}
    if s[5] == 1 and s[7] > 0:
        return dict(common, layout="speech", stream_index=index, parent_stream_id=f"{sid:08x}", codec=s[3],
                    data_offset=bank["off"] + s[6], data_size=s[7])
    parents = [(i, row) for i, row in enumerate(bank["streams"]) if row[5] == 2 and row[7] > 0]
    if s[5] == 0 and len(parents) == 1:
        parent_index, parent = parents[0]
        awc = load_awc(bank)
        channels = [ch for ch in awc.streams if ch.id == sid]
        if len(channels) == 1:
            return dict(common, layout="stem", stream_index=channels[0].index, parent_index=parent_index,
                        parent_stream_id=f"{parent[0]:08x}", codec=channels[0].codec,
                        data_offset=bank["off"] + parent[6], data_size=parent[7])
    if s[5] != 0 and s[7] > 0:
        return dict(common, layout="other", stream_index=index, parent_stream_id=f"{sid:08x}", codec=s[3],
                    data_offset=bank["off"] + s[6], data_size=s[7])
    return None


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--awc", required=True, type=Path)
    p.add_argument("--schedule", type=Path, default=Path("local/coverage/schedule.json"))
    p.add_argument("--language", type=Path, default=Path("local/language/language.json"))
    p.add_argument("--audio-index", type=Path, default=Path("local/six/index/audio_audio.json.gz"))
    p.add_argument("--audio", type=Path, default=Path("local/game/audio.rpf"))
    p.add_argument("--official-table", type=Path, default=Path("local/official/raw/text/data/1c1c010.json"))
    p.add_argument("--out", type=Path, default=Path("local/coverage"))
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(a.awc.resolve() / "extractor"))
    from awc_core import AwcFile
    from awc_gamedata import CATEGORIES
    from awc_names import joaat

    raw = read(a.schedule)
    if int(raw["game_key"].split("-")[1], 16) != a.audio.stat().st_size:
        raise ValueError("RadioSimulator 导出的音频归档大小与当前归档不一致")
    manifest = read(a.language)
    current = {}
    for r in manifest:
        if r["archive"] != "audio.rpf":
            continue
        xy = (int(r["bank"], 16), int(r["stream_id"], 16))
        if xy in current:
            raise ValueError(f"重复的语料音频地址: {xy}")
        current[xy] = r
    refs = schedule_refs(raw)
    to_check = {k for k, group in refs.items() if any(r["category"] not in MUSIC for r in group)}
    banks = get_banks(a.audio_index, {base for base, _ in to_check}, a.audio)
    table = read(a.official_table)
    text = table["strings"]
    awcs = {}

    def load_awc(bank):
        base = bank["off"]
        if base not in awcs:
            awcs[base] = AwcFile(str(a.audio), base, bank["size"])
        return awcs[base]

    count = defaultdict(Counter)
    candidate, excluded, opaque, coverage = [], [], [], []
    for key, group in refs.items():
        base, sid = key
        tags = {r["category"] for r in group}
        explicit_voice = any(t in SPEECH or t.startswith("dj_line:") for t in tags)
        if key not in to_check:
            status = "music_or_bed"
        elif key in current:
            status = "covered"
            # This is the exact RadioSimulator playback address, not an
            # overlap by show name, station, or truncated stream id alone.
            row = current[key]
            coverage.append({"src": f"{base:x}:{sid:08x}", "audio_id": row["audio_id"], "layout": row["layout"],
                             "stream_index": row["stream_index"], "refs": group})
        else:
            hit = location(banks.get(base), sid, load_awc)
            row = {"src": f"{base:x}:{sid:08x}", "address": hit, "refs": group}
            if hit and hit["layout"] == "stem" and not explicit_voice:
                tid = load_awc(banks[base]).tid
                keys = {s: f"{joaat(f'{tid}{s}'):08x}" for s in "as"} if tid is not None else {}
                akey, skey = keys.get("a"), keys.get("s")
                artist, title = text.get(akey), text.get(skey)
                unknown = [r for r in group if r["category"].startswith("category_")]
                if artist and title and unknown and all(r["title"] == f"{artist} - {title}" for r in unknown):
                    row["music_evidence"] = {"trackid": tid, "title": title, "artist": artist,
                                             "text_table": table["id"], "text_keys": keys,
                                             "awc_categories": {r["category"]: CATEGORIES.get(int(r["category"].split("_")[-1], 16)) for r in unknown}}
            if row.get("music_evidence"):
                status = "verified_song_in_opaque_category"
                excluded.append(row)
            elif explicit_voice and hit:
                status = "needs_audio_verification"
                candidate.append(row)
            else:
                status = "unresolved"
                opaque.append(row)
        for tag in tags:
            count[tag][status] += 1

    for name, rows in (("covered_addresses", coverage), ("additional_candidates", candidate),
                       ("excluded_opaque_music", excluded), ("unresolved", opaque)):
        write(a.out / f"{name}.json", rows)
    summary = {
        "schedule": str(a.schedule.resolve()), "schedule_version": raw["version"], "game_key": raw["game_key"],
        "stations": len(raw["stations"]), "podcasts": len(raw["podcasts"]), "manifest_resources": len(manifest),
        "unique_scheduled_addresses": len(refs), "compared_addresses_including_opaque": len(to_check),
        "exact_manifest_addresses": len(coverage), "music_only_addresses": len(refs) - len(to_check),
        "verified_songs_in_opaque_categories": len(excluded), "needs_audio_verification": len(candidate),
        "unresolved_count": len(opaque), "categories": dict(sorted(count.items())),
        "manifest_news_resources": sum(any(r["category"] == "news" for r in item["refs"]) for item in manifest),
        "radio_simulator_news_addresses": sum(count.get("news", {}).values()),
    }
    write(a.out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
