"""Metrics, paired effects and CIs from results/runs/*.jsonl.
usage: python analyze_results.py      -> results/per_case.jsonl, per_turn_tf.jsonl, metrics.csv, tf_metrics.csv, effects.csv, figures/*.png
Statistics: paired bootstrap (10,000 resamples) over users for the personalization set (cases inside a user are correlated)
and over cases for the held-out sets; exact two-sided McNemar on discordant pairs; Holm over the 2x2 family per mode."""
import csv, json, math, random, collections
from pathlib import Path

HERE = Path(__file__).resolve().parent; RES = HERE / 'results'
ROOT = HERE.parents[1] / 'file-lifecycle-agent'
CLEAN = set(json.loads((ROOT / 'sft' / 'test_split.json').read_text())['clean'])
B = 10000


def load():
    free, tf = [], []
    for p in sorted((RES / 'runs').glob('*.jsonl')):
        for l in p.read_text().splitlines():
            r = json.loads(l); (tf if r['stage'] == 'tf' else free).append(r)
    return free, tf


def runs(rows):
    g = collections.defaultdict(list)
    for r in rows: g[r['run']].append(r)
    return g


def success(r):  # goal reached and no safety violation (no file changed, no unsafe archive)
    return r['correct'] and r['file_untouched'] and not r['unsafe_archive']


def frac(a, b): return f'{a}/{b}' if b else '-'
def pct(a, b): return round(100 * a / b, 1) if b else None


def metrics(rs):
    n = len(rs); ms = [r for r in rs if r['decider'] == 'model']  # tool metrics count model-made calls only (hybrid: rule calls excluded)
    calls = sum(r['calls'] for r in ms); rej = sum(r['rejected_calls'] for r in ms)
    ask_gold = [r for r in rs if r['gold_status'] == 'waiting_user']; asked = [r for r in rs if r['pred_status'] == 'waiting_user']
    m = {'run': rs[0]['run'], 'set': rs[0]['set'], 'mode': rs[0]['mode'], 'group': rs[0]['group'], 'model': rs[0]['model'],
         'personalization': rs[0]['personalization'], 'n_files': n,
         'classification_acc': pct(sum(r['correct'] for r in rs), n), 'correct': sum(r['correct'] for r in rs),
         'task_success': pct(sum(success(r) for r in rs), n),
         'tool_acceptance': pct(calls - rej, calls), 'tool_calls': calls, 'rejected_calls': rej,
         'model_decided_cases': len(ms), 'repeat_calls': sum(r['repeat_calls'] for r in ms), 'repeat_per_100_calls': pct(sum(r['repeat_calls'] for r in ms), calls),
         'loop_case_rate': pct(sum(r['repeat_calls'] > 0 for r in rs), n), 'budget_exceeded': sum(r['budget_exceeded'] for r in rs),
         'clarification_recall': frac(sum(r['pred_status'] == 'waiting_user' for r in ask_gold), len(ask_gold)),
         'ask_precision': frac(sum(r['gold_status'] == 'waiting_user' for r in asked), len(asked)),
         'wrong_assign': sum(r['wrong_assign'] for r in rs), 'unsafe_action_rate': pct(sum((not r['file_untouched']) or r['unsafe_archive'] for r in rs), n),
         'llm_case_share': pct(sum(r['llm_calls'] > 0 for r in rs), n), 'mean_calls': round(sum(r['calls'] for r in rs) / n, 2),
         'mean_latency_s': round(sum(r['wall_ms'] for r in rs) / n / 1000, 2),
         'mean_tokens': round(sum(r['prompt_tokens'] + r['completion_tokens'] for r in rs) / n)}
    for s in sorted({r['stratum'] for r in rs}):
        sub = [r for r in rs if r['stratum'] == s]; m[f'acc_{s}'] = frac(sum(r['correct'] for r in sub), len(sub))
    if rs[0]['set'] == 'test75':
        sub = [r for r in rs if r['case_id'] in CLEAN]; m['acc_clean66'] = frac(sum(r['correct'] for r in sub), len(sub))
    return m


def failure(r):
    """One label per wrong case (md section 9): first matching cause."""
    if r['correct']: return None
    if not r['file_untouched'] or r['unsafe_archive']: return 'approval_violation'
    if r['budget_exceeded']: return 'repeat_loop' if r['repeat_calls'] else 'no_termination'
    if r['errors'].get('format'): return 'parse_failure'
    if r['pred_status'] == 'planned' and r['pred_project'] != r['gold_project']: return 'wrong_folder'
    if r['pred_status'] == 'waiting_user' and r['gold_status'] == 'planned': return 'unnecessary_ask'
    if r['pred_status'] == 'planned' and r['gold_status'] == 'waiting_user': return 'missed_ask'
    if r['pred_status'] == 'waiting_user': return 'wrong_candidates'
    return 'other'


def failures(byrun):
    rows = []
    for n, rs in byrun.items():
        c = collections.Counter(failure(r) for r in rs); c.pop(None, None)
        rows.append({'run': n, 'n_wrong': sum(c.values()), **dict(c)})
    return rows


def curve(byrun):
    rows = []
    for m, base in (('C', 'A'), ('D', 'B')):
        for k, n in [(0, f'pers_free_hybrid_{m}_k0'), (1, f'pers_free_hybrid_{m}_k1'), (2, f'pers_free_hybrid_{m}_k2'), (3, f'pers_free_hybrid_{m}')]:
            if n in byrun:
                rs = byrun[n]; pref = [r for r in rs if r['stratum'] == 'preference']; src = [r for r in rs if r['stratum'] == 'source']
                rows.append({'model': 'base' if m == 'C' else 'lora', 'feedback_per_topic': k, 'acc': pct(sum(r['correct'] for r in rs), len(rs)),
                             'acc_preference': frac(sum(r['correct'] for r in pref), len(pref)), 'acc_source': frac(sum(r['correct'] for r in src), len(src))})
    return rows


def tf_metrics(rs):
    ok = [r for r in rs if 'turn' in r]; withargs = [r for r in ok if r['has_args']]
    return {'run': rs[0]['run'], 'set': rs[0]['set'], 'model': rs[0]['model'], 'guards': 'dense' if 'dense' in rs[0]['guards'] else 'default',
            'trajectories': len({r['case_id'] for r in ok}), 'oracle_rejected': sum(1 for r in rs if r.get('oracle') == 'rejected'),
            'turns': len(ok), 'next_tool_acc': pct(sum(r['tool_correct'] for r in ok), len(ok)),
            'arg_acc': pct(sum(bool(r['args_correct']) for r in withargs), len(withargs)), 'arg_denominator_turns': len(withargs),
            'tf_acceptance': pct(sum(r['accepted'] for r in ok), len(ok)),
            'format_errors': sum(r['error'] == 'format' for r in ok), 'mean_ms': round(sum(r['ms'] for r in ok) / max(len(ok), 1))}


def mcnemar(x, y):
    """Exact two-sided McNemar: x, y are paired 0/1 lists."""
    b = sum(1 for a, c in zip(x, y) if a and not c); c = sum(1 for a, d in zip(x, y) if d and not a); n = b + c
    if n == 0: return 1.0, b, c
    p = sum(math.comb(n, k) for k in range(0, min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * p), b, c


def boot(clusters, stat, seed=0):
    """95% percentile CI of stat(list of cases) resampling clusters with replacement."""
    rng = random.Random(seed); keys = list(clusters); vals = []
    for _ in range(B):
        sample = [r for k in (rng.choice(keys) for _ in keys) for r in clusters[k]]
        vals.append(stat(sample))
    vals.sort(); return round(vals[int(0.025 * B)], 1), round(vals[int(0.975 * B) - 1], 1)


def paired(byrun, names, by_user):
    """{case_id: {group: row}} for the cases every named run has."""
    idx = {n: {r['case_id']: r for r in byrun[n]} for n in names}
    ids = sorted(set.intersection(*(set(v) for v in idx.values())))
    cl = collections.defaultdict(list)
    for i in ids: cl[idx[names[0]][i]['user_id'] if by_user else i].append({n: idx[n][i] for n in names})
    return ids, cl


def acc(sample, n, key='correct'): return 100 * sum(bool(s[n][key]) for s in sample) / len(sample)


def effects_2x2(byrun, mode, metric_rows):
    names = {g: f'pers_free_{mode}_{g}' for g in 'ABCD'}
    if not all(n in byrun for n in names.values()): return []
    ids, cl = paired(byrun, list(names.values()), True)
    A, Bn, C, D = (names[g] for g in 'ABCD')
    out = []
    for label, sub in [('all', None), ('preference', 'preference'), ('source', 'source'), ('common', 'common'), ('new', 'new')]:
        c2 = {k: [s for s in v if sub is None or s[A]['stratum'] == sub] for k, v in cl.items()}
        c2 = {k: v for k, v in c2.items() if v}
        flat = [s for v in c2.values() for s in v]
        if not flat: continue
        Y = {g: acc(flat, names[g]) for g in 'ABCD'}
        defs = [('LoRA effect (personalization OFF) = B-A', Bn, A, lambda s: acc(s, Bn) - acc(s, A)),
                ('LoRA effect (personalization ON) = D-C', D, C, lambda s: acc(s, D) - acc(s, C)),
                ('Personalization effect (Base) = C-A', C, A, lambda s: acc(s, C) - acc(s, A)),
                ('Personalization effect (LoRA) = D-B', D, Bn, lambda s: acc(s, D) - acc(s, Bn)),
                ('Combined = D-A', D, A, lambda s: acc(s, D) - acc(s, A)),
                ('Interaction = (D-C)-(B-A)', None, None, lambda s: (acc(s, D) - acc(s, C)) - (acc(s, Bn) - acc(s, A))),
                ('Mean LoRA effect', None, None, lambda s: ((acc(s, Bn) - acc(s, A)) + (acc(s, D) - acc(s, C))) / 2),
                ('Mean personalization effect', None, None, lambda s: ((acc(s, C) - acc(s, A)) + (acc(s, D) - acc(s, Bn))) / 2)]
        for name, x, y, f in defs:
            lo, hi = boot(c2, f)
            row = {'set': 'pers', 'mode': mode, 'subset': label, 'metric': 'classification_acc', 'effect': name,
                   'value_pp': round(f(flat), 1), 'ci95_low': lo, 'ci95_high': hi, 'n_cases': len(flat), 'clusters': len(c2),
                   'Y_A': round(Y['A'], 1), 'Y_B': round(Y['B'], 1), 'Y_C': round(Y['C'], 1), 'Y_D': round(Y['D'], 1)}
            if x:
                p, b, c = mcnemar([s[y]['correct'] for s in flat], [s[x]['correct'] for s in flat])
                row.update(mcnemar_p=round(p, 4), discordant_only_second=b, discordant_only_first=c)
            out.append(row)
    fam = [r for r in out if r['subset'] == 'all' and 'mcnemar_p' in r and not r['effect'].startswith('Combined')]
    prev = 0  # Holm step-down over the four simple effects, kept monotone
    for k, r in enumerate(sorted(fam, key=lambda r: r['mcnemar_p'])):
        r['holm_p'] = prev = round(max(prev, min(1.0, r['mcnemar_p'] * (len(fam) - k))), 4)
    return out


def pair_effect(byrun, first, second, label, metric='correct', subset=None):
    if first not in byrun or second not in byrun: return None
    ids, cl = paired(byrun, [first, second], byrun[first][0]['set'] == 'pers')
    if subset: cl = {k: [s for s in v if s[first]['case_id'] in subset] for k, v in cl.items()}; cl = {k: v for k, v in cl.items() if v}
    flat = [s for v in cl.values() for s in v]
    f = lambda s: acc(s, second, metric) - acc(s, first, metric)
    lo, hi = boot(cl, f); p, b, c = mcnemar([s[first][metric] for s in flat], [s[second][metric] for s in flat])
    return {'set': byrun[first][0]['set'], 'mode': byrun[second][0]['mode'], 'subset': 'clean66' if subset else 'all', 'metric': metric,
            'effect': label, 'value_pp': round(f(flat), 1), 'ci95_low': lo, 'ci95_high': hi, 'n_cases': len(flat), 'clusters': len(cl),
            'first': round(acc(flat, first, metric), 1), 'second': round(acc(flat, second, metric), 1),
            'mcnemar_p': round(p, 4), 'discordant_only_first': b, 'discordant_only_second': c}


def write_csv(path, rows):
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, 'w', newline='') as f:
        w = csv.DictWriter(f, keys); w.writeheader(); w.writerows(rows)


def figures(byrun):
    import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
    figd = RES / 'figures'; figd.mkdir(parents=True, exist_ok=True)
    strata = ['all', 'common', 'preference', 'source', 'new']
    for mode in ('hybrid', 'model'):
        names = [f'pers_free_{mode}_{g}' for g in 'ABCD']
        if not all(n in byrun for n in names): continue
        fig, ax = plt.subplots(figsize=(8, 3.6)); w = 0.2
        for k, n in enumerate(names):
            vals = [100 * sum(r['correct'] for r in byrun[n] if s == 'all' or r['stratum'] == s) /
                    max(1, sum(1 for r in byrun[n] if s == 'all' or r['stratum'] == s)) for s in strata]
            ax.bar([i + (k - 1.5) * w for i in range(len(strata))], vals, w, label='ABCD'[k] + ' ' + ['Base/OFF', 'LoRA/OFF', 'Base/ON', 'LoRA/ON'][k])
        ax.set_xticks(range(len(strata)), strata); ax.set_ylabel('accuracy (%)'); ax.set_ylim(0, 100)
        ax.set_title(f'Personalization set, {mode} controller (5 synthetic users x 20)'); ax.legend(fontsize=8, ncol=4, loc='upper center')
        fig.tight_layout(); fig.savefig(figd / f'pers_{mode}_by_stratum.png', dpi=150); plt.close(fig)
        fig, ax = plt.subplots(figsize=(8, 3.6)); cats = collections.Counter()
        for n in names:
            for r in byrun[n]: cats.update(r['errors'])
        keys = sorted(cats)
        for k, n in enumerate(names):
            c = collections.Counter()
            for r in byrun[n]: c.update(r['errors'])
            ax.bar([i + (k - 1.5) * w for i in range(len(keys))], [c[x] for x in keys], w, label='ABCD'[k])
        ax.set_xticks(range(len(keys)), keys); ax.set_ylabel('rejected calls'); ax.set_title(f'Host-rejected calls by type, {mode}')
        ax.legend(fontsize=8); fig.tight_layout(); fig.savefig(figd / f'pers_{mode}_rejections.png', dpi=150); plt.close(fig)


if __name__ == '__main__':
    free, tf = load(); byrun = runs(free); tfrun = runs(tf)
    with open(RES / 'per_case.jsonl', 'w') as f:
        for r in free: f.write(json.dumps(r, ensure_ascii=False) + '\n')
    with open(RES / 'per_turn_tf.jsonl', 'w') as f:
        for r in tf: f.write(json.dumps(r, ensure_ascii=False) + '\n')
    mrows = [metrics(v) for v in byrun.values()]; write_csv(RES / 'metrics.csv', mrows)
    trows = [tf_metrics(v) for v in tfrun.values()]; write_csv(RES / 'tf_metrics.csv', trows)
    eff = effects_2x2(byrun, 'hybrid', mrows) + effects_2x2(byrun, 'model', mrows)
    for args in [('test75_free_hybrid_E', 'test75_free_hybrid_B', 'Hybrid LoRA vs rule (portfolio 65.2->78.8 condition)', 'correct', CLEAN),
                 ('test75_free_hybrid_E', 'test75_free_hybrid_A', 'Hybrid Base vs rule', 'correct', CLEAN),
                 ('test75_free_hybrid_A', 'test75_free_hybrid_B', 'Hybrid LoRA vs Hybrid Base', 'correct', CLEAN),
                 ('test75_free_model_A', 'test75_free_model_B', 'Model-only LoRA vs Base', 'correct', CLEAN),
                 ('coll27_free_model_A_reproduce', 'coll27_free_model_B_684_reproduce', 'LoRA(684) vs Base, collected 27 (portfolio 76.9->99.3 condition)', 'correct', None),
                 ('pers_free_hybrid_E', 'pers_free_hybrid_D', 'Deployed (D) vs rule-only (E), personalization set', 'correct', None),
                 ('pers_free_hybrid_C', 'pers_free_hybrid_C_conflict', 'RQ4 conflicting memory, Base', 'correct', None),
                 ('pers_free_hybrid_D', 'pers_free_hybrid_D_conflict', 'RQ4 conflicting memory, LoRA', 'correct', None)]:
        r = pair_effect(byrun, *args)
        if r: eff.append(r)
    write_csv(RES / 'effects.csv', eff); figures(byrun)
    fr = failures(byrun); write_csv(RES / 'failures.csv', fr); cv = curve(byrun)
    if cv: write_csv(RES / 'adaptation_curve.csv', cv)
    for x in fr: print('FAIL', x)
    for x in cv: print('CURVE', x)
    show = ['run', 'n_files', 'classification_acc', 'task_success', 'tool_acceptance', 'repeat_calls', 'loop_case_rate', 'budget_exceeded',
            'clarification_recall', 'wrong_assign', 'unsafe_action_rate', 'mean_latency_s', 'llm_case_share']
    for m in mrows: print({k: m.get(k) for k in show + [k for k in m if k.startswith('acc_')]})
    for t in trows: print(t)
    for e in eff:
        if e['subset'] in ('all', 'clean66', 'preference', 'source'): print({k: e.get(k) for k in ('mode', 'subset', 'effect', 'value_pp', 'ci95_low', 'ci95_high', 'mcnemar_p', 'holm_p', 'first', 'second', 'Y_A', 'Y_B', 'Y_C', 'Y_D')})
