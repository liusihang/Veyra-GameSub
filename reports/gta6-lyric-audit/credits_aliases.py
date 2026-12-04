"""Find, but do not auto-accept, title alias suggestions from Rockstar credits."""
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
import html
import re
import requests
from bs4 import BeautifulSoup
from amll import CAT, norm, artists

URL='https://www.rockstargames.com/VI/credits'
response=requests.get(URL,timeout=20); response.raise_for_status()
page=BeautifulSoup(response.text,'lxml')
credits=defaultdict(list)
for header in page.find_all('h3'):
    station=norm(header.get_text(' ',strip=True))
    for group in header.find_next_siblings():
        if group.name=='h3':break
        if not any(x.get_text(' ',strip=True)=='SONGS' for x in group.find_all('h4')):continue
        for q in group.find_all('q'):
            cell=q.parent
            artist=None
            for c in cell.children:
                value=c.get_text(' ',strip=True) if hasattr(c,'get_text') else str(c).strip()
                if value and c!=q:
                    artist=value; break
            if artist:
                if artist.startswith('By:'):
                    artist=artist.split(':',1)[1].strip()
                credits[station].append((q.get_text(' ',strip=True),artist))
stations={k:k for k in credits}
stations.update({'vcrr':'vicecityrapradio','circolocorecordsradio':'circolocorecordsradio','glorianabluesradio':'glorianabluesradio'})
def comp(a,b):
    kern_a,kern_b=norm(a),norm(b)
    rat=SequenceMatcher(None,kern_a,kern_b).ratio()
    if len(kern_a)>=6 and kern_b.startswith(kern_a):rat=max(rat,.84)
    return rat
for line in CAT.read_text().splitlines():
    row=[html.unescape(x.strip()) for x in line.strip('|').split('|')]
    if len(row)!=5 or not row[0].isdecimal():continue
    n,a,t,ss,ids=row
    possibles=[(ot,oa) for s in ss.split('、') for ot,oa in credits.get(stations.get(norm(s),norm(s)),[]) if artists(a)&artists(oa) or (len(artists(a))==1 and any(o.endswith(next(iter(artists(a)))) for o in artists(oa)))]
    if not possibles:continue
    scored=sorted(((comp(t,ot),ot,oa) for ot,oa in set(possibles)),reverse=True)
    top=scored[0]
    if top[0]>=.64 and top[0]!=1:
        print('\t'.join([n,a,t,top[2],top[1],f'{top[0]:.2f}', f'{scored[1][0]:.2f}' if len(scored)>1 else '']))
