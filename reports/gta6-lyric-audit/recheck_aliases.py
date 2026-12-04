"""Try documented display-name aliases against the same public catalogue."""
import csv
import json
from pathlib import Path
from urllib.error import HTTPError
import platforms_scan as p

base=Path(__file__).parent
p.RATE_LIMIT=1.25
durations={n:d for n,_,_,d in p.tracks()}
aliases={4:'2Pac / Trick Daddy',65:'Big Tymers / Juvenile / Lil Wayne',138:'Chimbala / Omega',
         186:'DJ Khaled / Trick Daddy / Rick Ross / Pitbull',212:'Earth, Wind & Fire',
         322:'HXG / tana / Quavo',384:'Juvenile / Soulja Slim',588:'Robyn / CA7RIEL / Paco Amoroso',
         650:'Stevie Nicks / Tom Petty / The Heartbreakers',701:'Three 6 Mafia / Paula Campbell',732:'T-Pain / Yung Joc',
         789:'Zara Larsson / PinkPantheress'}
already={d['n'] for l in (base/'platforms.jsonl').read_text().splitlines()
         if l.strip() and (d:=json.loads(l))['status']=='zh'}
with (base/'credits-aliases.tsv').open() as src,(base/'platforms_aliases.jsonl').open('w',buffering=1) as out:
    for row in csv.DictReader(src,delimiter='\t'):
        n=int(row['n'])
        if n in already:continue
        a=aliases.get(n,row['credits_artist'])
        t=row['credits_title']
        try:
            d=p.assess((n,a,t,durations[n]))
        except HTTPError as e:
            if e.code in {401,403,429,503}:
                print(f'Paused at #{n}: HTTP {e.code}',flush=True); break
            raise
        d['note']=f'用 Rockstar 正式题名「{t}」复查；'+d.get('note','')
        if d['status']=='native_zh':
            d['status']='candidate'
            d['note']+='；平台原词栏出现汉字，未确认是翻译或原文。'
        print(json.dumps(d,ensure_ascii=False),file=out)
        print(n,d['status'],d.get('url',''),flush=True)
