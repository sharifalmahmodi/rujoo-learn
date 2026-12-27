# CI learning-equity gate fixtures

`baseline.json` / `passing.json`: RUJOO policy, seed 7, 24 simulated
learners (disclosed simulator — not classroom outcomes).
`regressed.json`: plain curriculum order on the same cohort; the gate
must exit 1 naming the retained / worst-quartile / mastered drops.

```bash
rujoo gate --baseline examples/ci-gate/baseline.json \
  --candidate examples/ci-gate/passing.json    # exit 0
rujoo gate --baseline examples/ci-gate/baseline.json \
  --candidate examples/ci-gate/regressed.json  # exit 1
```
