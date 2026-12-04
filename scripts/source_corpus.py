"""Build translator-ready original-language subtitles. No translation and no API calls."""
import argparse,collections,gzip,json,math,re,sqlite3,sys
from difflib import SequenceMatcher
from pathlib import Path
from lingua import Language,LanguageDetectorBuilder

def norm(t):
    return re.sub(r'\W','',t.casefold(),flags=re.UNICODE)
def stamp(t):
    ms=round(t*1000)
    return f'{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}'
def sentence_cues(raw):
    for sent in raw['cues']:
        a,b,text=sent['start_time'],sent['end_time'],sent['source_text'].strip()
        if not 0<=a<b<=raw['duration']+.002 or not text: continue
        words=sent['provider_sentence'].get('words',[])
        words=[(max(a,sent['chunk_offset']+w['begin_time']/1000),min(b,sent['chunk_offset']+w['end_time']/1000),
               w['text']+(w.get('punctuation') or '')) for w in words if w.get('begin_time') is not None and w.get('end_time') is not None]
        if (not words or norm(''.join(w[2] for w in words))!=norm(text) or
            any(w[0]>=w[1] for w in words)):
            yield a,b,text,sent.get('speaker'),'sentence';continue
        # Never break a subword (the service may tokenize "canción" as " canci","ón").
        groups=[]
        for start,end,word in words:
            if not groups or word[:1].isspace() or groups[-1][2][-1:].isspace() or re.search(r'[\u3000-\u9fff]',word):
                groups.append([start,end,word])
            else:
                groups[-1][1]=end;groups[-1][2]+=word
        while groups:
            limit=len(groups);best=None
            for i,(start,end,word) in enumerate(groups):
                if i and (end-groups[0][0]>6.6 or len(''.join(x[2] for x in groups[:i+1]))>94):
                    limit=best or i;break
                pause=(groups[i+1][0]-end if i+1<len(groups) else 0)
                if end-groups[0][0]>=.8 and (re.search(r'[.!?。！？][\s"”]*$',word) or pause>=.65):
                    limit=i+1;break
                if end-groups[0][0]>=2.2 and (re.search(r'[,;:，；：]\s*$',word) or pause>.2):best=i+1
            block=groups[:limit];groups=groups[limit:]
            yield block[0][0],block[-1][1],''.join(w[2] for w in block).strip(),sent.get('speaker'),'word'

def lang_detector():
    opts=[Language.ENGLISH,Language.SPANISH,Language.FRENCH,Language.PORTUGUESE,Language.GERMAN,Language.ITALIAN,Language.CHINESE,Language.JAPANESE]
    model=LanguageDetectorBuilder.from_languages(*opts).with_low_accuracy_mode().build()
    def detect(text):
        if len(norm(text))<24 and not re.search(r'[\u3400-\u9fff]',text):return 'und'
        v=model.compute_language_confidence_values(text[:1500])
        return v[0].language.iso_code_639_1.name.lower() if v and v[0].value>.68 and v[0].value-v[1].value>.2 else 'und'
    return detect

def make(a):
    a.output.mkdir(parents=True,exist_ok=True);sub=a.output/'srt';sub.mkdir(exist_ok=True)
    detect=lang_detector(); counts=collections.Counter();langs=collections.Counter()
    guides={}
    if a.radio_refs:
        for t in json.loads(a.radio_refs.read_text()):
            guides[t['audio_id']]=[{'wave_hash':r['wave_hash'],'bank_hash':r['bank_hash'],'station':r['station'],'method':r['link']} for r in t['refs']]
    voice=dict(json.loads(l) for l in a.vad.read_text().splitlines()) if a.vad else {}
    db=sqlite3.connect(a.db) if a.db else None
    if db:
        db.execute('BEGIN')
    tracks=json.loads((a.directory/'language.json').read_text())
    if not a.partial and any(not (a.raw/(t['audio_id']+'.json')).is_file() for t in tracks):
        raise ValueError('转录未齐；可用 --partial 单独导出检查样本')
    with (a.output/'resources.jsonl').open('w',encoding='utf-8') as rf,(a.output/'source_cues.jsonl').open('w',encoding='utf-8') as cf,(a.output/'review.jsonl').open('w',encoding='utf-8') as reviews,gzip.open(a.output/'asr_sentences.jsonl.gz','wt',encoding='utf-8',compresslevel=4) as archive:
        def emit(f,x): f.write(json.dumps(x,ensure_ascii=False)+'\n')
        for t in tracks:
            id=t['audio_id'];p=a.raw/(id+'.json')
            if not p.exists():counts['pending']+=1;continue
            raw=json.loads(p.read_text()); timed=list(sentence_cues(raw))
            emit(archive,dict(audio_id=id,**raw))
            cats=list(dict.fromkeys(r['category'] for r in t['refs']))
            if guides.get(id):t['wave_references']=guides[id]
            lang=detect(' '.join(x[2] for x in timed))
            spans=voice.get(id); voiced=sum(b-a for a,b in spans) if spans is not None else None
            flag=('no_transcript' if not timed else 'check_voiced_retry' if raw.get('voiced_retry',{}).get('recovered') else 'check_voice' if voiced is not None and voiced<.16 else 'ready')
            header=dict(t,source_language=lang,language_method='text-estimate',transcript_source=raw['model'],
                transcript_status=flag,detected_speech_seconds=round(voiced,3) if voiced is not None else None,
                cue_count=sum(bool(txt.strip()) and round(min(e,t['duration']),3)>round(s,3) for s,e,txt,_,_ in timed),categories=cats)
            emit(rf,header);counts[flag]+=1;langs[lang]+=1
            if flag!='ready':emit(reviews,dict(audio_id=id,status=flag,text=' '.join(x[2] for x in timed)))
            n=None
            if db:
                row=db.execute('select n from tracks where id=?',(id,)).fetchone()
                if row:n=row[0]
            cues=[];prev=0;parts=[]
            for i,(s,e,txt,speaker,precision) in enumerate(timed,1):
                # Resolve rare overlaps at adjacent recognizer boundaries without moving onsets forward.
                s=round(s,3);e=round(min(e,t['duration']),3)
                if e<=s or not txt.strip():continue
                if cues and cues[-1]['end_time']>s:
                    if s<=cues[-1]['start_time']:
                        raise ValueError(f'非递增时间轴 {id}: {s}')
                    cues[-1]['end_time']=s
                cues.append(dict(cue_id=f'{id}:{i:05}',audio_id=id,start_time=s,end_time=e,source_text=txt,source_language=lang,
                    speaker=speaker,translated_text='',timing=precision,review_status=flag))
            for i,c in enumerate(cues,1):
                emit(cf,c)
                parts.append(f"{i}\n{stamp(c['start_time'])} --> {stamp(c['end_time'])}\n{c['source_text']}\n\n")
            if cues:(sub/(id+'.srt')).write_text(''.join(parts),encoding='utf-8')
            counts['cues']+=len(cues)
            if n is not None:
                db.execute('update tracks set info=? where n=?',(json.dumps(header,ensure_ascii=False),n))
                # Run on a fresh DB copy to protect completed translations.
                if db.execute("select 1 from cue where n=? and coalesce(zh,'')!='' limit 1",(n,)).fetchone():
                    raise ValueError(f'目标库已含译文：{id}')
                db.execute('delete from cue where n=?',(n,))
                if flag=='ready':
                    db.executemany('insert into cue values(?,?,?,?,?,?)',[(n,c['start_time'],c['end_time'],c['source_text'],'',c['speaker']) for c in cues])
                    counts['installed_cues']+=len(cues)
                if t.get('display_title'):
                    title=' · '.join(filter(None,(t.get('official_program_names',{}).get('en'),t['display_title'])))
                    db.execute('update tracks set title=? where n=?',(title,n))
    if db:db.commit();db.close()
    stats=dict(resources=len(tracks),counts=dict(counts),resource_languages=dict(langs))
    (a.output/'summary.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');print(stats)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['directory','raw','output']:p.add_argument(n,type=Path)
    p.add_argument('--radio-refs',type=Path);p.add_argument('--vad',type=Path);p.add_argument('--db',type=Path);p.add_argument('--partial',action='store_true')
    make(p.parse_args())
