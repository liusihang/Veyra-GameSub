"""Visualize three measured waveform checks; no human timing truth is asserted."""
from pathlib import Path
import json
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager as fm
from matplotlib.lines import Line2D

root=Path(__file__).resolve().parent
font='/System/Library/Fonts/Hiragino Sans GB.ttc'
fm.fontManager.addfont(font)
plt.rcParams.update({'font.family':fm.FontProperties(fname=font).get_name(),'axes.unicode_minus':False,
                     'font.size':10.5,'axes.spines.top':False,'axes.spines.right':False})
data=[json.loads(s) for s in (root/'tail-examples.jsonl').read_text().splitlines()]
fig,axes=plt.subplots(3,1,figsize=(13.5,9.0),layout='constrained')
for ax,r in zip(axes,data):
    end=r['ctc']['end'];old=r['old'][1]
    values=np.asarray(r['quarter_second_rms'])/max(r['before_end_median'],1e-9)
    t=end-2+.125+np.arange(len(values))*.25
    ax.plot(t,values,color='#244b70',lw=1.9);ax.fill_between(t,values,color='#bfdae9',alpha=.5)
    ax.axvline(end,color='#c84f38',lw=1.6,ls='--');ax.axvline(old,color='#27825b',lw=1.6)
    nxt=r.get('next_ctc_start')
    if nxt is not None and t[0]<nxt<t[-1]+.25:ax.axvline(nxt,color='#777777',lw=1.2,ls=':')
    ax.axvspan(end,min(old,t[-1]+.125),color='#f4dca4',alpha=.25)
    title=r['title'];artist=r['artist']
    decision='保留原时间，转入长音或和声复核' if r['delivered_status']=='review' else '结束点后先进入低能量区，允许缩短'
    ax.set_title(f"{artist} / {title}  ·  cue {r['cue']}  ·  {decision}",loc='left',fontsize=11.3,pad=10)
    ax.text(.01,.91,f"CTC {end:.2f} s  |  Whisper {r['asr'][1]:.2f} s  |  原字幕 {old:.2f} s",transform=ax.transAxes,
            va='top',fontsize=10,bbox={'facecolor':'white','alpha':.85,'edgecolor':'none','pad':3})
    ax.set_ylabel('归一化 RMS');ax.set_xlabel('相对游戏原音起点的时间（秒）')
    ax.set_xlim(t[0]-.125,max(t[-1]+.125,old+.18));ax.set_ylim(0,max(1.6,float(values.max())*1.2));ax.grid(axis='y',alpha=.22)
fig.suptitle('句尾检查实测：模型时间一致时，仍需核对后续人声能量',fontsize=16,fontweight='bold')
handles=[Line2D([0],[0],color='#244b70',lw=2,label='分离人声 RMS（每格 0.25 秒）'),
         Line2D([0],[0],color='#c84f38',ls='--',label='CTC 结束点'),
         Line2D([0],[0],color='#27825b',label='原字幕结束点'),
         Line2D([0],[0],color='#777777',ls=':',label='下一句 CTC 起点')]
fig.legend(handles=handles,loc='outside lower center',ncol=4,frameon=False,fontsize=10)
fig.savefig(root/'句尾检查-实测对照.png',dpi=170,bbox_inches='tight',facecolor='white')
print(root/'句尾检查-实测对照.png')
