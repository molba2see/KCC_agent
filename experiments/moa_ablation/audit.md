# Audit: what the code actually does (checked 2026-12-05, main @ a169d01)

Paths are relative to `file-lifecycle-agent/` unless noted.

## 1. Models and training

| Item | Where | Fact |
|---|---|---|
| Base model | `prototype/qwen_tool_controller.py` (`QwenToolController`) | Qwen/Qwen3-1.7B, revision `70d244cc…`, bf16, `device_map` = cuda / mps / cpu. Greedy (`do_sample=False`), `max_new_tokens=128`, `enable_thinking=False`. |
| Training script | `prototype/train_lora.py` | LoRA r=16, alpha=32, dropout 0.05 on q,k,v,o,gate,up,down; AdamW lr 2e-4; 2 epochs; grad-accum 8; max_len 4096; loss only on the `<tool_call>…</tool_call><|im_end|>` target, prompt rendered with the inference template. |
| Adapter **A**: `sft/lora_qwen3_1.7b` | `sft/lora_qwen3_1.7b/train_log.json` | 684 examples (`sft/train.jsonl`), 172 steps, 812 s, loss 0.218 → 0.0015. Observations from the lexical search. **This is the adapter behind the portfolio's 76.9% → 99.3% and 37 → 0.** |
| Adapter **B**: `sft/lora_qwen3_1.7b_close` | `sft/lora_qwen3_1.7b_close/train_log.json` | 679 examples (`sft/dense_close/train.jsonl`, `make_sft.py --dense`), observations from bge-m3 search with the `close` tie flag. **This is the adapter the Mac app runs** (`local/launchd/run_agent_github.sh --adapter …_close`) and the one behind the 65.2% → 78.8% hybrid number. |
| Adapter files | not in git (`.gitignore: sft/lora_*/`) | Present on the laptop under the project's `sft/` folder; this study reads them through env vars (`config.yaml`). |

## 2. Pipeline (download → move)

`prototype/demo_v5.py`:
1. `Watcher.tick` copies a new file from Downloads/Desktop/iCloud inbox into the sandbox root, records `kMDItemWhereFroms` (`sources.where_froms`).
2. Screenshots: `rename()` → OCR (`bin/ocr`, Apple Vision) → `profile_learn.make_caption` (model names the file, adapter disabled).
3. `Demo.analyze(aid)`:
   - **source rule** `self.rules.match(source_keys(urls))` → if the download page is mapped, assign directly (`decider='source'`, no model);
   - else `run_hybrid` (`agent_v5.py:318`): `rule_controller` on `DEFAULT_GUARDS`; if it does not reach `planned`, the model starts over on a fresh host with `DEFAULT_GUARDS + dense`.
4. Tools (`agent_v5.SPECS`, 9): `inspect_file, read_content, search_projects, find_related_files, assign_project, check_references, ask_user, preview_plan, finish`. Host checks: exact quote, instruction, support (single project), read-through, redact, fuzzy, stopwords, shared_weights, dense. `run()` caps at 12 steps and rejects repeated identical calls.
5. The plan is only shown. Files move in `Demo.approve` → `Lifecycle.execute` after the user approves (or `answer` + approve).

## 3. Personalization: what is implemented

| Signal | Written | Read | Effect |
|---|---|---|---|
| **Source rules** (page key → project) | `Demo.learn_source` on `answer` and `approve` (`sources.Rules.learn`), JSON file `--source-rules` | `Demo.analyze` before any controller | Routes the file without rule or model. Undo forgets it. |
| **Learned notes** in `<folder>/_project.md` (`## 학습된 자료 (승인 기록)`) | `Demo.learn_profile` on `answer`, and on `approve` unless a source rule decided; `profile_learn.learn` (base model with adapter off, or `rule_note` first line), append-only, ≤40 lines | `profile_text` (owner text + last 10 notes) → `CAT[pid]['profile']` → `agent_v5.semantic_doc` | Used by **bge-m3 search ranking** and by **support()'s dense fallback** (accepts an assign when lexical overlap is tied/zero and dense top-1 leads by ≥0.10). **Not** used by the rule controller or the lexical support check (name + desc only). The model never sees the notes as text; it sees search candidates (name, desc, score, close). |
| Owner-written `_project.md` head | `web/local/folder_guides.py` (folder setup) | same `profile_text` | Static guide, not feedback. Not varied in this study. |
| `projects.json` keywords | `build_profiles.py` | `semantic_doc` | Static, not feedback. |
| Web `Folder.instructions_md` | `web/backend/library/models.py:32` | web UI/API only | API docs say it does not change Mac folders or guide files. **Not an agent input.** |
| Web `ReviewRequest.answer` | `models.py:68` | relayed as the bridge action `answer` (`web/bridge/mac_bridge.py` ACTIONS) → `Demo.answer` | Same path as a local answer: source rule + learned note. |

So in this study **personalization ON = a pre-built snapshot of (a) learned notes per folder and (b) source rules**, both derived only from each user's support files. OFF removes both and keeps folder names, descriptions, tools, guards and prompts.

## 4. Existing evaluation and the portfolio numbers

| Portfolio number | Exact condition (from result files) |
|---|---|
| 117 trajectories, 684 turns | `make_sft.py` without `--dense`: 48 collected train cases + 69 synthetic dev tasks (`tasks_v5`), replayed through `ToolHostV5`. Train ids in `sft/split.json` (54 listed, 6 rejected by the host oracle). |
| **65.2% → 78.8%** | **Rule-only vs Hybrid (rule → 1.7B + adapter B)**, not Base vs LoRA. Held-out test set `batch_t*` (75 cases), denominator = the 66 "clean" cases (`sft/test_split.json`), 3 projects per case: rule 43/66, hybrid 52/66 (`results/test/hybrid_summary.json`, run `v5_20261104_212303_t_hybrid_close_17`). |
| **76.9% → 99.3%**, **37 → 0** | **Base vs adapter A, model-only** (no rule first), `DEFAULT_GUARDS`, collected eval 27 (`sft/split.json:eval`). Acceptance = host-accepted calls / all calls (`tool_eval.py`); repeat = host rejections "repeated identical call". Runs `v5_20261102_153250_ft_base_coll` and `…160906_ft_lora_coll` (`results/finetune/tool_calling_collected_eval.json`). Same runs: success 12/27 → 17/27. |

Split facts: collected eval 27 and test 75 are never loaded by `make_sft.py` (it globs `batch_[0-9]*` and drops eval ids). The test set was used while choosing the hybrid design (`docs/experiments.md`), so it is held out from training, not from design. `data/leakage.json` re-checks id, exact-text and near-duplicate overlap.

## 5. What this audit could not confirm

- The GPU-server environment of the original runs (CUDA) differs from this study (Apple MPS, bf16); greedy outputs can differ slightly across backends.
- `make_sft` "117 / 684" counts were taken from the training log and docs; the training jsonl itself is on the laptop, not in git.
