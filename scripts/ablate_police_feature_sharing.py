"""Compare identical frozen queries with and without cross-resource feature reuse."""
import json
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_police_matching_bundle import TEST,WORK,opened,replay
from gamesub.multi import AudioWindow
from gamesub.target_fingerprint import TargetExtractor
from build_police_matching_bundle import emit


def signature(path):
    rows=[]
    for line in path.read_text().splitlines():
        q=json.loads(line)
        rows.append(dict(end=q['end'],results=[{k:v for k,v in r.items() if k!='work_ms'} for r in q['results']]))
    return rows


def main():
    protocol=json.loads((TEST/'受控混音方案.json').read_text())
    cases=[c for c in protocol['cases'] if c['stem'] in ['dispatch-gunfire','officer-radio-engine','negative-action']]
    resources=opened();original=AudioWindow.once;extract=TargetExtractor.__call__;count=[0]
    def compute(self,y):
        count[0]+=1
        return extract(self,y)
    def uncached(self,key,fn):
        return fn() if key[0]=='target-extraction' else original(self,key,fn)
    folder=TEST/'特征复用对照';folder.mkdir(exist_ok=True);results=[]
    try:
        for case in cases:
            replay(resources,case['file'],folder/(case['stem']+'-warmup.jsonl'))
            pair=[]
            for sharing in (False,True):
                count[0]=0;path=folder/(case['stem']+('-shared' if sharing else '-unshared')+'.jsonl')
                with patch.object(AudioWindow,'once',original if sharing else uncached),patch.object(TargetExtractor,'__call__',compute):
                    row=replay(resources,case['file'],path)
                row.update(sharing=sharing,extractor_calls=count[0]);pair.append((row,path))
            equal=signature(pair[0][1])==signature(pair[1][1])
            assert equal,case['stem']
            row=dict(stem=case['stem'],outputs_identical=equal,unshared=pair[0][0],shared=pair[1][0])
            results.append(row);print(json.dumps(row,ensure_ascii=False),flush=True)
        emit(TEST/'特征复用对照.json',dict(cases=results,
            scope='Same full indexes, same frozen PCM and thresholds; only the target-extraction cache disabled in control; warmed references/postings; one paired run per case, not a hardware realtime benchmark'))
    finally:
        for r,lib,d,e in resources:lib.close()


if __name__=='__main__':main()
