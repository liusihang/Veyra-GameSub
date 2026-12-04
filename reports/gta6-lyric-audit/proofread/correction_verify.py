"""Verify local ASR patch integrity without receiving or storing lyric references."""
from hashlib import sha256
import math
import unicodedata

from run import parse_srt

MAX_EDIT_RATIO = .30


def _body_hash(text):
    return sha256(text.encode('utf-8')).hexdigest()


def _normalized(text):
    return ' '.join(unicodedata.normalize('NFKC',text).casefold().split())


def _east_asian_projection(text):
    keys = ('CJK','IDEOGRAPH','HIRAGANA','KATAKANA','HANGUL','BOPOMOFO','KANGXI')
    return ''.join(c for c in text if any(k in unicodedata.name(c,'') for k in keys))


def _within_edits(left, right, cap):
    """Whether character Levenshtein distance is within the stated limit."""
    if abs(len(left)-len(right)) > cap:
        return False
    prev = {j:j for j in range(min(len(right),cap)+1)}
    stop = cap + 1
    for i,a in enumerate(left,1):
        current = {0:i} if i <= cap else {}
        for j in range(max(1,i-cap),min(len(right),i+cap)+1):
            current[j] = min(prev.get(j,stop)+1,current.get(j-1,stop)+1,
                             prev.get(j-1,stop)+(a!=right[j-1]))
        if not current or min(current.values())>cap:
            return False
        prev = current
    return prev.get(len(right),stop) <= cap


def _ensure(condition, detail):
    if not condition:
        raise ValueError(detail)


def verify(before_bytes, after_bytes, changes, duration):
    """Check declared cue edits. The hashes are over run.parse_srt's UTF-8 bodies."""
    _ensure(type(duration) in (int,float) and math.isfinite(duration) and duration>0,
            'duration must be a positive finite number')
    _ensure(isinstance(changes,list),'changes must be a metadata list')
    before = parse_srt(before_bytes,duration)
    after = parse_srt(after_bytes,duration)
    _ensure(len(before)==len(after),'SRT cue count changed')
    metadata = {}
    for row in changes:
        _ensure(isinstance(row,dict),'change record must be a metadata dictionary')
        cue = row.get('cue')
        _ensure(type(cue) is int and 1<=cue<=len(before),'change record has invalid cue number')
        _ensure(cue not in metadata,f'duplicate change record at cue {cue}')
        _ensure(not ({'before_text','after_text','original_text','translation','lyrics'}&row.keys()),
                f'raw lyric text in change metadata at cue {cue}')
        metadata[cue] = row

    actual = 0
    for cue,(old,new) in enumerate(zip(before,after,strict=True),1):
        _ensure(old[:2]==new[:2],f'SRT timing differs at cue {cue}')
        old_body,new_body = old[2],new[2]
        if old_body==new_body:
            _ensure(cue not in metadata,f'marked cue is unchanged: {cue}')
            continue
        _ensure(cue in metadata,f'unmarked cue body changed: {cue}')
        data = metadata[cue]
        _ensure(data.get('before_text_sha256')==_body_hash(old_body),f'old cue digest differs at {cue}')
        _ensure(data.get('after_text_sha256')==_body_hash(new_body),f'new cue digest differs at {cue}')
        if 'start_ms' in data:
            _ensure(data['start_ms']==old[0],f'change record start differs at cue {cue}')
        if 'end_ms' in data:
            _ensure(data['end_ms']==old[1],f'change record end differs at cue {cue}')
        _ensure(new_body.count('\n')<=old_body.count('\n'),f'line appended at cue {cue}')
        _ensure(_east_asian_projection(new_body)==_east_asian_projection(old_body),
                f'East Asian text changed in source-language cue {cue}')
        old_norm,new_norm = _normalized(old_body),_normalized(new_body)
        cap = math.floor(len(old_norm)*MAX_EDIT_RATIO)
        _ensure(_within_edits(old_norm,new_norm,cap),f'edit distance exceeds {MAX_EDIT_RATIO:.0%} at cue {cue}')
        actual += 1
    return {'cue_count':len(before),'cues_changed':actual}


if __name__ == '__main__':
    def srt(first,first_end='01,000'):
        return f"1\n00:00:00,000 --> 00:00:{first_end}\n{first}\n\n2\n00:00:01,000 --> 00:00:02,000\nstill here\n".encode()

    old,new = 'sing the wurd again','sing the word again'
    rec = [{'cue':1,'before_text_sha256':_body_hash(old),'after_text_sha256':_body_hash(new)}]
    assert verify(srt(old),srt(new),rec,2)=={'cue_count':2,'cues_changed':1}
    assert verify(srt(old),srt(old),[],2)=={'cue_count':2,'cues_changed':0}
    for wrong,records in ((srt(new),[]),(srt(new,'00,900'),rec),
                          (srt(new),[dict(rec[0],after_text_sha256='0'*64)]),
                          (srt(new+'\n另外一行'),[dict(rec[0],after_text_sha256=_body_hash(new+'\n另外一行'))]),
                          (srt(new+'词'),[dict(rec[0],after_text_sha256=_body_hash(new+'词'))]),
                          (srt('replacement'),[dict(rec[0],after_text_sha256=_body_hash('replacement'))])):
        try:
            verify(srt(old),wrong,records,2)
        except ValueError:
            pass
        else:
            raise AssertionError('corrupt patch accepted')
    print('correction verification smoke tests passed')
