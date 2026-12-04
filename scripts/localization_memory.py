"""Build and query the local, hash-aligned GTA VI localization memory."""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import file_digest, sha256
import json
import mmap
from pathlib import Path
import re
import sqlite3
import subprocess
import unicodedata

from scripts.translate_subtitles import lines, put_json, put_lines

LANGS = ("american", "brazilian", "chinesesimp", "chinesetrad", "french", "german",
         "italian", "japanese", "korean", "mexican", "polish", "russian", "spanish")
PICKS = ("american", "chinesesimp", "chinesetrad")
# The same game label verifies that the three selected packs have the named locales.
TITLE_LABEL = "00339f40"
TITLE_VALUES = ("Episode #048 - The Last Frontier", "第048集：最后的飞地", "第 48 集：最後的邊境")
MARKUP = re.compile(r"~([^~\n]{1,120})~")
TIME_MARK = re.compile(r"~sl:[^~]+~", re.I)
WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.U)
HAN = re.compile(r"[\u3400-\u9fff]")
PRIORITY = {"gta6_archive": 1, "gta_series_official": 2, "model_generated": 3}

# High-signal exact labels/phrases for this build. Other matching terms are extracted below.
WORLD_LABELS = {
    "f8664824": ("Grassrivers", "place", ("Grass Rivers",)),
    "f060edf5": ("Leonida", "place", ()),
    "ec508094": ("Leonida Bay", "place", ()),
    "45f3c01a": ("Pelican Valley", "place", ()),
    "1ba4c05f": ("Kingfishers", "organization", ()),
    "2c0dfe83": ("Vice City", "place", ()),
    "d425fe2c": ("Vapid", "brand", ("Vappids", "Vapids")),
    "29708cbc": ("Pilot Pete", "person", ()),
}
WORLD_PHRASES = {
    "c80f125d": ("Skunk Ape", "臭猿", "臭鼬猿", "game_term", ()),
    "8aa73713": ("DOA", "毒品监管局", None, "organization", ("Drug Observation Agency",)),
    "00c361bf": ("IAA", "IAA", "IAA", "organization", ()),
}
SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE text_table(
    table_id TEXT PRIMARY KEY, american TEXT NOT NULL,
    chinesesimp TEXT, chinesetrad TEXT,
    hans_method TEXT, hant_method TEXT, hans_shared INTEGER, hant_shared INTEGER
);
CREATE TABLE tm(
    table_id TEXT NOT NULL, label_hash TEXT NOT NULL, american TEXT,
    chinesesimp TEXT, chinesetrad TEXT, en_sha256 TEXT,
    PRIMARY KEY(table_id,label_hash), FOREIGN KEY(table_id) REFERENCES text_table(table_id)
) WITHOUT ROWID;
CREATE TABLE phrase(
    normalized TEXT NOT NULL, table_id TEXT NOT NULL, label_hash TEXT NOT NULL,
    part INTEGER NOT NULL,
    PRIMARY KEY(normalized,table_id,label_hash,part)
) WITHOUT ROWID;
CREATE TABLE term(
    normalized TEXT NOT NULL, english TEXT NOT NULL, zh_hans TEXT NOT NULL, zh_hant TEXT,
    kind TEXT NOT NULL, origin TEXT NOT NULL, source TEXT NOT NULL, table_id TEXT, label_hash TEXT,
    source_text_sha256 TEXT NOT NULL, target_text_sha256 TEXT NOT NULL,
    confidence REAL NOT NULL, accepted INTEGER NOT NULL,
    PRIMARY KEY(normalized,origin,source)
) WITHOUT ROWID;
"""


def archive_digest(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def text_sha(text):
    return sha256(text.encode("utf-8")).hexdigest()


def clean(text):
    # Formatting toggles may appear inside words; line breaks, timers and icons separate words.
    def token(m):
        s = m[1].casefold()
        return "" if s in {"s", "b", "w", "r", "g", "y", "t", "h", "u", "o", "p", "c"} or s.startswith("fo") else " "
    return " ".join(MARKUP.sub(token, text or "").split())


def words(text):
    s = unicodedata.normalize("NFKC", clean(text)).replace("’", "'").casefold()
    return tuple(WORD.findall(s))


def normalized(text):
    return " ".join(words(text))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def packs(archive, exported_rows):
    with archive.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        boundaries, i = [], -1
        while (i := mm.find(b"9FPR", i + 1)) != -1:
            if i % 4096 == 0:
                boundaries.append(i)
    groups = defaultdict(list)
    for row in exported_rows:
        before, sep, hex_offset = row["id"].partition("@")
        if before != archive.name or not sep:
            raise ValueError(f"unexpected localization table ID: {row['id']}")
        offset = int(hex_offset, 16)
        j = bisect_right(boundaries, offset) - 1
        if not 0 <= j < len(boundaries) - 1:
            raise ValueError(f"localization table is outside a bounded RPF9 pack: {row['id']}")
        groups[j].append(row)
    ordered = sorted(groups)
    counts = {len(groups[j]) for j in ordered}
    if (len(ordered) != len(LANGS) or ordered != list(range(ordered[0], ordered[0] + len(LANGS)))
            or len(counts) != 1 or min(counts) < 1000):
        raise ValueError("language pack layout differs from the verified data.rpf build")
    return {locale: (boundaries[j], boundaries[j + 1], groups[j]) for locale, j in zip(LANGS, ordered)}


def load_pack(directory, rows):
    result = {}
    for row in rows:
        item = read_json(directory / row["file"])
        if item["id"] != row["id"] or len(item["strings"]) != row["strings"] or row["id"] in result:
            raise ValueError(f"localization export does not match text index: {row['id']}")
        result[row["id"]] = item["strings"]
    return result


def pair_tables(source, target):
    """Pair homologous resource tables using label sets, never string order or table order."""
    a = {key: frozenset(entries) for key, entries in source.items()}
    b = {key: frozenset(entries) for key, entries in target.items()}
    ia, ib = defaultdict(list), defaultdict(list)
    for k, v in a.items():
        ia[v].append(k)
    for k, v in b.items():
        ib[v].append(k)
    pairs = {}
    for key, labels in a.items():
        if len(ia[labels]) == 1 and len(ib[labels]) == 1:
            pairs[key] = (ib[labels][0], "same_label_set", len(labels))
    remaining = set(b) - {v[0] for v in pairs.values()}
    candidates_a, candidates_b = defaultdict(list), defaultdict(list)
    for key, labels in a.items():
        if key in pairs:
            continue
        for other in remaining:
            same = len(labels & b[other])
            jaccard = same / max(1, len(labels | b[other]))
            subset = same >= 32 and same == min(len(labels), len(b[other]))
            if same and (jaccard >= .85 or subset):
                candidates_a[key].append((other, same))
                candidates_b[other].append(key)
    for key, matches in candidates_a.items():
        if len(matches) == 1:
            other, same = matches[0]
            if len(candidates_b[other]) == 1:
                pairs[key] = (other, "unique_partial_label_set", same)
    return pairs


def add_term(db, en, hans, hant, kind, origin, source, table, label, digest,
             confidence, accepted):
    key = normalized(en)
    if key and hans:
        db.execute("INSERT OR IGNORE INTO term VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (key, en, hans, hant, kind, origin, source, table, label, digest,
                    text_sha(hans), confidence, int(accepted)))


def name_type(en, zh, station_names):
    if not en or len(en) > 58 or len(zh) > 32 or UI_PREFIX.match(en):
        return None
    if normalized(en) in station_names:
        return "radio_station"
    if not HAN.search(zh):
        return None
    if re.search(r" (?:FM|AM|Radio)(?:\s+[\d.]+)?$", en, re.I) or re.match(r"^Radio [A-Z]", en):
        return "radio_station" if "电台" in zh or re.search(r"FM|调频", zh, re.I) else None
    if en[-1] in ".?!:" or not en[0].isupper() or not en.isascii():
        return None
    parts = en.split()
    if not 1 <= len(parts) <= 6 or not all(x[:1].isupper() or x in {"the", "of", "de", "on", "and"}
                                            for x in parts):
        return None
    if re.search(r"\b(?:Agency|Bureau|Police|Gang|Syndicate|Corporation|Dept|Division|Union|Commission|Group)$", en):
        return "organization" if any(x in zh for x in ("局", "署", "帮", "司", "团", "会", "部门")) else None
    if re.search(r"\b(?:County|City|Bay|Beach|Park|River|Valley|Port|Island|Cove|Mountains|Heights|Road|Canal|Lake|Avenue|Hills|Falls|Springs|Key)$", en):
        return "place" if any(x in zh for x in ("城", "市", "湾", "港", "礁", "岛", "河", "海滩",
                                                "谷", "山", "街", "路", "湖", "郡", "园", "村", "地", "泉")) else None
    if "·" in zh and len(parts) in (2, 3) and all(p[:1].isupper() and p[1:].islower() for p in parts):
        return "person"
    if re.search(r"\b(?:Motors|Automotive|Industries|Clothing|Brewery|Brewing|Energy)$", en):
        return "brand"
    if re.search(r"\b(?:Airboat|Stunt Jump|Safehouse|Cluckin' Bell|Bigfoot|Sasquatch|Wanted Level)$", en):
        return "game_term"
    return None


UI_PREFIX = re.compile(r"^(?:The |A |An )?(?:Press |Visit |Go |Find |Complete |Mission Blip:)", re.I)


def terms_from_archive(db, corpus):
    station_names, typed = set(), {}
    for r in corpus:
        for ref in r["refs"]:
            if ref.get("station") and ref["category"] != "podcast":
                station_names.add(normalized(ref["station"]))
        m = r.get("official_metadata_source")
        if m:
            table = m["tables"]["en"]
            for role, field, kind in (("program", "official_program_names", "program"),
                                      ("title", "official_titles", "episode")):
                if r.get(field) and m["keys"].get(role):
                    typed[(table, m["keys"][role])] = (kind, r[field])
    # The main GXT is the largest American logical table; the radio table is
    # separately anchored by the official episode title.
    main = db.execute("SELECT table_id FROM tm GROUP BY table_id ORDER BY count(*) DESC LIMIT 1").fetchone()[0]
    term_iter = db.execute("""SELECT table_id,label_hash,american,chinesesimp,chinesetrad,en_sha256
                             FROM tm WHERE american IS NOT NULL AND chinesesimp IS NOT NULL""")
    shapes = []
    for table, label, en_raw, hans_raw, hant_raw, digest in term_iter:
        en, hans, hant = clean(en_raw), clean(hans_raw), clean(hant_raw) or None
        explicit = (table, label) in typed
        source, confidence = f"data.rpf:{table}:{label}", 1.0
        aliases = ()
        if explicit:
            kind, expected = typed[(table, label)]
            if (en_raw, hans_raw) != (expected["en"], expected["zh-Hans"]):
                raise ValueError(f"official metadata conflicts with the hash alignment: {table}/{label}")
        elif table == main and label in WORLD_LABELS:
            expect, kind, aliases = WORLD_LABELS[label]
            if en != expect:
                continue
        elif table == main and label in WORLD_PHRASES:
            expect, zh, tw, kind, aliases = WORLD_PHRASES[label]
            if expect.casefold() not in en.casefold() or zh not in hans:
                continue
            en, hans, hant = expect, zh, tw if tw and tw in (hant or "") else None
            confidence = .99
        elif not TIME_MARK.search(en_raw):
            kind = name_type(en, hans, station_names)
            if kind:
                shapes.append((en, hans, hant, kind, table, label, digest,
                               normalized(en) in station_names))
            continue
        else:
            continue
        add_term(db, en, hans, hant, kind, "gta6_archive", source, table, label, digest, confidence, True)
        for alias in aliases:
            add_term(db, alias, hans, hant, kind, "gta6_archive", source, table, label, digest, .98, True)
        if kind == "episode" and (m := re.fullmatch(r"Episode #\d+\s*[-:]\s*(.+)", en)):
            ch = re.fullmatch(r"第\s*\d+\s*集\s*[:：]\s*(.+)", hans)
            if ch:
                add_term(db, m[1], ch[1], None, kind, "gta6_archive", source, table, label, digest, .97, True)
    supports = defaultdict(set)
    for en, hans, *_ in shapes:
        supports[normalized(en)].add(hans)
    counts = Counter((normalized(en), hans) for en, hans, *_ in shapes)
    for en, hans, hant, kind, table, label, digest, verified_station in shapes:
        stable = len(supports[normalized(en)]) == 1
        accepted = stable and (verified_station or counts[(normalized(en), hans)] >= 2)
        add_term(db, en, hans, hant, kind, "gta6_archive", f"data.rpf:{table}:{label}", table,
                 label, digest, .94 if verified_station else .89 if accepted else .65, accepted)


def build(args):
    archive = args.archive.resolve(strict=True)
    data_dir = args.exports / "text/data"
    index_file = args.work / "index/data.json"
    if archive.name != "data.rpf":
        raise ValueError("select the original data.rpf file")
    if not args.reuse_exports:
        if args.sixng is None:
            raise ValueError("pass --sixng PATH to extract localization")
        cmd = [str(args.sixng.resolve()), "--game", str(archive.parent), "--work", str(args.work.resolve()), "--quiet"]
        for extra in (["index", "--no-names", "data"], ["text", "data", "-o", str(args.exports.resolve())]):
            reply = subprocess.run(cmd + extra, text=True, check=True, capture_output=True)
            if not json.loads(reply.stdout).get("ok"):
                raise ValueError("SixNG did not complete " + extra[0])
    index = read_json(index_file)
    stat = archive.stat()
    if (index["size"], index["mtime"], Path(index["path"]).resolve()) != (stat.st_size, int(stat.st_mtime), archive):
        raise ValueError("the SixNG export index does not belong to this data.rpf")
    source_sha = archive_digest(archive)
    language = packs(archive, list(lines(data_dir / "index.jsonl")))
    en, hans, hant = [load_pack(data_dir, language[locale][2]) for locale in PICKS]
    for tab_set, sample in zip((en, hans, hant), TITLE_VALUES):
        if sum(tab.get(TITLE_LABEL) == sample for tab in tab_set.values()) != 1:
            raise ValueError(f"could not verify locale by the official title keyed {TITLE_LABEL}")
    zh_pairs, tw_pairs = pair_tables(en, hans), pair_tables(en, hant)
    args.database.parent.mkdir(parents=True, exist_ok=True)
    if args.database.exists():
        raise ValueError("choose a new output database to preserve existing learned terms")
    temp = args.database.with_suffix(".building.sqlite")
    if temp.exists():
        raise ValueError(f"a previous incomplete build exists: {temp}")
    with closing(sqlite3.connect(temp)) as db, db:
        db.executescript(SCHEMA)
        db.executescript("PRAGMA foreign_keys=ON;")
        db.executemany("INSERT INTO meta VALUES(?,?)", [
            ("archive", str(archive)), ("archive_sha256", source_sha), ("archive_bytes", str(stat.st_size)),
            ("language_packs", json.dumps({k: {"start": f"{language[k][0]:x}", "end": f"{language[k][1]:x}",
                                                "tables": len(language[k][2])} for k in PICKS})),
        ])
        for en_id, src in sorted(en.items()):
            zh_id, zh_method, n_zh = zh_pairs.get(en_id, (None, None, 0))
            tw_id, tw_method, n_tw = tw_pairs.get(en_id, (None, None, 0))
            zh, tw = hans.get(zh_id, {}), hant.get(tw_id, {})
            db.execute("INSERT INTO text_table VALUES(?,?,?,?,?,?,?,?)",
                       (en_id, en_id, zh_id, tw_id, zh_method, tw_method, n_zh, n_tw))
            db.executemany("INSERT INTO tm VALUES(?,?,?,?,?,?)",
                           ((en_id, key, src.get(key), zh.get(key), tw.get(key),
                             text_sha(src[key]) if key in src else None)
                            for key in sorted(src.keys() | zh.keys() | tw.keys())))
            search_rows = []
            for key, raw in src.items():
                entries = [raw] + TIME_MARK.split(raw) if TIME_MARK.search(raw) else [raw]
                for part, value in enumerate(entries):
                    tokens = words(value)
                    if len(tokens) >= 6 and len(set(tokens)) >= 5:
                        search_rows.append((" ".join(tokens), en_id, key, part))
            db.executemany("INSERT INTO phrase VALUES(?,?,?,?)", search_rows)
        terms_from_archive(db, list(lines(args.corpus / "resources.jsonl")) if args.corpus else [])
        if args.series_terms:
            for t in read_json(args.series_terms):
                add_term(db, t["en"], t["zh-Hans"], t.get("zh-Hant"), t["kind"],
                         "gta_series_official", t["source"], None, None,
                         text_sha(t["en"]), 1.0, True)
        summary = {
            "archive_sha256": source_sha,
            "table_alignment": [dict(zip(("target", "paired", "exact", "partial"), x)) for x in (
                ("chinesesimp", len(zh_pairs), sum(v[1] == "same_label_set" for v in zh_pairs.values()),
                 sum(v[1] == "unique_partial_label_set" for v in zh_pairs.values())),
                ("chinesetrad", len(tw_pairs), sum(v[1] == "same_label_set" for v in tw_pairs.values()),
                 sum(v[1] == "unique_partial_label_set" for v in tw_pairs.values())))],
            "rows": db.execute("SELECT count(*), count(american), count(chinesesimp), count(chinesetrad) FROM tm").fetchone(),
            "search_phrases": db.execute("SELECT count(*) FROM phrase").fetchone()[0],
            "terms": db.execute("""SELECT kind, count(distinct normalized),
                                   count(distinct case when accepted then normalized end)
                                   FROM term GROUP BY kind ORDER BY kind""").fetchall(),
        }
    temp.replace(args.database)
    summary_path = args.database.with_suffix(".summary.json")
    put_json(summary_path, summary)
    print(json.dumps(summary, ensure_ascii=False))


def connect(path, *, writable=False):
    return sqlite3.connect(path.resolve(strict=True).as_uri() + ("?mode=rw" if writable else "?mode=ro"), uri=True)


def glossary(db, text, audio_id=None, episode_title=None):
    haystack = " " + normalized(text) + " "
    episode = " " + normalized(episode_title or "") + " "
    grouped = defaultdict(list)
    for row in db.execute("""SELECT normalized,english,zh_hans,origin,confidence,source,kind
                           FROM term WHERE accepted=1 ORDER BY confidence DESC,english"""):
        if audio_id and row[3] == "model_generated" and f":{audio_id}:" in row[5]:
            continue
        if row[6] == "episode" and f" {row[0]} " not in episode:
            continue
        if f" {row[0]} " in haystack:
            grouped[row[0]].append(row)
    result = {}
    for matches in grouped.values():
        rank = min(PRIORITY[row[3]] for row in matches)
        top = [r for r in matches if PRIORITY[r[3]] == rank]
        # Do not pass a conflicting automatic glossary entry at the same priority.
        strongest = [r for r in top if r[4] == top[0][4]]
        if len({r[2] for r in strongest}) == 1:
            result[strongest[0][1]] = strongest[0][2]
    return result


def observe(db, rows, proposals, translated, model):
    """Record recurring suggestions; reuse only terms used consistently in the reviewed lines."""
    norms = {r["cue_id"]: f" {normalized(r['source_text'])} " for r in rows}
    added = 0
    for en, zh in proposals.items():
        key = normalized(en)
        if not key or not zh.strip() or len(key.split()) > 6 or len(zh) > 26:
            continue
        matches = [r for r in rows if f" {key} " in norms[r["cue_id"]]]
        if not matches or db.execute("SELECT 1 FROM term WHERE normalized=? AND accepted=1", (key,)).fetchone():
            continue
        use = sum(zh in translated[r["cue_id"]] for r in matches)
        accept = use >= 2 and use == len(matches)
        row = matches[0]
        before = db.total_changes
        add_term(db, en, zh, None, "game_term", "model_generated", model + ":" + row["cue_id"],
                 None, None, text_sha(row["source_text"]), .70 if accept else .45, accept)
        added += db.total_changes - before
    return added


def export_terms(args):
    with closing(connect(args.database)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM term ORDER BY normalized,origin,source")
        put_lines(args.out, (dict(row) for row in rows))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(required=True, dest="command")
    b = sub.add_parser("build")
    b.add_argument("archive", type=Path)
    b.add_argument("database", type=Path)
    b.add_argument("--sixng", type=Path)
    b.add_argument("--work", type=Path, required=True)
    b.add_argument("--exports", type=Path, required=True)
    b.add_argument("--reuse-exports", action="store_true")
    b.add_argument("--corpus", type=Path)
    b.add_argument("--series-terms", type=Path)
    e = sub.add_parser("export-terms")
    e.add_argument("database", type=Path)
    e.add_argument("out", type=Path)
    args = p.parse_args()
    {"build": build, "export-terms": export_terms}[args.command](args)


if __name__ == "__main__":
    main()
