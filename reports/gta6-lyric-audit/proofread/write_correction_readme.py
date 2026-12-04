from pathlib import Path
import json,socket
from run import SMB
from correct_batch import TARGET
assert socket.gethostname().split('.')[0]=='em'
base=Path(__file__).resolve().parent.parent;smb=SMB(base/'.smb-auth')
r=json.loads(smb.read(TARGET+'/运行/verification.json'))
assert r['complete'] is True
text=f"""# GTA VI 原文字幕校对复核｜2026-12-03

范围：第一轮已有对应句的 311 个游戏录音，共 {r['cue_count']:,} 条原 SRT。处理在 em 上完成，原稿保持原样。本轮输出是复核副本；没有把发行版歌词整句导入游戏字幕。

## 本轮结果

- 已复查 {r['recordings']} 个录音；登记 {r['audio_checks']} 次分句原音二次识别。
- 实际通过确认并改动的字幕：{r['changed_cues']} 条。
- 3 个录音的语种标记需要人工确认（Tvoj Svijet / Silly Games / Earthquake）；其他录音保留未通过确认的候选，不把未改动解释为全句正确。
- 修改需要原词参考和独立的游戏混音音频识别共同支持。先检查小范围整句词差，再检查局部词语及 5–9 词短句，保持唯一上下文、词语置信度和原句时间范围。
- 采用新版 SRT 时，句数、编号和时间轴均须通过验证。已重新回读全部原稿及生成稿，{r['unchanged_source_srts']} 份源 SRT 的指纹不变。

## 文件

- [录音级清单 TSV](校对索引.tsv)：原曲、处理状态、修改数、原音复核次数及 SRT 文件位置。
- [逐录音记录](记录)：逐条改词依据与未确认的候选索引，保留来源链接。
- [SRT 复核副本](srt)：保持原游戏字幕时间轴；没有确认修改的文件与原稿相同。
- [人工复核记录](correction_manual.md)：4 首曲目、25 个字幕判断，具体编号和时码可回听核实。
- [完整验收记录](运行/verification.json)：文件数、实际文字差异及原时码保留检查。
- [第一轮对应句记录](../歌词校对第一轮-2026-12-03/README.md)：不满足此次自动小范围修改条件的句子，继续按这里的原时码进行听校。

整段漏词、不同剪辑、重复段、跨 cue 合句、源语种存疑等问题没有自动补写。这些需要逐段听校，尚未完成的部分不标为定稿。
"""
smb.write(TARGET+'/README.md',text.encode())
print(json.dumps(r,ensure_ascii=False))
