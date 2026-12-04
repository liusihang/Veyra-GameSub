"""Propose cue edits and accept only words supported by fresh game audio."""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from difflib import SequenceMatcher
from math import isfinite
from statistics import median
import re
import unicodedata

_WORD = re.compile(r"[^\W_]+(?:['’‘ʼ＇][^\W_]+)*")
_FORMAT = re.compile(r"</?[A-Za-z][^>\n]*>|\{\\[^}\n]*\}")
_APOS = str.maketrans({"’":"'","‘":"'","ʼ":"'","＇":"'"})
_MIN_SIMILARITY = .90
_MIN_AUDIO_PROBABILITY = .70
_OFFSET_SLOP = 1.0
_ANCHOR_WINDOW = 10
_ANCHORS_PER_SIDE = 2


@dataclass(frozen=True, slots=True)
class _Word:
    norm: str
    raw: str
    start: int
    end: int
    audio_start: float | None = None
    audio_end: float | None = None
    probability: float | None = None


def _number(x):
    if isinstance(x,bool):
        return None
    try:
        n = float(x)
    except (ValueError,TypeError,OverflowError):
        return None
    return n if isfinite(n) else None


def _tokens(s, *, start=None, end=None, probability=None):
    if not isinstance(s,str):
        return []
    masked = _FORMAT.sub(lambda m: " "*len(m[0]),s)
    return [
        _Word(unicodedata.normalize("NFKC",m[0].translate(_APOS)).casefold(),
              s[m.start():m.end()],m.start(),m.end(),start,end,probability)
        for m in _WORD.finditer(masked)
    ]


def _stylistic(a,b):
    plain_a,plain_b = a.replace("'",""),b.replace("'","")
    if plain_a == plain_b:
        return True
    short,long = sorted((plain_a,plain_b),key=len)
    return short.endswith("in") and long==short+"g"


def _compare(cue_text, ref_text):
    cue_words, ref_words = _tokens(cue_text), _tokens(ref_text)
    if len(cue_words) != len(ref_words) or len(cue_words) < 5:
        return None
    old = tuple(w.norm for w in cue_words)
    new = tuple(w.norm for w in ref_words)
    diff = [i for i,(a,b) in enumerate(zip(old,new)) if a != b]
    if not 1 <= len(diff) <= 2 or any(_stylistic(old[i],new[i]) for i in diff):
        return None
    ratio = SequenceMatcher(None,old,new,autojunk=False).ratio()
    if ratio + 1e-10 < _MIN_SIMILARITY or 1.0-len(diff)/len(old) + 1e-10 < _MIN_SIMILARITY:
        return None
    return cue_words,ref_words,diff,ratio


def _one_reference(row):
    if row.get("status") not in ("exact","close"):
        return None
    span = row.get("reference_span")
    if not isinstance(span,(tuple,list)) or len(span)!=2:
        return None
    a,b = span
    if type(a) is int and type(b) is int and 0 <= a == b-1:
        return a
    return None


def _check_anchor(i, ref_i, offset, anchors, metrics):
    left = [a for a in anchors if i-_ANCHOR_WINDOW <= a[0] < i and a[1] < ref_i]
    right = [a for a in anchors if i < a[0] <= i+_ANCHOR_WINDOW and ref_i < a[1]]
    if len(left) < _ANCHORS_PER_SIDE or len(right) < _ANCHORS_PER_SIDE:
        return None
    local = left[-_ANCHORS_PER_SIDE:] + right[:_ANCHORS_PER_SIDE]
    center = median(a[2] for a in local)
    if abs(offset-center) > _OFFSET_SLOP or any(abs(a[2]-center) > _OFFSET_SLOP for a in local):
        return None
    if any(local[k][1] >= local[k+1][1] for k in range(len(local)-1)):
        return None
    for jump in metrics.get("offset_jumps",[]):
        before, after = jump.get("cue_before"),jump.get("cue_after")
        if type(before) is int and type(after) is int and before < local[-1][0] and after > local[0][0]:
            return None
    return round(center,3), [a[0] for a in local]


def proposals(cues, original, alignment):
    """Propose one-to-one edits; reference text is a transient memory input."""
    rows = alignment.get("cues",())
    metrics = alignment.get("metrics",{})
    users = Counter()
    for row in rows:
        span = row.get("reference_span")
        if (
            isinstance(span,(list,tuple)) and len(span)==2
            and all(type(x) is int for x in span)
            and 0 <= span[0] < span[1] <= len(original)
        ):
            users.update(range(*span))
    rows = sorted((r for r in rows if type(r.get("cue_index")) is int),key=lambda r:r["cue_index"])
    anchors = []
    for row in rows:
        i,ref_i = row["cue_index"],_one_reference(row)
        if (
            row.get("status")=="exact" and 0 <= i < len(cues)
            and ref_i is not None and ref_i < len(original) and users[ref_i]==1
        ):
            offset = _number(row.get("offset_seconds"))
            if offset is not None and row.get("score")==1.0:
                anchors.append((i,ref_i,offset))
    result = []
    for row in rows:
        if row.get("status") != "close":
            continue
        i,ref_i = row["cue_index"],_one_reference(row)
        if not 0 <= i < len(cues) or ref_i is None or ref_i >= len(original) or users[ref_i]!=1:
            continue
        a,b,a_text = cues[i]
        _,b_text = original[ref_i]
        offset = _number(row.get("offset_seconds"))
        check = _check_anchor(i,ref_i,offset,anchors,metrics) if offset is not None else None
        comparison = _compare(a_text,b_text) if check is not None else None
        if comparison is None:
            continue
        _,_,diff,score = comparison
        offset_center,anchor_indexes = check
        result.append(dict(
            cue_index=i,reference_index=ref_i,score=round(score,4),
            original_text=a_text,reference_text=b_text,
            cue_start_seconds=a,cue_end_seconds=b,changed_positions=diff,
            neighbor_anchor_indices=anchor_indexes,neighbor_offset_seconds=offset_center,
            reason="one-to-one lexical substitution with a stable local release-to-game offset",
        ))
    return result


def _audio_tokens(audio_asr):
    if isinstance(audio_asr,str):
        return _tokens(audio_asr),None
    if not isinstance(audio_asr,Mapping):
        return [],None
    if "words" not in audio_asr:
        return _tokens(audio_asr.get("text")),None
    out = []
    for row in audio_asr.get("words") or ():
        if not isinstance(row,Mapping):
            return [],None
        word = row.get("word",row.get("text",""))
        out.extend(_tokens(word,start=_number(row.get("start")),end=_number(row.get("end")),
                           probability=_number(row.get("probability",row.get("prob")))))
    return out,_number(audio_asr.get("origin_seconds"))


def _occurrences(wanted, actual):
    return [i for i in range(len(actual)-len(wanted)+1) if wanted==actual[i:i+len(wanted)]]


def _case_match(word, before):
    if before.isupper() and len(before)>1:
        return word.upper()
    if before.islower():
        return word.lower()
    if before[:1].isupper():
        return word[:1].upper()+word[1:]
    return word


def confirm(proposal,audio_asr):
    """Use independently decoded text or word records to verify every substitution.

    Word records support clip-relative start/end with an optional origin_seconds.
    Corrected wording comes from the new game ASR; all surrounding cue text and
    formatting remain unchanged. No provider text is returned on rejection.
    """
    def reject(reason):
        return dict(accepted=False,corrected_text=None,reason=reason)

    a_text,b_text = proposal.get("original_text"),proposal.get("reference_text")
    comparison = _compare(a_text,b_text)
    if comparison is None:
        return reject("proposal is not a small one-to-one substitution")
    a,b,diff,_ = comparison
    audio,origin = _audio_tokens(audio_asr)
    if not audio:
        return reject("missing independent audio ASR")
    old,new = tuple(w.norm for w in a),tuple(w.norm for w in b)
    observed = tuple(w.norm for w in audio)
    hits = _occurrences(new,observed)
    if len(hits) != 1:
        return reject("new wording not uniquely present with full cue context")
    if _occurrences(old,observed):
        return reject("new ASR also contains the previous wording")
    supported = [audio[hits[0]+p] for p in diff]
    probs = [w.probability for w in supported if w.probability is not None]
    probability_present = any(w.probability is not None for w in audio)
    if probability_present and (len(probs)!=len(diff) or min(probs)<_MIN_AUDIO_PROBABILITY):
        return reject("a changed audio word has low or missing confidence")
    cue_start = _number(proposal.get("cue_start_seconds"))
    cue_end = _number(proposal.get("cue_end_seconds"))
    timing_checked = origin is not None and cue_start is not None and cue_end is not None
    if timing_checked:
        if cue_end < cue_start:
            return reject("invalid game cue interval")
        if any(
            w.audio_start is None or w.audio_end is None or w.audio_start>w.audio_end
            or not cue_start-.35 <= origin+(w.audio_start+w.audio_end)/2 <= cue_end+.35
            for w in supported
        ):
            return reject("changed word may be outside the game cue")
    edited = a_text
    for pos,w in reversed(list(zip(diff,supported))):
        old_word = a[pos]
        replacement = _case_match(w.raw,old_word.raw)
        edited = edited[:old_word.start]+replacement+edited[old_word.end:]
    if tuple(w.norm for w in _tokens(edited)) != new:
        return reject("word splice did not preserve the confirmed context")
    return dict(
        accepted=True,corrected_text=edited,
        reason="independent game ASR uniquely supports every changed word in the full cue",
        changed_word_count=len(diff),context_word_count=len(new),timing_checked=timing_checked,
        min_changed_probability=round(min(probs),3) if probs else None,
    )


def confirm_local(proposal,audio_asr):
    """Confirm the contested word with two unchanged words on each side.

    Used for a separate review of rejected full-cue confirmations. Each exact,
    contiguous acoustic window must occur once, must support the replacement
    at confidence >= .80, and must place the word inside the original cue.
    """
    def reject(reason):
        return dict(accepted=False,corrected_text=None,reason=reason)

    a_text,b_text = proposal.get("original_text"),proposal.get("reference_text")
    comparison = _compare(a_text,b_text)
    if comparison is None:
        return reject("proposal is not a small one-to-one substitution")
    a,b,diff,_ = comparison
    old,new = tuple(w.norm for w in a),tuple(w.norm for w in b)
    audio,origin = _audio_tokens(audio_asr)
    cue_start = _number(proposal.get("cue_start_seconds"))
    cue_end = _number(proposal.get("cue_end_seconds"))
    if not audio or origin is None or cue_start is None or cue_end is None or cue_end<=cue_start:
        return reject("local verification requires timed independent game ASR and a valid cue")
    observed = tuple(w.norm for w in audio)
    patch = []
    mapped = {}
    for pos in diff:
        left,right = pos-2,pos+3
        if left < 0 or right > len(new) or any(left <= other < right for other in diff if other!=pos):
            return reject("replacement lacks two unchanged cue words on each side")
        matches = _occurrences(new[left:right],observed)
        if len(matches)!=1 or _occurrences(old[left:right],observed):
            return reject("new five-word audio context is absent, repeated, or conflicts with the old context")
        lo = matches[0]
        word = audio[lo+2]
        if word.probability is None or word.probability < .8:
            return reject("changed local audio word has low or missing confidence")
        if (
            word.audio_start is None or word.audio_end is None or word.audio_start>word.audio_end
            or not cue_start <= origin+(word.audio_start+word.audio_end)/2 <= cue_end
        ):
            return reject("changed local audio word is outside the game cue")
        for k in range(left,right):
            sound_k = lo+k-left
            if k in mapped and mapped[k]!=sound_k:
                return reject("local contexts disagree on shared neighboring words")
            mapped[k]=sound_k
        patch.append((pos,word))
    chronological = [mapped[k] for k in sorted(mapped)]
    if any(x>=y for x,y in zip(chronological,chronological[1:])):
        return reject("local contexts are out of audio order or overlap inconsistently")
    edited = a_text
    for pos,word in reversed(patch):
        old_word = a[pos]
        replacement = _case_match(word.raw,old_word.raw)
        edited = edited[:old_word.start]+replacement+edited[old_word.end:]
    if tuple(w.norm for w in _tokens(edited)) != new:
        return reject("word splice did not preserve the proposed wording")
    return dict(
        accepted=True,corrected_text=edited,
        reason="independent game ASR uniquely supports each changed word with two unchanged words on both sides",
        changed_word_count=len(diff),context_word_count=len(mapped),timing_checked=True,
        min_changed_probability=round(min(w.probability for _,w in patch),3),
        confirmation_method="local_context",
    )


def _short_compare(cue_text, ref_text):
    cue_words,ref_words = _tokens(cue_text),_tokens(ref_text)
    n = len(cue_words)
    if len(ref_words)!=n or not 5 <= n <= 9:
        return None
    old = tuple(w.norm for w in cue_words)
    new = tuple(w.norm for w in ref_words)
    diff = [i for i,(a,b) in enumerate(zip(old,new)) if a!=b]
    if len(diff)!=1:
        return None
    pos = diff[0]
    if not 2 <= pos < n-2 or _stylistic(old[pos],new[pos]):
        return None
    ratio = SequenceMatcher(None,old,new,autojunk=False).ratio()
    if ratio + 1e-10 < .8:
        return None
    return cue_words,ref_words,pos,ratio


def proposals_short(cues,original,alignment):
    """Offer one interior replacement only in five-to-nine-word cues."""
    rows = sorted((r for r in alignment.get("cues",()) if type(r.get("cue_index")) is int),
                  key=lambda r:r["cue_index"])
    metrics = alignment.get("metrics",{})
    users = Counter()
    for row in rows:
        span = row.get("reference_span")
        if (
            isinstance(span,(list,tuple)) and len(span)==2
            and all(type(x) is int for x in span)
            and 0 <= span[0] < span[1] <= len(original)
        ):
            users.update(range(*span))
    anchors = []
    for row in rows:
        i = row["cue_index"]
        j = _one_reference(row)
        offset = _number(row.get("offset_seconds"))
        if (0 <= i < len(cues) and row.get("status")=="exact" and row.get("score")==1.0
                and j is not None and j < len(original) and users[j]==1 and offset is not None):
            anchors.append((i,j,offset))
    result = []
    for row in rows:
        if row.get("status") not in ("close","review"):
            continue
        i,j = row["cue_index"],_one_reference({**row,"status":"close"})
        if not 0 <= i < len(cues) or j is None or j>=len(original) or users[j]!=1:
            continue
        a,b,cue_text = cues[i]
        _,ref_text = original[j]
        comparison = _short_compare(cue_text,ref_text)
        offset = _number(row.get("offset_seconds"))
        if comparison is None or offset is None:
            continue
        check = _check_anchor(i,j,offset,anchors,metrics)
        if check is None:
            continue
        cue_words,_,pos,score = comparison
        center,neighbors = check
        result.append(dict(
            cue_index=i,reference_index=j,score=round(score,4),
            original_text=cue_text,reference_text=ref_text,
            cue_start_seconds=a,cue_end_seconds=b,changed_positions=[pos],
            neighbor_anchor_indices=neighbors,neighbor_offset_seconds=center,
            short_word_count=len(cue_words),
            reason="one interior lexical substitution in a short cue with stable neighboring timing anchors",
        ))
    return result


def confirm_short(proposal,audio_asr):
    """Require unique five-word game context with a high-confidence new word."""
    def reject(reason):
        return dict(accepted=False,corrected_text=None,reason=reason)

    a_text,b_text = proposal.get("original_text"),proposal.get("reference_text")
    comparison = _short_compare(a_text,b_text)
    if comparison is None:
        return reject("proposal is not one interior substitution in a 5–9 word cue")
    a,b,pos,_ = comparison
    old,new = tuple(w.norm for w in a),tuple(w.norm for w in b)
    audio,origin = _audio_tokens(audio_asr)
    cue_start = _number(proposal.get("cue_start_seconds"))
    cue_end = _number(proposal.get("cue_end_seconds"))
    if not audio or origin is None or cue_start is None or cue_end is None or cue_end<=cue_start:
        return reject("short cue verification requires timed independent game ASR and a valid cue")
    observed = tuple(w.norm for w in audio)
    left,right = pos-2,pos+3
    matches = _occurrences(new[left:right],observed)
    if len(matches)!=1 or _occurrences(old[left:right],observed):
        return reject("new five-word audio context is absent, repeated, or conflicts with the old context")
    word = audio[matches[0]+2]
    if word.probability is None or word.probability < .85:
        return reject("changed short-cue audio word has low or missing confidence")
    if (
        word.audio_start is None or word.audio_end is None or word.audio_start>word.audio_end
        or not cue_start <= origin+(word.audio_start+word.audio_end)/2 <= cue_end
    ):
        return reject("changed short-cue audio word is outside the game cue")
    old_word = a[pos]
    edited = a_text[:old_word.start]+_case_match(word.raw,old_word.raw)+a_text[old_word.end:]
    if tuple(w.norm for w in _tokens(edited)) != new:
        return reject("word splice did not preserve the proposed wording")
    return dict(
        accepted=True,corrected_text=edited,
        reason="independent game ASR uniquely supports the short-cue replacement with two unchanged words on both sides",
        changed_word_count=1,context_word_count=5,timing_checked=True,
        min_changed_probability=round(word.probability,3),confirmation_method="short_context",
    )
