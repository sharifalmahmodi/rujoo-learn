#!/usr/bin/env python3
"""Fit the adapted-PFA mastery model on ASSISTments 2009-2010.

Usage: python scripts/train.py path/to/skill_builder_data_corrected_collapsed.csv
Writes src/rujoo/model.json and docs/evaluation.json (real-data section).
NumPy if available (training only; shipped inference is pure Python). Split is by learner (grouped), so no learner appears
in both train and test; a second split holds out whole schools.
Data: ASSISTments 2009-2010 skill-builder, free to use per
https://sites.google.com/site/assistmentsdata/home/2009-2010-assistment-data
"""
import csv
import hashlib
import json
import math
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FEATURES = ["logatt", "rate", "streak_cap", "loggap", "gap_big", "loguatt",
            "urate", "skillrate", "hintrate", "attcnt", "rate_logatt",
            "urate_skill", "failrate"]


def is_test(key):
    return int(hashlib.md5(str(key).encode()).hexdigest()[:8], 16) % 5 == 0


def load_rows(path):
    rows = []
    with open(path, encoding="latin1", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("skill_id") in (None, "", "NA"):
                continue
            rows.append({
                "order": int(row["order_id"]), "user": row["user_id"],
                "school": row["school_id"], "skill": row["skill_id"],
                "correct": int(row["correct"]),
                "hints": int(row["hint_count"] or 0),
                "attempts": int(row["attempt_count"] or 1),
            })
    rows.sort(key=lambda r: (r["user"], r["order"]))
    return rows


def extract(rows, skill_rates, global_rate):
    """One feature row per interaction, using only prior history."""
    state, ustate, uidx = {}, {}, {}
    out = []
    for r in rows:
        u, sk = r["user"], r["skill"]
        idx = uidx.get(u, 0)
        uidx[u] = idx + 1
        att, cor, streak, last, hints, attcnt = state.get((u, sk), (0, 0, 0, idx, 0, 0))
        gap = idx - last - 1 if att else 0
        uatt, ucor = ustate.get(u, (0, 0))
        rate = cor / att if att else 0.5
        urate = ucor / uatt if uatt else 0.5
        srate = skill_rates.get(sk, global_rate)
        logatt = math.log1p(att)
        feats = {
            "logatt": logatt, "rate": rate, "streak_cap": min(streak, 5),
            "loggap": math.log1p(gap), "gap_big": 1.0 if gap >= 20 else 0.0,
            "loguatt": math.log1p(uatt), "urate": urate, "skillrate": srate,
            "hintrate": hints / att if att else 0.0,
            "attcnt": attcnt / att if att else 1.0,
            "rate_logatt": rate * logatt, "urate_skill": urate * srate,
            "failrate": (att - cor) / att if att else 0.0,
            "logcor": math.log1p(cor), "logfail": math.log1p(att - cor),
        }
        out.append({**feats, "y": r["correct"], "user": u, "school": r["school"],
                    "skill": sk, "att": att, "gap": gap})
        state[(u, sk)] = (att + 1, cor + r["correct"],
                          streak + 1 if r["correct"] else 0, idx,
                          hints + r["hints"], attcnt + r["attempts"])
        ustate[u] = (uatt + 1, ucor + r["correct"])
    return out


def fit_logreg(data, features, lam=10.0, iters=400, lr=0.5):
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        X = np.array([[d[f] for f in features] for d in data], dtype=float)
        y = np.array([d["y"] for d in data], dtype=float)
        mu, sd = X.mean(0), X.std(0)
        sd[sd == 0] = 1.0
        Xn = (X - mu) / sd
        w = np.zeros(len(features)); b = 0.0
        for _ in range(iters):
            z = Xn @ w + b
            p = 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))
            w -= lr * (Xn.T @ (p - y) / len(y) + lam * w / len(y))
            b -= lr * float(np.mean(p - y))
        return {"weights": {f: float(w[i]) for i, f in enumerate(features)},
                "intercept": float(b),
                "means": {f: float(mu[i]) for i, f in enumerate(features)},
                "sds": {f: float(sd[i]) for i, f in enumerate(features)}}

    n = len(data)
    means = {f: sum(d[f] for d in data) / n for f in features}
    sds = {}
    for f in features:
        var = sum((d[f] - means[f]) ** 2 for d in data) / n
        sds[f] = math.sqrt(var) or 1.0
    weights = {f: 0.0 for f in features}
    intercept = 0.0
    for _ in range(iters):
        grad = {f: 0.0 for f in features}
        grad_b = 0.0
        for d in data:
            z = intercept + sum(weights[f] * (d[f] - means[f]) / sds[f] for f in features)
            p = 1.0 / (1.0 + math.exp(-max(-30, min(30, z))))
            err = p - d["y"]
            grad_b += err
            for f in features:
                grad[f] += err * (d[f] - means[f]) / sds[f]
        for f in features:
            weights[f] -= lr * (grad[f] / n + lam * weights[f] / n)
        intercept -= lr * grad_b / n
    return {"weights": weights, "intercept": intercept, "means": means, "sds": sds}


def predict(model, features, d):
    z = model["intercept"] + sum(
        model["weights"][f] * (d[f] - model["means"][f]) / model["sds"][f]
        for f in features)
    return 1.0 / (1.0 + math.exp(-max(-30, min(30, z))))


def auc(pairs):
    pairs = sorted(pairs, key=lambda t: t[1])
    n_pos = sum(y for y, _ in pairs)
    n_neg = len(pairs) - n_pos
    if not n_pos or not n_neg:
        return None
    rank_sum, i = 0.0, 0
    while i < len(pairs):
        j = i
        while j < len(pairs) and pairs[j][1] == pairs[i][1]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        rank_sum += avg_rank * sum(pairs[k][0] for k in range(i, j))
        i = j
    return (rank_sum - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)


def metrics(pairs):
    ll = -sum(y * math.log(min(max(p, 1e-6), 1 - 1e-6))
              + (1 - y) * math.log(1 - min(max(p, 1e-6), 1 - 1e-6))
              for y, p in pairs) / len(pairs)
    return {"n": len(pairs), "auc": round(auc(pairs), 4), "logloss": round(ll, 4)}


def bkt_pairs(rows, forget_tau=None):
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from rujoo.mastery import BKT
    models, last_idx, uidx, pairs = {}, {}, {}, []
    for r in rows:
        u = r["user"]
        idx = uidx.get(u, 0)
        uidx[u] = idx + 1
        key = (u, r["skill"])
        gap = idx - last_idx[key] - 1 if key in last_idx else 0
        model = models.setdefault(key, BKT(forget_tau=forget_tau))
        if is_test(u) and key in last_idx:
            pairs.append((r["correct"], model.predict(gap)))
        model.update(r["correct"], gap)
        last_idx[key] = idx
    return pairs


def main():
    path = sys.argv[1]
    rows = load_rows(path)
    train_rows = [r for r in rows if not is_test(r["user"])]
    global_rate = sum(r["correct"] for r in train_rows) / len(train_rows)
    agg = defaultdict(lambda: [0, 0])
    for r in train_rows:
        agg[r["skill"]][0] += r["correct"]
        agg[r["skill"]][1] += 1
    skill_rates = {sk: (c + global_rate * 50) / (n + 50)
                   for sk, (c, n) in agg.items()}
    data = extract(rows, skill_rates, global_rate)
    train = [d for d in data if not is_test(d["user"])]
    test = [d for d in data if is_test(d["user"])]

    results = {}
    # Baselines + adaptation, same test learners, same interactions.
    results["skill_rate_only"] = metrics([(d["y"], d["skillrate"]) for d in test])
    pfa = fit_logreg(train, ["logcor", "logfail"])
    results["pfa_original"] = metrics(
        [(d["y"], predict(pfa, ["logcor", "logfail"], d)) for d in test])
    adapted = fit_logreg(train, FEATURES)
    test_pairs = [(d["y"], predict(adapted, FEATURES, d)) for d in test]
    results["adapted_pfa"] = metrics(test_pairs)
    results["adapted_pfa_prior_attempt"] = metrics(
        [(d["y"], predict(adapted, FEATURES, d)) for d in test if d["att"] >= 1])
    results["adapted_pfa_long_gap"] = metrics(
        [(d["y"], predict(adapted, FEATURES, d)) for d in test if d["gap"] >= 20])
    no_gap = [f for f in FEATURES if "gap" not in f]
    no_gap_model = fit_logreg(train, no_gap)
    results["adapted_pfa_no_gap_ablation"] = metrics(
        [(d["y"], predict(no_gap_model, no_gap, d)) for d in test])
    results["bkt_plain"] = metrics(bkt_pairs(rows))
    results["bkt_forget_tau400"] = metrics(bkt_pairs(rows, forget_tau=400))

    # Calibration of the adapted model on test learners.
    bins = []
    for lo in range(0, 10):
        sel = [(y, p) for y, p in test_pairs if lo / 10 <= p < (lo + 1) / 10]
        if sel:
            bins.append({"bin": f"{lo/10:.1f}-{(lo+1)/10:.1f}", "n": len(sel),
                         "predicted": round(sum(p for _, p in sel) / len(sel), 3),
                         "observed": round(sum(y for y, _ in sel) / len(sel), 3)})
    results["calibration"] = bins

    # Generalisation: hold out whole schools.
    school_train = [d for d in data if not is_test("school:" + d["school"])]
    school_test = [d for d in data if is_test("school:" + d["school"])]
    school_model = fit_logreg(school_train, FEATURES)
    results["adapted_pfa_held_out_schools"] = metrics(
        [(d["y"], predict(school_model, FEATURES, d)) for d in school_test])

    opportunity = defaultdict(lambda: [0, 0])
    seen = defaultdict(int)
    for r in rows:
        seen[(r["user"], r["skill"])] += 1
        opp = min(seen[(r["user"], r["skill"])], 6)
        opportunity[opp][0] += r["correct"]
        opportunity[opp][1] += 1

    evaluation = {
        "dataset": {
            "name": "ASSISTments 2009-2010 skill-builder (corrected, collapsed)",
            "interactions_with_skill": len(rows),
            "learners": len({r["user"] for r in rows}),
            "skills": len({r["skill"] for r in rows}),
            "schools": len({r["school"] for r in rows}),
            "correct_rate": round(sum(r["correct"] for r in rows) / len(rows), 4),
            "split": "grouped by learner, md5(user_id) % 5 == 0 is test",
            "train_interactions": len(train), "test_interactions": len(test),
            "correct_rate_by_opportunity": {
                str(k): round(c / n, 4) for k, (c, n) in sorted(opportunity.items())},
        },
        "mastery_model": results,
    }
    model_out = {**adapted, "global_rate": round(global_rate, 4),
                 "skill_rates": {k: round(v, 4) for k, v in
                                 sorted(skill_rates.items()) if agg[k][1] >= 200},
                 "trained_on": "ASSISTments 2009-2010 skill-builder, train split"}
    with open(os.path.join(ROOT, "src/rujoo/model.json"), "w", encoding="utf-8") as fh:
        json.dump(model_out, fh, indent=1)
    eval_path = os.path.join(ROOT, "docs/evaluation.json")
    existing = {}
    if os.path.exists(eval_path):
        try:
            existing = json.load(open(eval_path, encoding="utf-8"))
        except ValueError:
            existing = {}
    existing.update(evaluation)
    with open(eval_path, "w", encoding="utf-8") as fh:
        json.dump(existing, fh, indent=1, ensure_ascii=False)
    print(json.dumps(evaluation, indent=1))


if __name__ == "__main__":
    main()
