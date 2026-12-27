# WorldStage R25 research checkpoint

This branch preserves the cumulative R1–R24 source changes on PR #3 commit `1485bacb63c53be2912b8e0c064b1fc804c1b4c3`, plus the R25 offline counterfactual experiment. It is a research checkpoint, not a merged release. The initial decision is externally selected, downstream choices are simulated, and prose is editorially authored from the evidence, not engine-native autonomous prose. No professional-author or audience validation is claimed.

## Reproduce R25 (Python 3.12)

From the repo root, with the project's dependencies available:

```sh
export PYTHONPATH=.
for seed in 55 4701 4802; do
  python experiments/replay-r24/run_work.py --seed "$seed" --out "experiments/r24fix-$seed/world.db"
done
for pair in '55 ming' '55 jun' '4701 kai' '4701 ming' '4701 jun' '4802 kai'; do
  python experiments/replay-r25/branch.py $pair
done
python experiments/replay-r25/verify.py
python experiments/replay-r25/compare.py
```

Use a fresh checkout for reruns; the runner avoids duplicate concurrent cases via lock directories. The JSON manifests record the original observed snapshots and expected branch evidence. Generated databases, cache files and full replay archives are intentionally excluded; regenerate them using the commands above. The patches in `patch-history` preserve intermediate iterations, are historical only, and must NOT be reapplied to the cumulative source. R24 includes an additional patch and R25 changes no production rules.

Local unit-test entry points: `PYTHONPATH=. python -m unittest discover -s tests -p 'test_work_offer_trace.py'` and `PYTHONPATH=. python -m unittest discover -s tests -p 'test_novel_brief.py'`.

## Checkpoint limitations

The legacy `test_plot_engine.py` suite is not green at this checkpoint: two scene-selection tests hit StopIteration and one callback validation test reports three X3 issues instead of two. The branch intentionally preserves the R25 research snapshot rather than claiming production readiness. The work-offer, novel-brief, and founding-consent targeted suites pass. Do not merge before reviewing the regression failures.
