"""Episode configuration, language grouping, and speaker timing."""
from bisect import bisect_right
from dataclasses import dataclass
import json
from pathlib import Path
import re

from translation_srt import parse_srt

FPS = 30
SPECIAL = {"theme", "neutral", "tail"}
DASH = r"(?:——|[—–-])"
TURN_START = re.compile(rf"^{DASH}\s*")
TURN_BOUNDARY = re.compile(rf"(?:(?<=\s)|(?<=[。？！.!?…])){DASH}\s*(?=[^\s—–-])")
HAN = re.compile(r"[\u3400-\u9fff\U00020000-\U0002ffff]")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def seconds(stamp):
    h, m, s, ms = map(int, re.split(r"[:,]", stamp))
    return h * 3600 + m * 60 + s + ms / 1000


def languages(text, split_at=None):
    lines = text.splitlines()
    if split_at is None:
        chinese = [i for i, s in enumerate(lines) if HAN.search(s)]
        split_at = (chinese[-1] + 1 if len(lines) > 2 and chinese
                    and chinese[-1] < len(lines) - 1 else len(lines) // 2)
    if not 0 < split_at < len(lines):
        raise ValueError("Expected a Chinese block followed by an English block")
    return "\n".join(lines[:split_at]), "\n".join(lines[split_at:])


def split_turns(text):
    """A line-leading dash plus one turn boundary, excluding mid-word interruptions."""
    start = TURN_START.match(text)
    if not start:
        return None
    rest = text[start.end():]
    boundaries = list(TURN_BOUNDARY.finditer(rest))
    # Explicitly marked new lines take precedence over an inline em dash.
    line_breaks = [m for m in boundaries if "\n" in rest[:m.start()] and not rest[:m.start()].rsplit("\n", 1)[1].strip()]
    boundaries = line_breaks or boundaries
    if len(boundaries) != 1:
        return None
    boundary = boundaries[0]
    pair = rest[:boundary.start()].strip(), rest[boundary.end():].strip()
    return pair if all(pair) else None


@dataclass(frozen=True)
class Turn:
    role: str
    zh: str
    en: str


@dataclass(frozen=True)
class Cue:
    number: str
    start: float
    end: float
    zh: str
    en: str
    turns: tuple[Turn, ...]

    @property
    def switch(self):
        # A combined SRT cue marks the order but has no separate word timestamps.
        # Its midpoint is the default speaker-gate change, not a transcription edit.
        return round((self.start + self.end) / 2, 6) if len(self.turns) == 2 else self.start


class Episode:
    def __init__(self, path, override_show=None):
        self.path = Path(path).resolve()
        self.config = cfg = read_json(self.path)
        show_path = self.path.parent / cfg["show"] if override_show is None else Path(override_show)
        self.show_path = show_path.resolve()
        self.show = read_json(self.show_path)
        self.speakers = {s["id"]: s for s in self.show["speakers"]}
        if not 1 <= len(self.speakers) <= 3 or len(self.speakers) != len(self.show["speakers"]):
            raise ValueError("Show must supply 1–3 distinct speaker IDs")
        if self.speakers.keys() & (SPECIAL | {"both"}):
            raise ValueError("Speaker IDs overlap reserved roles")
        self.default_role = self.show.get("default_speaker",
                                          next(iter(self.speakers)) if len(self.speakers) == 1 else "neutral")
        if self.default_role not in self.speakers.keys() | SPECIAL:
            raise ValueError(f"Unknown default_speaker: {self.default_role}")
        self.srt = self.asset("srt")
        self.audio = self.asset("audio" if cfg.get("audio") else "wav")
        self.chapters = cfg.get("chapters", [])
        self.notes = cfg.get("notes", [])
        self.chapter_starts = self.check_intervals(self.chapters)
        self.note_starts = self.check_intervals(self.notes, have_end=True)
        self.slot_segments = self.parse_slot_segments(cfg.get("slot_segments", []))
        raw_roles = read_json(self.asset("roles_json")) if cfg.get("roles_json") else {}
        overrides = cfg.get("role_overrides", {})
        orders = cfg.get("dual_cue_order", {})
        confidence = cfg.get("role_confidence")
        raw_cues = parse_srt(self.srt.read_text(encoding="utf-8-sig"))
        if not raw_cues:
            raise ValueError("No cues in SRT")
        self.cues = []
        for raw in raw_cues:
            n = raw.number
            a, b = map(seconds, raw.timecode.split(" --> "))
            zh, en = languages(raw.text, cfg.get("srt_split_at"))
            entry = raw_roles.get(n, {})
            entry = {"role": entry} if isinstance(entry, str) else entry
            role = entry.get("role", self.default_role)
            scores = entry.get("similarity")
            if confidence and scores and role in self.speakers:
                first, second = sorted(scores, reverse=True)[:2]
                if first < confidence["minimum_peak"] or first - second < confidence["minimum_margin"]:
                    role = "neutral"
            role = overrides.get(n, role)
            zh_pair, en_pair = split_turns(zh), split_turns(en)
            order = orders.get(n, entry.get("speakers"))
            inferred_dual = role == "both" or (len(self.speakers) == 2 and n in raw_roles
                                              and n not in overrides and role not in {"theme", "tail"})
            if zh_pair and en_pair and (order or inferred_dual):
                pair = order or list(self.speakers)[:2]
                if len(pair) != 2 or len(set(pair)) != 2 or not set(pair) <= self.speakers.keys():
                    raise ValueError(f"Cue {n}: two distinct channel IDs required")
                turns = tuple(Turn(*v) for v in zip(pair, zh_pair, en_pair, strict=True))
            else:
                if role == "both" or order is not None:
                    raise ValueError(f"Cue {n}: marked for two speakers but dialogue markers do not split both languages")
                if role not in self.speakers.keys() | SPECIAL:
                    raise ValueError(f"Cue {n}: unknown role {role!r} for {self.show_path.name}")
                turns = (Turn(role, zh, en),)
            if b <= a:
                raise ValueError(f"Cue {n}: non-positive duration")
            self.cues.append(Cue(n, a, b, zh, en, turns))
        actual_ids = {c.number for c in self.cues}
        if missing := (overrides.keys() | orders.keys()) - actual_ids:
            raise ValueError(f"Overrides refer to absent cue IDs: {sorted(missing)}")
        if self.cues != sorted(self.cues, key=lambda c: c.start):
            raise ValueError("SRT cues must be ordered by start")
        self.starts = [c.start for c in self.cues]
        self.max_duration = max(c.end - c.start for c in self.cues)

    def asset(self, key):
        return (self.path.parent / self.config[key]).resolve()

    @staticmethod
    def check_intervals(items, have_end=False):
        starts = [row["start"] for row in items]
        if starts != sorted(set(starts)) or any(a < 0 for a in starts):
            raise ValueError("Chapters and notes must have increasing nonnegative starts")
        if have_end:
            ends = [row["end"] for row in items]
            if any(b <= a for a, b in zip(starts, ends)) or any(b > a for b, a in zip(ends, starts[1:])):
                raise ValueError("Notes must have positive durations and cannot overlap")
        return starts

    def parse_slot_segments(self, items):
        by_slot = {k: [] for k in self.speakers}
        for row in items:
            slot = row["slot"]
            if slot not in self.speakers:
                raise ValueError(f"slot_segments refers to unknown slot: {slot!r}")
            a, b = float(row["start"]), float(row["end"])
            if b <= a or a < 0:
                raise ValueError(f"Invalid slot_segment interval: {row!r}")
            by_slot[slot].append(row)
        result = {}
        for slot, rows in by_slot.items():
            rows.sort(key=lambda r: r["start"])
            for prev, nxt in zip(rows, rows[1:]):
                if prev["end"] > nxt["start"] + 1e-6:
                    raise ValueError(f"Overlapping slot_segments for {slot!r}: {prev} vs {nxt}")
            result[slot] = ([r["start"] for r in rows], rows)
        return result

    def slot_info(self, role, t):
        base = self.speakers[role]
        starts, rows = self.slot_segments.get(role, ([], []))
        i = bisect_right(starts, t) - 1
        if i >= 0 and t < rows[i]["end"]:
            row = rows[i]
            name = row.get("name", base["name"])
            label = row.get("channel_label", base["channel_label"])
            initial = row.get("initial", name[0] if name else base.get("initial", "?"))
            dlabel = row.get("dialogue_label", f"{label} · {name}" if label else name)
            return name, label, initial, dlabel
        return base["name"], base["channel_label"], base.get("initial", base["name"][0]), base["name"]

    def scene(self, t):
        newest = bisect_right(self.starts, t) - 1
        older = max(0, bisect_right(self.starts, t - self.max_duration) - 1)
        living = [c for i in range(newest, older - 1, -1) if t < (c := self.cues[i]).end]
        if not living:
            return (), None, ()
        current, *previous = living
        if len(current.turns) == 2:
            return current.turns, current.turns[int(t + 1e-9 >= current.switch)].role, (current.number,)
        if current.turns[0].role in self.speakers:
            for cue in previous:
                if (len(cue.turns) == 1 and cue.turns[0].role in self.speakers
                        and cue.turns[0].role != current.turns[0].role):
                    return cue.turns + current.turns, current.turns[0].role, (cue.number, current.number)
        return current.turns, current.turns[0].role, (current.number,)
