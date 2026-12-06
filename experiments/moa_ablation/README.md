# MOA ablation: LoRA fine-tuning × personalization

Separates two things the portfolio mixed together: what the LoRA adapter does to Qwen3-1.7B's tool calling, and what the user's learned folder memory (personalization) does to filing accuracy. Results and interpretation: [`results/report.md`](results/report.md). What the code actually implements: [`audit.md`](audit.md).

## Design

| Group | Model | Personalization |
|---|---|---|
| A | Qwen3-1.7B base | OFF |
| B | Qwen3-1.7B + LoRA (deployed adapter `lora_qwen3_1.7b_close`) | OFF |
| C | base | ON |
| D | + LoRA | ON |
| E | rule controller only | OFF (baseline, outside the 2×2) |
| C/D_conflict | base / LoRA | every learned note and page rule points at a wrong folder (RQ4) |

- **Personalization ON** = a frozen per-user snapshot of the two signals the Mac agent really learns from approvals and answers: learned notes in each folder's `_project.md` and download-page source rules. Built from support files only (`prepare_eval_data.py`). OFF keeps folder names, descriptions, tools, guards, prompts.
- **Controllers**: `hybrid` = deployed path (source rule → rule controller → model on a fresh host, bge-m3 search); `model` = no rule first (isolates the model).
- **Same everything else**: base checkpoint, tokenizer, bf16 on Apple MPS, greedy decoding, `max_new_tokens=128`, 12-step cap, guards. Every case runs in a fresh temporary sandbox; the target file hash is checked after each run (no move happens without approval).
- **Stage I (teacher-forced)**: gold trajectories for held-out cases are replayed turn by turn in a fresh sandbox; the model predicts the next call only.
- **Stage II (free-running)**: the agent runs from the start until `finish`/`ask_user`/12 steps.

## Data

| Set | Cases | Source | Used for |
|---|---|---|---|
| `pers` | 100 = 5 synthetic users × 20 | `data/personalization.json` | 2×2, strata: common 20 / preference 50 / source 15 / new 15 |
| `coll27` | 27 | collected eval split (`sft/split.json:eval`) | reproduce 76.9% → 99.3%; stage I |
| `test75` | 75 (66 clean) | held-out `batch_t*` | reproduce 65.2% → 78.8%; stage I |

The personalization set is synthetic: the same four generic folders for every user, the same files, user-specific gold folders (16 same-file/different-folder pairs). Build-time checks (`prepare_eval_data.checks`) assert that common files are decidable by the rule's lexical scorer, that no other file is, and that no query line is stored in memory. No real user file, label or path is used anywhere.

## Run

```bash
# env.sh (not committed) sets MOA_BASE_MODEL, MOA_LORA_CLOSE, MOA_LORA_684 and PY (see config.yaml)
python prepare_eval_data.py
./run_all.sh                     # ~3 h on an M-series laptop; one run_eval.py call per group/set
python analyze_results.py        # metrics.csv, tf_metrics.csv, effects.csv, figures/
# single group, e.g.
python run_eval.py --set pers --group D --mode hybrid --seed 42
python run_eval.py --set coll27 --group B --stage tf
```

Outputs: `results/runs/*.jsonl` (raw, one line per case or turn), `results/per_case.jsonl`, `results/per_turn_tf.jsonl`, `results/metrics.csv`, `results/tf_metrics.csv`, `results/effects.csv`, `results/figures/`. Per-case rows hold ids, gold/predicted folder and status, tool sequence, rejection types, timing; no file text.
