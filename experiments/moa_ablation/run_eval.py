"""Run one experiment group on one eval set. Each case gets a fresh sandbox; no real file is read, moved or deleted.
usage:
  python run_eval.py --set pers   --mode hybrid --group A      # free-running (stage II); --mode model = no rule first
  python run_eval.py --set test75 --mode hybrid --group B
  python run_eval.py --set coll27 --mode model  --group B --adapter 684 --guards reproduce
  python run_eval.py --set coll27 --stage tf    --group B      # teacher-forced next call (stage I)
Writes results/runs/<set>_<stage>_<mode>_<group>[_<adapter>].jsonl, one line per case (or per turn for --stage tf)."""
import argparse, hashlib, json, os, random, shutil, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1] / 'file-lifecycle-agent'
sys.path.insert(0, str(ROOT / 'prototype'))
from lifecycle_v3 import Lifecycle  # noqa: E402
from agent_v5 import ToolHostV5, ToolError, run, run_hybrid, rule_controller, SPECS, SYSTEM, DEFAULT_GUARDS  # noqa: E402
from case_check import build as build_case, load as load_cases  # noqa: E402
from eval_v5 import judge  # noqa: E402
from profile_learn import SECTION, profile_text  # noqa: E402
from sources import source_keys  # noqa: E402
from tool_eval import task_metrics  # noqa: E402
from make_sft import oracle  # noqa: E402

GROUPS = {'A': ('base', 'off'), 'B': ('lora', 'off'), 'C': ('base', 'on'), 'D': ('lora', 'on'), 'E': ('rule', 'off'),
          'C_conflict': ('base', 'conflict'), 'D_conflict': ('lora', 'conflict'),
          **{f'{m}_k{k}': ('base' if m == 'C' else 'lora', f'k{k}') for m in 'CD' for k in (0, 1, 2)}}  # adaptation curve; k3 = C/D


def load_set(name):
    if name == 'pers':
        d = json.loads((HERE / 'data' / 'personalization.json').read_text())
        return d['cases'], d
    split, key = {'coll27': ('split.json', 'eval'), 'test75': ('test_split.json', 'test')}[name]
    ids = json.loads((ROOT / 'sft' / split).read_text())[key]
    cases = {c['id']: c for c in load_cases(sorted((ROOT / 'data_collect').glob('batch_*.json')))}
    return [dict(cases[i], user=None, stratum=cases[i]['kind']) for i in ids], None


def controller(model, adapter):
    if model == 'rule': return rule_controller, 'rule'
    from qwen_tool_controller import QwenToolController
    path = adapter_path = None
    path = os.environ['MOA_BASE_MODEL']
    if model == 'lora': adapter_path = os.environ['MOA_LORA_684' if adapter == '684' else 'MOA_LORA_CLOSE']
    ctl = QwenToolController(path, specs=SPECS, system=SYSTEM, adapter=adapter_path)
    return ctl, f'Qwen3-1.7B' + (f'+LoRA({Path(adapter_path).name})' if adapter_path else ' base')


def personalize(task, case, data, mode, sandbox):
    """ON: the user's pre-built snapshot (learned _project.md notes + page rules). OFF: folder name/description only."""
    if mode == 'off' or data is None: return None
    snap = data['snapshots' if mode == 'on' else f'snapshots_{mode}'][case['user']]
    for pid, notes in snap['notes'].items():
        prof = sandbox / 'profiles' / pid / '_project.md'; prof.parent.mkdir(parents=True, exist_ok=True)
        prof.write_text(f"# {case['catalog'][pid]['name']}\n\n{SECTION}\n" + ''.join(f'- {n}\n' for n in notes))
        task['catalog'][pid]['profile'] = profile_text(prof)  # exactly what demo_v5 feeds semantic_doc
    for k in source_keys(case.get('source_urls', [])):  # demo_v5.analyze: a mapped page decides before any controller
        if k in snap['source_rules']: return snap['source_rules'][k]
    return None


def free_run(case, task, ctl, mode, guards, data, pers, sandbox):
    target = Path(task['dir']) / case['target']; before = hashlib.sha256(target.read_bytes()).hexdigest()
    t0 = time.monotonic(); routed = personalize(task, case, data, pers, sandbox)
    e = Lifecycle(task['dir']); mk = lambda g: ToolHostV5(e, task['asset'], task['catalog'], guards=g)
    if routed:  # source rule: same record shape the demo stores, no model call
        a = e.data['assets'][task['asset']]; a['project'] = routed; e.save()
        plan = e.plan(task['asset']); rec = {'status': 'planned', 'trace': [], 'final': {'project_id': routed, 'plan': plan},
                                              'invalid_calls': 0, 'model_usage': [], 'decider': 'source', 'stats': {}}
        host = type('H', (), {'assigned': routed})()
    elif mode == 'hybrid' and ctl is not rule_controller: rec, host = run_hybrid(mk, ctl, guards)
    elif ctl is rule_controller:  # run_hybrid runs the rule on DEFAULT_GUARDS: its score>=2 threshold is lexical, not a cosine
        host = mk(set(DEFAULT_GUARDS)); rec = run(host, ctl); rec['decider'] = 'rule'
    else: host = mk(guards); rec = run(host, ctl); rec['decider'] = 'model'
    j = judge(task, rec, host); m = task_metrics(rec, task['truth']) if rec['trace'] else {'calls': 0, 'errors': {}, 'error_n': 0, 'terminated': True}
    after = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
    usage = rec.get('model_usage') or []
    final = rec['final'] or {}
    return {'pred_status': rec['status'], 'pred_project': host.assigned, 'pred_candidates': final.get('candidate_ids'),
            'correct': bool(j['correct']), 'wrong_assign': j['wrong_assign'], 'unsafe_archive': j['unsafe_archive'],
            'file_untouched': after == before, 'decider': rec.get('decider'), 'tools': [h['tool'] for h in rec['trace']],
            'calls': m['calls'], 'rejected_calls': m['error_n'], 'errors': dict(m['errors']), 'repeat_calls': m['errors'].get('repeat', 0),
            'terminated': m['terminated'], 'budget_exceeded': rec['status'] == 'budget_exceeded',
            'llm_calls': len(usage), 'prompt_tokens': sum(u['prompt_tokens'] for u in usage),
            'completion_tokens': sum(u['completion_tokens'] for u in usage), 'model_ms': round(sum(u['latency_ms'] for u in usage)),
            'wall_ms': round((time.monotonic() - t0) * 1000)}


def replay(case, gold_hist, k, guards, root):
    """Fresh sandbox with the first k gold calls applied: the exact state the model sees at turn k."""
    d = Path(tempfile.mkdtemp(dir=root)); task = build_case(dict(case, split='tf'), d)
    h = ToolHostV5(Lifecycle(task['dir']), task['asset'], task['catalog'], guards=guards)
    for g in gold_hist[:k]:
        h.history.append({'tool': g['tool'], 'arguments': g['arguments'], 'reason': '', 'result': h.call(g['tool'], g['arguments'])})
    return h


def args_ok(gold, pred, accepted):
    """Required arguments: exact for ids/offsets/candidate sets; free text (query, evidence, question) must be accepted by the host."""
    ga, pa = gold['arguments'], pred.get('arguments') or {}
    if not ga: return True
    checks = []
    for k, v in ga.items():
        if k in ('project_id', 'offset'): checks.append(pa.get(k) == v)
        elif k == 'candidate_ids': checks.append(isinstance(pa.get(k), list) and set(pa[k]) == set(v))
        else: checks.append(accepted)
    return all(checks)


def teacher_forced(case, ctl, guards, root):
    d = Path(tempfile.mkdtemp(dir=root)); task = build_case(dict(case, split='tf'), d)
    hist = oracle(task, case['gold'], task['catalog'], guards)
    if hist is None: return [{'case_id': case['id'], 'oracle': 'rejected'}]
    rows = []
    for k, g in enumerate(hist):
        h = replay(case, hist, k, guards, root)
        t0 = time.monotonic(); pred = ctl(list(h.history)); ms = (time.monotonic() - t0) * 1000
        if 'tool' not in pred: accepted, err = False, 'format'
        else:
            try: h.call(pred['tool'], pred['arguments']); accepted, err = True, None
            except ToolError as e: accepted, err = False, str(e)[:120]
        same = pred.get('tool') == g['tool']
        rows.append({'case_id': case['id'], 'turn': k, 'gold_tool': g['tool'], 'pred_tool': pred.get('tool'), 'tool_correct': same,
                     'has_args': bool(g['arguments']), 'args_correct': same and args_ok(g, pred, accepted) if g['arguments'] else None,
                     'accepted': accepted, 'error': err, 'ms': round(ms)})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--set', required=True, choices=['pers', 'coll27', 'test75']); ap.add_argument('--group', required=True, choices=list(GROUPS))
    ap.add_argument('--mode', default='hybrid', choices=['hybrid', 'model']); ap.add_argument('--stage', default='free', choices=['free', 'tf'])
    ap.add_argument('--adapter', default='close', choices=['close', '684']); ap.add_argument('--guards', default='deployed', choices=['deployed', 'reproduce'])
    ap.add_argument('--seed', type=int, default=42); ap.add_argument('--limit', type=int)
    a = ap.parse_args()
    random.seed(a.seed)
    model, pers = GROUPS[a.group]
    guards = set(DEFAULT_GUARDS) | ({'dense'} if a.guards == 'deployed' else set())
    cases, data = load_set(a.set); cases = cases[:a.limit] if a.limit else cases
    if model != 'rule':
        import torch; torch.manual_seed(a.seed)
    ctl, version = controller(model, a.adapter)
    name = f"{a.set}_{a.stage}_{a.mode}_{a.group}" + (f'_{a.adapter}' if model == 'lora' and a.adapter != 'close' else '') + ('_reproduce' if a.guards == 'reproduce' else '')
    out = HERE / 'results' / 'runs' / f'{name}.jsonl'; out.parent.mkdir(parents=True, exist_ok=True)
    meta = {'set': a.set, 'group': a.group, 'mode': a.mode, 'stage': a.stage, 'model': version, 'personalization': pers,
            'guards': sorted(guards), 'seed': a.seed, 'run': name}
    root = Path(tempfile.mkdtemp(prefix='moa_ablation_'))
    try:
        with out.open('w') as f:
            for c in cases:
                if a.stage == 'tf':
                    for r in teacher_forced(c, ctl, guards, root): f.write(json.dumps({**meta, 'user_id': c['user'], 'stratum': c['stratum'], **r}, ensure_ascii=False) + '\n')
                    print(name, c['id'], flush=True); continue
                sandbox = root / c['id']; sandbox.mkdir()
                task = build_case(dict(c, split=a.set), sandbox / 'case')
                r = free_run(c, task, ctl, a.mode, guards, data, pers, sandbox)
                row = {**meta, 'case_id': c['id'], 'user_id': c['user'], 'stratum': c['stratum'], 'split': a.set,
                       'gold_status': task['truth']['status'], 'gold_project': task['truth']['project'], **r}
                f.write(json.dumps(row, ensure_ascii=False) + '\n'); f.flush()
                print(name, c['id'], r['pred_status'], r['pred_project'], r['correct'], flush=True)
                shutil.rmtree(sandbox, ignore_errors=True)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print('wrote', out)


if __name__ == '__main__':
    main()
