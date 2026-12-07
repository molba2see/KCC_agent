#!/bin/bash
# Full study on one CUDA GPU, all groups in one environment (so every comparison is within one backend).
# Start detached:  tmux new -d -s moa './run_server.sh > results/server.log 2>&1'
cd "$(dirname "$0")"; source env.sh; set -e; mkdir -p results/runs
R() { echo "== $(date +%T) $*"; $PY run_eval.py "$@" > /dev/null; }
R --set pers --group E
for m in hybrid model; do for g in A B C D; do R --set pers --group $g --mode $m; done; done
for g in C_conflict D_conflict; do R --set pers --group $g --mode hybrid; done
for m in C D; do for k in 0 1 2; do R --set pers --group ${m}_k$k --mode hybrid; done; done
R --set coll27 --group A --mode model --guards reproduce
R --set coll27 --group B --mode model --guards reproduce --adapter 684
R --set test75 --group E
for m in hybrid model; do for g in A B; do R --set test75 --group $g --mode $m; done; done
for s in coll27 test75; do for g in A B; do R --set $s --group $g --stage tf; done; done
R --set coll27 --group A --stage tf --guards reproduce
R --set coll27 --group B --stage tf --guards reproduce --adapter 684
$PY analyze_results.py > results/analysis.txt
echo DONE $(date +%T)
