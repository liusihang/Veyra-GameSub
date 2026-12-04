"""Text anchors for game ASR against timed releases. Never returns lyric text."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from difflib import SequenceMatcher
from html import unescape
from math import isfinite
from statistics import median
import re
import unicodedata

_TAG = re.compile(r"<[^>]+>")
_APOSTROPHES = str.maketrans(dict.fromkeys("'’‘ʼ`＇", None))
_UNSUPPORTED = re.compile(r"\s+")
_NONWORDS = frozenset(("instrumental", "music", "laughter", "applause", "inaudible", "unintelligible"))
_CREDITS = re.compile(r"^(?:作词|作詞|作曲|编曲|編曲|原唱|翻译|翻譯|translator|lyrics by|composed by|written by)\s*[:：]", re.I)
_CJK = (
    (0x3040, 0x30FF), (0x3400, 0x9FFF), (0xAC00, 0xD7A3),
    (0xF900, 0xFAFF), (0x20000, 0x2FA1F), (0x30000, 0x323AF),
)
_GROUPS = ((1, 1), (1, 2), (1, 3), (1, 4), (2, 1), (3, 1))


def _tokens(s):
    s = _TAG.sub("", unescape(s)).strip()
    if _CREDITS.match(s) or s.strip("()[]♪♫♬ ").casefold() in _NONWORDS:
        return ()
    s = unicodedata.normalize("NFKD", s.casefold().translate(_APOSTROPHES))
    buf = []
    out = []
    for ch in s:
        if unicodedata.combining(ch):
            if buf and "LATIN" not in unicodedata.name(buf[-1], ""):
                buf.append(ch)
            continue
        if ch.isalnum():
            code = ord(ch)
            if any(low <= code <= high for low, high in _CJK):
                if buf:
                    out.append("".join(buf))
                    buf.clear()
                out.append(ch)
            else:
                buf.append(ch)
        elif buf:
            out.append("".join(buf))
            buf.clear()
    if buf:
        out.append("".join(buf))
    return tuple(out)


@dataclass(slots=True)
class _Phrase:
    tokens: tuple[str, ...]
    words: frozenset[str]
    fused: str

    @classmethod
    def make(cls, tokens):
        return cls(tokens, frozenset(tokens), "".join(tokens))


@dataclass(slots=True)
class _Edge:
    i: int
    j: int
    ni: int
    nj: int
    score: float
    gain: float
    exact: bool


def _finite(x):
    return isinstance(x, (int,float)) and not isinstance(x,bool) and isfinite(x)


def _check(cues, lines, translations):
    for i,row in enumerate(cues):
        if len(row) != 3 or not all(map(_finite,row[:2])) or row[0] < 0 or row[1] < row[0] or not isinstance(row[2],str):
            raise ValueError(f"invalid cue at {i}")
        if i and row[0] < cues[i-1][0]:
            raise ValueError(f"nonmonotonic cue at {i}")
    for kind, data in (("original", lines), ("translation", translations)):
        for i,row in enumerate(data):
            if len(row) != 2 or not _finite(row[0]) or row[0] < 0 or not isinstance(row[1],str):
                raise ValueError(f"invalid {kind} line at {i}")
            if i and row[0] < data[i-1][0]:
                raise ValueError(f"nonmonotonic {kind} line at {i}")


def _phrases(rows, index, max_window):
    tokens = [_tokens(r[index]) for r in rows]
    result = {}
    for k in range(1, max_window + 1):
        for i in range(len(rows)-k+1):
            selected = tokens[i:i+k]
            if any(not t for t in selected):
                continue
            if k > 1:
                # Never merge cues across a long pause; cuts can appear here.
                if k > 1 and any(
                    (rows[x+1][0] - rows[x][1 if index == 2 else 0]) > (3.5 if index == 2 else 10)
                    for x in range(i, i+k-1)
                ):
                    continue
            result[i,k] = _Phrase.make(tuple(w for t in selected for w in t))
    return result


def _compare(a, b, grouped):
    if a.tokens == b.tokens:
        return 1., True
    # Spelling, word segmentation and common transcription differences.
    na, nb = len(a.fused), len(b.fused)
    if not na or not nb:
        return 0., False
    if a.fused == b.fused:
        return .97, False
    if min(na, nb) < 6 or min(na, nb) / max(na, nb) < (.57 if not grouped else .68):
        return 0., False
    shared = len(a.words & b.words)
    if not shared and len(a.tokens)+len(b.tokens) >= 5:
        return 0., False
    a_seq = SequenceMatcher(None, a.fused, b.fused, autojunk=False)
    if a_seq.quick_ratio() < .72:
        return 0., False
    chars = a_seq.ratio()
    words = SequenceMatcher(None, a.tokens, b.tokens, autojunk=False).ratio()
    score = .73*chars + .27*words
    if shared == 0 and score < .80:
        return 0., False
    if score < (.77 if grouped else .68):
        return 0., False
    return score, False


def _options(cues, lines):
    cph = _phrases(cues, 2, 3)
    rph = _phrases(lines, 1, 4)
    options = {}
    for a, b in _GROUPS:
        for i in range(len(cues)-a+1):
            c = cph.get((i,a))
            if not c:
                continue
            for j in range(len(lines)-b+1):
                r = rph.get((j,b))
                if not r:
                    continue
                score, exact = _compare(c, r, a+b > 2)
                if score <= 0:
                    continue
                # Common very short utterances can't drive the alignment.
                length = min(len(c.fused),len(r.fused))
                informative = min(1.,.20 + length/22)
                gain = (score-.58) * (1. + .52*(a+b-2)) * informative
                if exact:
                    gain += .07 * informative
                if a + b > 2:
                    gain -= .024 * (a+b-2)
                if gain <= .018:
                    continue
                options.setdefault((i,j),[]).append(_Edge(i,j,i+a,j+b,score,gain,exact))
    return options


def _choose(cues, lines, options):
    n, m = len(cues), len(lines)
    forward = [[0.0 for _ in range(m+1)] for _ in range(n+1)]
    prev = [[None for _ in range(m+1)] for _ in range(n+1)]
    for i in range(n+1):
        for j in range(m+1):
            value = forward[i][j]
            if i < n and (prev[i+1][j] is None or value > forward[i+1][j] + 1e-10):
                forward[i+1][j] = value
                prev[i+1][j] = (i,j,None)
            if j < m and (prev[i][j+1] is None or value > forward[i][j+1] + 1e-10):
                forward[i][j+1] = value
                prev[i][j+1] = (i,j,None)
            for edge in options.get((i,j), ()):
                gain = value + edge.gain
                if gain > forward[edge.ni][edge.nj] + 1e-10:
                    forward[edge.ni][edge.nj] = gain
                    prev[edge.ni][edge.nj] = (i,j,edge)
    reverse = [[0.0 for _ in range(m+1)] for _ in range(n+1)]
    for i in range(n,-1,-1):
        for j in range(m,-1,-1):
            values = [reverse[i+1][j] if i < n else 0., reverse[i][j+1] if j < m else 0.]
            values.extend(e.gain+reverse[e.ni][e.nj] for e in options.get((i,j), ()))
            reverse[i][j] = max(values)
    chosen = {}
    i,j = n,m
    while i or j:
        pi,pj,edge = prev[i][j]
        if edge is not None:
            for k in range(edge.i,edge.ni):
                chosen[k] = edge
        i,j = pi,pj
    alternatives = {}
    overall = forward[n][m]
    for path in options.values():
        for e in path:
            score = forward[e.i][e.j] + e.gain + reverse[e.ni][e.nj]
            if overall-score > .125 + 1e-10:
                continue
            for k in range(e.i,e.ni):
                selected = chosen.get(k)
                if selected is None:
                    continue
                if e.nj <= selected.j or selected.nj <= e.j:
                    alternatives.setdefault(k, []).append((round(overall-score,4),e.j,e.nj))
    return chosen, alternatives


def _translations(original, translations):
    """Join only near-equal source/translation timestamps, avoiding cross-line guesses."""
    const = .36
    ots = [row[0] for row in original]
    tts = [row[0] for row in translations]
    result = {}
    for j,t in enumerate(tts):
        lo = bisect_left(ots, t-const)
        hi = bisect_right(ots, t+const)
        if lo == hi:
            continue
        candidates = sorted((abs(ots[i]-t),i) for i in range(lo,hi))
        if len(candidates) > 1 and candidates[1][0]-candidates[0][0] < .075:
            continue
        if not _tokens(translations[j][1]):
            continue
        result.setdefault(candidates[0][1], []).append(j)
    return result


def align(cues, original, translation):
    """Compute monotonic lexical evidence; title or timestamps alone cannot qualify cue matches.

    Indexes are zero-based; paired spans use an exclusive end. Timings and
    scores are diagnostic data, not corrections to the game subtitles.
    """
    _check(cues, original, translation)
    options = _options(cues, original)
    chosen, alternatives = _choose(cues, original, options)
    t_index = _translations(original, translation)
    result = []
    anchors = []
    counts = dict.fromkeys(("exact", "close", "review", "ambiguous", "unmatched"),0)
    for i, cue in enumerate(cues):
        entry = dict(cue_index=i, status="unmatched", score=None, reference_span=None,
                     reference_times=None, translation_indices=[], offset_seconds=None,
                     reason="no compatible lexical match")
        e = chosen.get(i)
        if e is not None:
            entry["score"] = round(e.score,4)
            if i in alternatives:
                entry.update(status="ambiguous",reason="competing reference passages",
                             alternative_reference_spans=[list(p[1:]) for p in sorted(set(alternatives[i]))[:8]])
            else:
                is_group = e.ni-e.i + e.nj-e.j > 2
                seconds = [original[e.j][0],original[e.nj-1][0]]
                refs = [t for lo in range(e.j,e.nj) for t in t_index.get(lo, ())]
                delta = round(cues[e.i][0]-seconds[0],3)
                words = _tokens(cue[2])
                strong = len(words) >= 2 and len("".join(words)) >= 6
                if e.exact and not is_group and strong:
                    status, reason = "exact", "normalized source text agrees"
                elif (e.exact or e.score >= .86) and strong:
                    status, reason = "close", "split or merged source units" if is_group else "minor lexical differences"
                else:
                    status, reason = "review", "short cue" if not strong else "lexical differences need manual review"
                entry.update(status=status, reason=reason, reference_span=[e.j,e.nj],
                             reference_times=seconds, translation_indices=refs, offset_seconds=delta)
                if i == e.i and status in ("exact","close"):
                    anchors.append((i,e.j,delta))
        counts[entry["status"]] += 1
        result.append(entry)
    frames = [a[2] for a in anchors]
    mid = median(frames) if frames else None
    offsets = []
    for before, after in zip(anchors, anchors[1:]):
        delta = after[2] - before[2]
        if abs(delta) >= 3.0:
            offsets.append(dict(cue_before=before[0],cue_after=after[0],
                                reference_before=before[1],reference_after=after[1],
                                offset_change_seconds=round(delta,3)))
    metrics = dict(cue_count=len(cues),reference_line_count=len(original),
                   translation_line_count=len(translation), counts=counts,
                   translation_linked_cues=sum(bool(r["translation_indices"]) and r["status"] in ("exact","close") for r in result),
                   offset_median_seconds=round(mid,3) if mid is not None else None,
                   offset_mad_seconds=round(median(abs(f-mid) for f in frames),3) if frames else None,
                   offset_jumps=offsets)
    return dict(cues=result,metrics=metrics)
