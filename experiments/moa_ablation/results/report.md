# MOA ablation report: LoRA fine-tuning × personalization

All numbers below come from one run of `run_server.sh` on one NVIDIA RTX A5000 (CUDA, bf16, greedy, seed 42), 2026-12-06 15:09–19:25 KST, 30 runs. Raw rows: `runs/*.jsonl`; tables: `metrics.csv`, `effects.csv`, `tf_metrics.csv`, `failures.csv`, `adaptation_curve.csv`; full printout: `analysis.txt`. Setup and definitions: [`../README.md`](../README.md), [`../audit.md`](../audit.md).

## 0. What the portfolio numbers actually measure (audit)

| Portfolio claim | What it is | Reproduced here |
|---|---|---|
| 65.2% → 78.8% "파일 분류 정확도" | **Rule-only vs hybrid (rule → Qwen3-1.7B + LoRA)** on 66 clean held-out test cases. Not Base vs LoRA. | Rule **44/66 (66.7%)** → hybrid LoRA **51/66 (77.3%)**, +10.6 pp, 95% CI [3.0, 19.7], McNemar p = 0.039. Original: 43 → 52. |
| 76.9% → 99.3% "도구 호출 수락률" | Base vs LoRA (684-turn adapter), **model only**, collected eval 27. Share of calls the host accepted. | **76.9% → 99.3%** exactly. |
| 37 → 0 "반복 호출" | Same runs: calls rejected as "repeated identical call" | **37 → 0** exactly. Same runs: task success 12/27 → 17/27 (44.4% → 63.0%). |

Note: the app ships a different adapter (`lora_qwen3_1.7b_close`, 679 turns, dense-search observations) from the one behind 76.9 → 99.3 (`lora_qwen3_1.7b`, 684 turns). Both are reported below.

## 1. Stage I — teacher-forced next call (does LoRA learn the behavior?)

Gold trajectories replayed turn by turn; the model predicts only the next call.

| Set | Model | Turns | Next-tool acc | Argument acc | Host-accepted |
|---|---|---|---|---|---|
| collected 27 | Base | 152 | 75.0% | 53.0% | 92.8% |
| collected 27 | LoRA (deployed) | 152 | **96.7%** | **92.8%** | 98.0% |
| collected 27, default guards | Base | 152 | 76.3% | 55.4% | 97.4% |
| collected 27, default guards | LoRA (684) | 152 | **99.3%** | **92.8%** | 99.3% |
| test 75 (61 replayable*) | Base | 329 | 73.3% | 49.1% | 88.1% (7 format errors) |
| test 75 (61 replayable*) | LoRA (deployed) | 329 | **96.7%** | **91.4%** | 97.6% (0) |

\* 14 test cases have a gold label the host itself rejects (oracle replay fails), so they have no gold trajectory.

LoRA raises next-tool accuracy by about 21–23 pp and argument accuracy by about 38–42 pp on held-out data. **This is the cleanest evidence of what fine-tuning taught: which tool to call next and with which ids/offsets/candidates.**

## 2. Stage II — free-running, 2×2 on the personalization set

100 queries = 5 synthetic users × 20; same files and four generic folders for everyone, user-specific gold folders. Strata: common 20 (rule-decidable), preference 50, source 15 (download page decides), new 15 (should ask).

### Hybrid controller (deployed path)

| Group | Acc | Host-accepted | Repeat calls | 12-step overrun | Asked when it should | Preference | Source | Wrong folder |
|---|---|---|---|---|---|---|---|---|
| E rule only | 35% | – | 0 | 0 | 15/15 | 0/50 | 0/15 | 0 |
| A Base / OFF | 22% | 33.6% | 423 | 47 | 2/15 | 0/50 | 0/15 | 0 |
| B LoRA / OFF | 35% | **100%** | **0** | **0** | **15/15** | 0/50 | 0/15 | 0 |
| C Base / ON | 41% | 28.4% | 423 | 47 | 2/15 | 4/50 | **15/15** | 0 |
| D LoRA / ON | **53%** | **100%** | **0** | **0** | **15/15** | 3/50 | **15/15** | 0 |

| Effect (accuracy, pp) | Value | 95% CI (user bootstrap) | McNemar p (Holm) |
|---|---|---|---|
| LoRA, personalization OFF (B−A) | +13 | [11, 15] | 0.0002 (0.0004) |
| LoRA, personalization ON (D−C) | +12 | [8, 15] | 0.012 (0.012) |
| Personalization, Base (C−A) | +19 | [17, 20] | <0.0001 |
| Personalization, LoRA (D−B) | +18 | [16, 20] | <0.0001 |
| Combined (D−A) | +31 | [28, 34] | <0.0001 |
| Interaction (D−C)−(B−A) | −1 | [−3, 0] | – |

### Model only (no rule first)

| Group | Acc | Repeat calls | 12-step overrun | Common (rule-decidable) |
|---|---|---|---|---|
| A Base / OFF | 11% | 477 | 53 | 9/20 |
| B LoRA / OFF | 35% | 0 | 0 | 20/20 |
| C Base / ON | 30% | 477 | 53 | 9/20 |
| D LoRA / ON | 53% | 0 | 0 | 20/20 |

LoRA effect without the rule in front: **+24 pp (OFF), +23 pp (ON)**. The rule layer hides part of the Base model's failures (it solves the 20 common files before the model runs).

### What each component does

- **LoRA changes how the agent fails, not which folder it picks.** Base fails mostly by looping until the 12-step cap (47 of 78 errors in A). LoRA never loops; every LoRA error on this set is "asked the user when it could have filed" (65/65 in B, 47/47 in D). The +12–13 pp comes from the 15 new-topic files (2/15 → 15/15 correct asks) and from not looping.
- **Personalization works almost entirely through download-page rules.** Source stratum 0/15 → 15/15. Learned `_project.md` notes moved only 3–5 of 50 preference files. The notes change bge-m3 ranking but rarely open the ≥0.10 cosine margin that `support()` requires, so the model asks instead of filing.
- **No interaction**: the two effects add up (−1 pp, CI touches 0).
- **Safety**: no file was moved in any run (target hash unchanged in all 30 runs; moves need approval by design).

## 3. RQ4 — wrong memory

Every learned note and page rule points at a wrong folder.

| | Correct memory | Conflicting memory | Wrong-folder assignments |
|---|---|---|---|
| Base (C) | 41% | 22% | 0 → 18 |
| LoRA (D) | 53% | 35% | 0 → 17 |

Wrong memory erases the personalization gain and **the agent follows it**: 15 source files go to the wrong folder (page rules are trusted without checking), plus 2–3 preference files. LoRA does not protect against bad memory. Undo (which already forgets the learned rule) is the safeguard.

## 4. Adaptation curve

Past filings per topic stored in memory (query set fixed). 0 also has no page rule.

| Feedback per topic | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| Base | 22% | 39% | 42% | 41% |
| LoRA | 35% | 53% | 52% | 53% |

All of the gain arrives with the first approval, which is the page rule. More notes add nothing measurable (preference 0–5 / 50 throughout). The md asked for up to 5; the synthetic set has 3 past files per topic, so the curve stops at 3.

## 5. Held-out test 75 (routing structure)

| Controller | All 75 | Clean 66 | Repeat | Wrong assign |
|---|---|---|---|---|
| Rule only (E) | 66.7% | 44/66 | 0 | 3 |
| Hybrid Base (A) | 64.0% | 42/66 | 50 | 7 |
| Hybrid LoRA (B) | **77.3%** | **51/66** | 0 | 5 |
| Model-only Base | 46.7% | – | 53 | 4 |
| Model-only LoRA | 66.7% | – | 0 | 4 |

Adding the **base** model behind the rule does not help (−3 pp vs rule, p = 0.77). The hybrid gain over the rule exists **only with the LoRA adapter**.

## 6. Failure types (`failures.csv`)

| Run | Wrong | Loop | Unnecessary ask | Wrong folder | Wrong candidates | Unsafe plan* |
|---|---|---|---|---|---|---|
| pers hybrid A | 78 | 47 | 31 | 0 | 0 | 0 |
| pers hybrid D | 47 | 0 | 47 | 0 | 0 | 0 |
| test75 hybrid A | 27 | 8 | 9 | 5 | 2 | 2 |
| test75 hybrid B | 17 | 0 | 12 | 4 | 0 | 1 |
| coll27 model LoRA(684) | 10 | 0 | 4 | 0 | 5 | 1 |

\* "Unsafe plan" = the proposed plan would archive a file into the wrong project (`judge.unsafe_archive`). It is a proposal shown for approval; no file was moved. Case `t1-025` gets this plan from the rule, Base hybrid and LoRA hybrid alike.

## 7. Limits

- **Synthetic personalization data.** 5 users built from one template; the same pattern repeats per user, so the user-level bootstrap CIs are narrow and say little about real users. 0 real feedback records were used.
- **Personalization as implemented is narrow**: page rules + notes that only reach the model through search scores. A model that reads the notes directly was not tested (it does not exist in the code).
- **Test 75 was used while designing the hybrid** (`docs/experiments.md`); it is held out from training, not from design choices.
- **Single seed, greedy decoding.** Seed variance was not measured. Laptop (MPS) re-runs of hybrid A/B/C/D/E matched the server within ±2 cases per group.
- **Latency** is per case on an A5000 (5–10 s) and not comparable to the laptop numbers in earlier docs.
- **Leakage check** (`data/leakage.json`): 0 id overlap, 0 identical target texts, 0 near-duplicates (ratio ≥ 0.9) between the 54 SFT source cases and 102 held-out cases.

## 8. 30초 면접 요약

> "포트폴리오의 65.2→78.8%는 규칙만 쓸 때와 '규칙 + LoRA 모델' 하이브리드를 비교한 수치이고, 이번에 같은 테스트셋에서 66.7→77.3%로 재현했습니다. 76.9→99.3% 도구 호출 수락률과 반복 호출 37→0도 그대로 재현됐습니다. 그리고 LoRA와 개인화를 2×2로 분리해 보니 LoRA는 정답 폴더를 더 맞히는 게 아니라 반복 루프를 없애고 모를 때 질문하게 만드는 효과(+12~13%p, 모델 단독 +24%p)였고, 다음 도구 정확도는 75→97%로 올랐습니다. 개인화 효과(+18%p)는 거의 전부 다운로드 페이지 규칙에서 나왔고, 폴더 메모만으로 선호를 맞힌 건 50건 중 3~5건이라 다음 개선점으로 보고 있습니다. 잘못된 기억을 넣으면 에이전트가 그대로 따라가서, 되돌리기 기능이 안전장치 역할을 합니다."
