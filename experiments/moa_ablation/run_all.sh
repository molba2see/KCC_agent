#!/bin/zsh
# Full experiment, sequential on one Apple GPU. Logs to results/run_all.log.
cd "$(dirname "$0")"; source env.sh; set -e
R() { echo "== $*"; $PY run_eval.py "$@" > /dev/null; }
# Stage II, personalization set (2x2 + baseline + RQ4)
R --set pers --group E
for g in A B C D; do R --set pers --group $g --mode hybrid; done
for g in A B C D; do R --set pers --group $g --mode model; done
for g in C_conflict D_conflict; do R --set pers --group $g --mode hybrid; done
# Adaptation curve: 0/1/2 past filings per topic (3 = groups C/D)
for m in C D; do for k in 0 1 2; do R --set pers --group ${m}_k$k --mode hybrid; done; done
# Reproduction of portfolio numbers
R --set coll27 --group A --mode model --guards reproduce
R --set coll27 --group B --mode model --guards reproduce --adapter 684
R --set test75 --group E
R --set test75 --group A --mode hybrid
R --set test75 --group B --mode hybrid
R --set test75 --group A --mode model
R --set test75 --group B --mode model
# Stage I, teacher-forced next call on held-out trajectories
for s in coll27 test75; do for g in A B; do R --set $s --group $g --stage tf; done; done
R --set coll27 --group B --stage tf --adapter 684 --guards reproduce
R --set coll27 --group A --stage tf --guards reproduce
echo DONE
