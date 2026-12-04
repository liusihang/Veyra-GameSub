"""Report the fixed normal-gameplay replay without inventing a recall denominator."""
from pathlib import Path
import hashlib
import json
import ast

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'outputs/警用电台-正常游玩录像验收-2026-12-04'


def main():
    data=json.loads((OUT/'正常录像验收汇总.json').read_text())
    qualification=json.loads((OUT/'source-qualification.json').read_text())
    sources={s['stem']:s for s in json.loads((OUT/'sources.json').read_text())}
    assert len(data['sources'])==len(sources)==5
    totals={}
    for method in ['baseline','target']:
        rows=[]
        for stem in sources:
            rows.extend(json.loads(line) for line in (OUT/method/(stem+'.jsonl')).read_text().splitlines())
            a=json.loads((OUT/'baseline'/(stem+'.summary.json')).read_text())
            b=json.loads((OUT/'target'/(stem+'.summary.json')).read_text())
            assert a['pcm_sha256']==b['pcm_sha256'],stem
        events=[e for e in data['events'] if method in e['backends']]
        good=[e for e in events if e['verified']]
        bad=[e for e in events if not e['verified']]
        ms=[r['ms'] for r in rows]
        duration_groups={str(cut):dict(verified=sum(e['source_seconds']>=cut for e in good),
            locked=sum(e['source_seconds']>=cut and bool(e['backends'][method]['locks']) for e in good))
            for cut in [2,2.35,3,4]}
        totals[method]=dict(queries=len(rows),output_events=len(events),verified_events=len(good),
            verified_locked=sum(bool(e['backends'][method]['locks']) for e in good),
            unresolved_events=len(bad),unresolved_locked=sum(bool(e['backends'][method]['locks']) for e in bad),
            duration_groups=duration_groups,mean_ms=float(np.mean(ms)),p95_ms=float(np.percentile(ms,95)),
            over_500ms=sum(t>500 for t in ms))
    missed=[{k:e[k] for k in ['stem','audio_id','source_seconds','waveform_origin']}
        for e in data['events'] if e['verified'] and 'baseline' in e['backends'] and 'target' not in e['backends']]
    before=json.loads((OUT/'protocol.json').read_text())['code']
    audit={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==sha for p,sha in before.items()}
    old_tracker=OUT/'snapshot/gamesub/tracker.initial.py'
    def used_tracker_ast(path):
        tree=ast.parse(path.read_text())
        for node in tree.body:
            if isinstance(node,ast.ClassDef) and node.name=='Tracker':
                node.body=[f for f in node.body if not isinstance(f,ast.FunctionDef)
                           or f.name not in ('accept_context','accept_verified')]
        return ast.dump(tree,include_attributes=False)
    tracker_equivalent=used_tracker_ast(old_tracker)==used_tracker_ast(ROOT/'gamesub/tracker.py')
    assert tracker_equivalent
    seconds=sum(s['seconds'] for s in data['sources'])
    summary=dict(primary_sources=5,decoded_seconds=seconds,totals=totals,missed_baseline_verified=missed,
        same_decoded_pcm_for_both_backends=True,source_code_unchanged=audit,
        tracker_called_logic_equivalent=tracker_equivalent,
        tracker_change='Uncalled helper accept_context renamed accept_verified in shared workspace; exact initial source recovered by SHA256 and all called code AST compared',
        conclusion='Real recording benefits observed, but no exhaustive gold recall and no zero-error claim; strict >=4s verification covers one event only',
        source_qualification=qualification)
    (OUT/'最终实录统计.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    table=[]
    names={'hideout':'借警察清据点','gunshop':'枪械店抢劫','escape':'逃脱五星通缉',
           'ps5-chase':'PS5 警车追逐','ps5-battle':'PS5 海滩警匪战'}
    for s in data['sources']:
        stem=s['stem'];b=s['baseline'];t=s['target'];pub=sources[stem]
        platform='Xbox Series S（作者自述）' if stem=='hideout' else ('PS5（发布页自标）' if stem.startswith('ps5') else '未注明')
        table.append(f"| [{names[stem]}]({pub['url']}) | {platform} | {s['seconds']/60:.2f} 分 | {b['verified_events']} / {b['verified_locked_events']} | {t['verified_events']} / {t['verified_locked_events']} | {t['unresolved_events']} |")
    examples=[]
    for stem in ['hideout','ps5-chase','ps5-battle']:
        candidates=[e for e in data['events'] if e['stem']==stem and e['verified']
                    and e['source_seconds']>=3 and 'target' in e['backends']]
        if not candidates:continue
        e=max(candidates,key=lambda e:(e['primary_long_source'],e['abs_correlation']))
        url=sources[stem]['url']+'?t='+str(int(e['waveform_origin']))
        examples.append(f"- [{stem} {e['waveform_origin']:.2f} 秒]({url})：源长 {e['source_seconds']:.2f} 秒，绝对相关 {e['abs_correlation']:.3f}；[原始混音片段]({e['original_mix_file']})与[归档原声对照]({e['reference_file']})。")
    b,t=totals['baseline'],totals['target']
    report=f'''# 警用电台：正常游玩录像的最终后端对照

日期：2026-12-04。测试完成；**确认普通游玩混音中有检出与锁定收益，但不能据此宣布常规长播报已全面通过验收，也不能报告零误锁。**

## 本轮素材资格

主组是 5 个公开游玩视频来源，合计 **{seconds:.3f} 秒（约 {seconds/60:.2f} 分钟）**：作者自述 Xbox Series S 一段，发布页自标 PS5 两段，平台未注明两段。前三段使用完整音轨；两段新 PS5 素材在运行匹配前固定为开头连续 300 秒。没有按匹配结果选择区间。

用户已指出 BV1kxyozoE5F 经过电台声音增强，本轮排除其全部 P01–P08 片段。带 MOD 标签的 five-star 视频仅保留为诊断，不计下表和总量。Xbox 录像作者声明作过画面 2× 补帧，没有声明声音增强。平台和设备信息是发布者自标，不是硬件现场认证；“未标声音增强”也不等于能证明上传前从未处理。新视频画面已抽查为游玩场景，不是电台音源展示。

本轮直接解码已发布 AAC 混音，仅转为 16 kHz 单声道，再按现有引擎逐窗口重采样。**没有在输入上另作 EQ、降噪、声源提取、音量归一或人工混音。** 游戏枪声、车辆、音乐、现场对白均保留。后端自身的查询增强仍是被测算法的一部分。

来源证据详见[来源核查](/Users/liusihang/Documents/ChatGPT/GTA6Sub/reports/police-normal-gameplay-sources-2026-12-04.md)。音轨哈希、发布页元数据、固定区间分别保存在 sources.json、additional-media/ 和 source-qualification.json。

## 相同参数与实际回放

比较的是 `CompactLibrary` 基线和最终 `TargetLibrary`，共用完整 1,066,525 条录音库、11,025 Hz、2.35 秒窗口、0.5 秒间隔、连续两次确认、max_postings=1000，参数保持前轮不变。调用实际 `replay_windows → mono → Engine.step → Tracker`；可选查询缓存没有启用。每个后端 **{t['queries']:,} 次查询**，两边解码后 PCM 完全一致，提取和检索后端的运行前后摘要一致。共享工作区期间将 Tracker 的一个未调用辅助方法 `accept_context` 改名为 `accept_verified`；已恢复与初始哈希一致的源码快照，并以 AST 核对，所有本测试调用的跟踪逻辑均一致。原始哈希差异仍保留在审核 JSON，没有冒称文件全都未变。

候选出现不直接算正确。匹配完成后另从归档解码候选原声，对录像作完整源波形复核：400–3,000 Hz，源覆盖至少 75%，绝对归一化相关至少 0.30，独立起点与输出推算起点误差不超过 75 ms。它不向检索器提供目标 ID、台词或起点。未通过叫“待核实”，不自动叫误匹配。

表中的“片段”是“视频—源 ID—源起点”事件，一个源可以只是完整通话的一部分。它不是查询窗口数，也不是全片播报句数。这里先列全部时长作诊断，随后单列较长原声，避免把短条收益当作用户要求的长播报结果。

| 视频 | 平台证据 | 输入时长 | 基线核实片段 / 其中锁定 | 增强核实片段 / 其中锁定 | 增强待核实候选 |
|---|---|---:|---:|---:|---:|
{chr(10).join(table)}

合计基线输出 {b['output_events']} 个候选事件，严格核实 **{b['verified_events']}** 个，其中 **{b['verified_locked']}** 个曾锁定；增强输出 {t['output_events']} 个，严格核实 **{t['verified_events']}** 个，其中 **{t['verified_locked']}** 个曾锁定。基线有 {b['unresolved_events']} 个待核实，增强有 **{t['unresolved_events']}** 个待核实，其中 **{t['unresolved_locked']}** 个曾锁定。因此不能将本轮结果写成“零误锁”，也不能把所有待核实事件直接记为错误。

## 忽略短条后的证据强度

源录音时长不一定等于游戏中完整通信段时长，多个源可能串联。按源时长分层给出，避免只选择有利界线：

| 源时长范围 | 基线核实 / 锁定 | 增强核实 / 锁定 |
|---|---:|---:|
| 至少 2 秒 | {b['duration_groups']['2']['verified']} / {b['duration_groups']['2']['locked']} | {t['duration_groups']['2']['verified']} / {t['duration_groups']['2']['locked']} |
| 至少 3 秒 | {b['duration_groups']['3']['verified']} / {b['duration_groups']['3']['locked']} | {t['duration_groups']['3']['verified']} / {t['duration_groups']['3']['locked']} |
| 至少 4 秒（沿用上一轮保守界线） | {b['duration_groups']['4']['verified']} / {b['duration_groups']['4']['locked']} | {t['duration_groups']['4']['verified']} / {t['duration_groups']['4']['locked']} |

基线已核实的 20 个事件里，增强保留 19 个。唯一未保留的是枪械店 47.70 秒处 1.13 秒源，属于本轮忽略的短条；至少 2 秒的已核实原命中均保留。**较长片段的局部收益已经有实例；严格至少 4 秒的主证据只有同一条 4.15 秒原声，两个版本都命中，不能据此宣称更长完整播报的提升已经验证充分。**

该 4.15 秒原声在 Xbox 录像约 48.94 秒，相关 0.382，起点一致。增强还输出过枪械店约 274.12 秒的 5.06 秒路障通报，以及逃脱录像约 59.95、103.47 秒的 4 秒以上原声候选；它们没有通过预先固定的整源复核。

为解释这种差异，另作了匹配后的分频带诊断，未改动算法或主判定门槛。枪械店 5.06 秒候选在 1,800–3,000 Hz 下相关 0.388，起点误差不足 0.01 ms；逃脱 4.64 秒候选同一频带相关 0.345，误差约 0.18 ms。这些是额外的真实信号支持，说明低频背景可以压低整源相关；它们仍列为诊断，未回填主表为“通过”。另一条 4.24 秒候选仅有局部/较弱分带支持，不能确认其完整源内容。

还有一条枪械店候选的相关高达 0.588，但输出推算起点相差约 110 ms。日志表明后端把超过源尾的参考位置截断到源长度，造成时间偏差；它不是缺乏源身份相似性，而是输出时间语义的问题。本轮冻结算法测试，没有为获得更好结果而修改这段代码。

![至少三秒原声的核实事件位置](/Volumes/sata12T/GTA6Video/outputs/警用电台-正常游玩录像验收-2026-12-04/正常录像匹配位置.png)

## 时延与可复核例子

| 指标 | 基线 | 最终增强 |
|---|---:|---:|
| 每窗口平均处理 | {b['mean_ms']:.1f} ms | {t['mean_ms']:.1f} ms |
| 第 95 百分位 | {b['p95_ms']:.1f} ms | {t['p95_ms']:.1f} ms |
| 超过 500 ms 的查询 | {b['over_500ms']} | {t['over_500ms']} |

这是 M1 Max、32 GB、本机 SSD 的离线处理时间，包含逐窗口重采样、查询及在线二验，不含视频下载、库启动、首次编译和字幕显示。它不是跨设备部署或 HDMI 端到端时延。实例都可回到原视频核查：

{chr(10).join(examples)}

辅助 Whisper small.en 转写仅用于解释四条长候选，未给提示词，也未参与匹配。普通混音的转写明显受噪声影响，不当作人工真值。原混音与原声对照均已保存；分频带分析只用于复核，不是输入录像的增强。

## 本轮判断

**可以确认：增强收益不只存在于增强剪辑或人工混音，在普通发布游玩音轨中也能核实新增检出与连续锁定，处理速度也改善。**

**尚不能确认：对常规较长通信段的普遍召回率，以及零误锁。** 本轮没有全片逐句、独立于匹配结果的完整真值，不能把 20 → 38 写成召回率变化。严格四秒以上证据太少，仍有待核实锁定和位置截断问题。当前状态适合继续针对普通录像改进，尚不足以宣布正常实机长播报场景已全面可用。

下一轮应以本批原混音作固定回归，检验跨窗证据累积、分频带一致性及源尾位置表达；不通过更换为增强音轨或降低复核门槛来取得“通过”。

## 结果与复现

- [最终汇总](/Volumes/sata12T/GTA6Video/outputs/警用电台-正常游玩录像验收-2026-12-04/最终实录统计.json)、[逐事件独立核查](/Volumes/sata12T/GTA6Video/outputs/警用电台-正常游玩录像验收-2026-12-04/独立波形核查.json)、[CSV](/Volumes/sata12T/GTA6Video/outputs/警用电台-正常游玩录像验收-2026-12-04/独立波形核查.csv)。
- [固定参数](/Volumes/sata12T/GTA6Video/outputs/警用电台-正常游玩录像验收-2026-12-04/protocol.json)、[素材清单](/Volumes/sata12T/GTA6Video/outputs/警用电台-正常游玩录像验收-2026-12-04/sources.json)。
- [长源分带诊断](/Volumes/sata12T/GTA6Video/outputs/警用电台-正常游玩录像验收-2026-12-04/长源分频带诊断.json)、[辅助转写](/Volumes/sata12T/GTA6Video/outputs/警用电台-正常游玩录像验收-2026-12-04/长源案例辅助转写.json)。
- [回放脚本](/Users/liusihang/Documents/ChatGPT/GTA6Sub/scripts/test_police_normal_gameplay.py)、[独立核查脚本](/Users/liusihang/Documents/ChatGPT/GTA6Sub/scripts/verify_police_normal_gameplay.py)。

全部回放文件与元数据在 NAS 的本轮输出目录，日志位于 `local/police-normal-gameplay-20261204`。匹配代码和参数均未因本轮结果修改，已有其他工作添加的可选缓存未启用；未构建或发布 Windows 包。
'''
    report_path=ROOT/'reports/police-normal-gameplay-validation-2026-12-04.md'
    report_path.write_text(report)

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(5,1,figsize=(11,8),layout='constrained')
    order=['hideout','gunshop','escape','ps5-chase','ps5-battle']
    for ax,stem in zip(axes,order):
        duration=next(s['seconds'] for s in data['sources'] if s['stem']==stem)
        for method,y,color in [('baseline',1,'#56697c'),('target',0,'#137f79')]:
            ax.hlines(y,0,duration/60,color='#dce2e6',lw=1)
            for e in data['events']:
                if e['stem']!=stem or not e['verified'] or method not in e['backends'] or e['source_seconds']<3:continue
                x=e['waveform_origin']/60
                ax.plot([x,x+e['source_seconds']/60],[y,y],lw=3,color=color)
                ax.plot(x,y,'o',ms=5,mec=color,mfc=color if e['primary_long_source'] else 'white')
        ax.set(xlim=(0,duration/60),ylim=(-.45,1.45),yticks=[0,1],yticklabels=['Target','Baseline'],title=stem)
        ax.grid(axis='x',alpha=.2);ax.spines[['top','right','left']].set_visible(False)
    axes[-1].set_xlabel('Minutes in published recording')
    fig.suptitle('Normal gameplay: waveform-verified source clips of at least 3 seconds\nFilled markers: source >=4 s; empty space is not a measured miss',fontsize=12)
    for ext in ['png','svg']:fig.savefig(OUT/('正常录像匹配位置.'+ext),dpi=170)
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
