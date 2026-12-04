"""Summarize the fixed acceptance run and draw the exportable result figure."""
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = Path('/Volumes/sata12T/GTA6Video/outputs/警用电台-目标指纹架构验收-2026-12-04')


def load_rows(path):
    return [json.loads(s) for s in path.read_text().splitlines()]


def summary(rows):
    ms = [r['ms'] for r in rows]
    correct = [r for r in rows if r['correct']]
    return dict(queries=len(rows), correct=len(correct), wrong=sum(r['wrong'] for r in rows),
        recall=len(correct)/len(rows), mean_ms=float(np.mean(ms)), p95_ms=float(np.percentile(ms, 95)),
        position_p95_ms=float(np.percentile([r['error'] for r in correct], 95)*1000) if correct else None)


def main():
    done = ROOT/'local/police-target-fingerprint-20261204/completion.json'
    if not done.exists():
        raise SystemExit('Acceptance has not completed')
    selected = json.loads((OUT/'selection.json').read_text())['selected']
    rows = {m: load_rows(OUT/'test'/(m+'.jsonl')) for m in ('baseline', selected)}
    assert len(rows['baseline']) == len(rows[selected]) == 1152
    lookup = {m: {r['key']: r for r in rr} for m, rr in rows.items()}
    paired = [(r, lookup[selected][r['key']]) for r in rows['baseline']]
    recovered = sum(not a['correct'] and b['correct'] for a, b in paired)
    lost = [a['key'] for a, b in paired if a['correct'] and not b['correct']]
    core = {m: [r for r in rr if r['snr_db'] in (-5, -10, -15)] for m, rr in rows.items()}
    ids = sorted({r['audio_id'] for r in core['baseline']})
    per_source = np.array([np.mean([r['correct'] for r in core[selected] if r['audio_id'] == aid])
        -np.mean([r['correct'] for r in core['baseline'] if r['audio_id'] == aid]) for aid in ids])
    rng = np.random.default_rng(2026120409)
    boot = per_source[rng.integers(0, len(ids), (5000, len(ids)))].mean(1)
    tables = []
    for snr in (0, -5, -10, -15, -20, -25):
        for seconds in (2, 3):
            tables.append(dict(snr_db=snr, seconds=seconds, **{m: summary([r for r in rr
                if r['snr_db'] == snr and r['seconds'] == seconds]) for m, rr in rows.items()}))
    clean = {m: load_rows(OUT/'clean'/(m+'.jsonl')) for m in rows}
    negatives = {m: json.loads((OUT/'negative'/(m+'.summary.json')).read_text()) for m in rows}
    streams = {m: json.loads((OUT/'stream'/(m+'.summary.json')).read_text()) for m in rows}
    stream_summary = {m: dict(clips=len(rr), locked=sum(r['locked'] for r in rr),
        synthetic_clips=sum(r['role'] == 'synthetic' for r in rr),
        synthetic_locked=sum(r['locked'] for r in rr if r['role'] == 'synthetic'),
        real_clips=[r for r in rr if r['role'] == 'real_gameplay'],
        wrong_lock_windows=sum(r['wrong_lock_windows'] for r in rr)) for m, rr in streams.items()}
    stream_lost = [a['label'] for a, b in zip(streams['baseline'], streams[selected])
                   if a['locked'] and not b['locked']]
    clean3 = {m: summary([r for r in rr if r['seconds'] == 3]) for m, rr in clean.items()}
    gain = float(per_source.mean())
    target = summary(rows[selected])
    gates = dict(no_data_or_vote_output_changes=all(not r['different_matches'] for r in
                    json.loads((OUT/'lookup-result-equivalence.json').read_text()))
                    and not json.loads((OUT/'vector-vote-equivalence.json').read_text())['different_matches'],
        gain_at_least_10pp=gain >= .1,
        clean_3s_not_worse=clean3[selected]['correct'] >= clean3['baseline']['correct'],
        no_wrong_mixture_matches=target['wrong'] == 0,
        no_lost_baseline_correct_queries=not lost,
        no_negative_discoveries_or_locks=negatives[selected]['false_discoveries'] == 0 and negatives[selected]['false_locks'] == 0,
        position_p95_under_75ms=target['position_p95_ms'] is not None and target['position_p95_ms'] <= 75,
        query_p95_under_500ms=target['p95_ms'] <= 500,
        query_mean_under_250ms=target['mean_ms'] <= 250,
        no_stream_wrong_id=stream_summary[selected]['wrong_lock_windows'] == 0,
        no_lost_stream_locks=not stream_lost)
    result = dict(selected=selected, total={m: summary(rr) for m, rr in rows.items()},
        recovered_queries=recovered, lost_baseline_correct_queries=lost,
        core={m: summary(rr) for m, rr in core.items()}, core_gain=gain,
        source_cluster_bootstrap_95ci=np.percentile(boot, [2.5, 97.5]).tolist(),
        clean_3s=clean3, negatives=negatives, stream=stream_summary,
        lost_stream_locks=stream_lost, by_snr_and_window=tables, gates=gates,
        all_prototype_gates_pass=all(gates.values()))
    (OUT/'验收汇总.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    colors = {'baseline': '#526174', selected: '#137F79'}
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.7), gridspec_kw={'width_ratios': [1.25, 1]})
    snrs = [-25, -20, -15, -10, -5, 0]
    for method in rows:
        for seconds in (2, 3):
            rates = [next(r for r in tables if r['snr_db'] == snr and r['seconds'] == seconds)[method]['recall']*100 for snr in snrs]
            axes[0].plot(snrs, rates, 'o-' if seconds == 3 else 's--', color=colors[method],
                         label=f'{"Target" if method == selected else "Baseline"}, {seconds} s', lw=2)
    axes[0].set(xlabel='Target / interference power (dB)', ylabel='Correct retrieval (%)',
                title='24 held-out source clips × 4 game backgrounds', xticks=snrs, ylim=(-2, 102))
    axes[0].legend(frameon=False, loc='upper left', fontsize=9)
    original = load_rows(OUT/'development-sql/baseline.jsonl')
    compact = load_rows(OUT/'development/baseline.jsonl')
    vector = load_rows(OUT/'fast-check/baseline.jsonl')
    target_dev = load_rows(OUT/'development-final'/f'{selected}.jsonl')
    values = [[r['ms'] for r in rr] for rr in (original, compact, vector, target_dev)]
    box = axes[1].boxplot(values, widths=.55, patch_artist=True, showfliers=False,
                          medianprops=dict(color='white', lw=1.8))
    for patch, color in zip(box['boxes'], ['#7c8798', '#65778d', '#426d91', '#137F79']):
        patch.set(facecolor=color, edgecolor=color)
    axes[1].set_xticks([1, 2, 3, 4], ['SQL', 'Compact\nlookup', 'Vector\nvoting', 'Target\nbackend'])
    axes[1].set(ylabel='Query processing time (ms, log scale)', yscale='log',
                title='Same 192 development queries')
    for i, rr in enumerate(values, 1):
        axes[1].text(i, np.percentile(rr, 75)*1.35, f'mean {np.mean(rr):.0f} ms', ha='center', fontsize=9)
    axes[1].axhline(500, color='#b26854', ls=':', lw=1, label='500 ms interval')
    axes[1].legend(frameon=False, loc='lower left', fontsize=9)
    for ax in axes:
        ax.spines[['top', 'right']].set_visible(False)
        ax.grid(axis='y', alpha=.16)
    fig.suptitle('Police radio fingerprinting: noise robustness and exact lookup acceleration', fontsize=13)
    fig.tight_layout()
    for extension in ('png', 'svg'):
        fig.savefig(OUT/('验收结果.'+extension), dpi=180, bbox_inches='tight')


if __name__ == '__main__':
    main()
