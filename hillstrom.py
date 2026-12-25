"""Three-arm Hillstrom RCT. Python 3.11+, pandas/numpy/scipy/scikit-learn.

Validate the complete input before fitting and evaluating policies.
See docs/hillstrom.md for estimands, assumptions, data lineage and limitations.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
from urllib.request import urlopen

import numpy as np
import pandas as pd
from scipy.stats import chi2, chisquare, norm
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.tree import DecisionTreeRegressor
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "hillstrom.csv"
OUT = ROOT / "output"
SOURCE = ("https://www.minethatdata.com/"
          "Kevin_Hillstrom_MineThatData_E-MailAnalytics_DataMiningChallenge_2008.03.20.csv")
DATA_URL = ("https://raw.githubusercontent.com/W-Tran/uplift-modelling/master/data/hillstrom/"
              "Kevin_Hillstrom_MineThatData_E-MailAnalytics_DataMiningChallenge_2008.03.20.csv")
CANONICAL_SHA256 = "0e5893329d8b93cefecc571777672028290ab69865718020c78c7284f291aece"
ARM = ("Control", "Mens", "Womens")
TREATMENT = {"No E-Mail": 0, "Mens E-Mail": 1, "Womens E-Mail": 2}
SEED = 20261226
FEATURES = ["recency", "history", "mens", "womens", "newbie", "zip_code", "channel"]
OUTCOMES = ["conversion", "visit", "spend"]


def summarize(df):
    t = df.groupby("arm").agg(n=("spend", "size"), visits=("visit", "sum"),
                              conversions=("conversion", "sum"), visit_rate=("visit", "mean"),
                              conversion_rate=("conversion", "mean"), mean_spend=("spend", "mean"))
    t = t.reindex(range(3))
    t.index = pd.Index(ARM, name="arm")
    return t.reset_index()


def validate(raw):
    if len(raw) < 2_000_000 or raw.lstrip().startswith(b"<"):
        raise ValueError("Expected the original ~3.9 MB Hillstrom CSV. Received a partial or HTML file.")
    canonical = raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    if hashlib.sha256(canonical).hexdigest() != CANONICAL_SHA256:
        raise ValueError("Unexpected Hillstrom version or row order. Use the documented CSV.")
    d = pd.read_csv(io.BytesIO(raw))
    d.columns = d.columns.str.strip().str.lower()
    required = FEATURES + ["segment", "history_segment"] + OUTCOMES
    if set(d) != set(required) or len(d) != 64000 or d.isna().any().any():
        raise ValueError("Expected the complete 64,000-row Hillstrom CSV with 12 non-null fields")
    d["arm"] = d.segment.map(TREATMENT)
    d["zip_code"] = d.zip_code.replace("Surburban", "Suburban")
    if (d.arm.isna().any() or set(d.channel) != {"Web", "Phone", "Multichannel"}
            or set(d.zip_code) != {"Rural", "Urban", "Suburban"}
            or not d.recency.isin(range(1, 13)).all()
            or not d[["mens", "womens", "newbie", "conversion", "visit"]].isin([0, 1]).all().all()
            or not np.isfinite(d[["history", "spend"]]).all().all()
            or (d[["history", "spend"]] < 0).any().any()
            or (d.conversion > d.visit).any()
            or ((d.spend > 0) != (d.conversion == 1)).any()):
        raise ValueError("Invalid arm, predictor or post-campaign outcome")
    counts = summarize(d)[["n","visits","conversions"]].to_numpy()
    if not np.array_equal(counts, [[21306,2262,122],[21307,3894,267],[21387,3238,189]]):
        raise ValueError("Unexpected assignment or event counts")
    return d


def read_raw(path):
    if path.exists():
        raw = path.read_bytes()
        return validate(raw), hashlib.sha256(raw).hexdigest(), "local"
    errors = []
    for url in (DATA_URL, SOURCE):
        try:
            with urlopen(url, timeout=35) as req:
                raw = req.read()
            df = validate(raw)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            return df, hashlib.sha256(raw).hexdigest(), url
        except (OSError, ValueError) as e:
            errors.append(str(e))
    raise RuntimeError(f"Download failed. Place the original CSV in {path}. Errors: {errors}")


def holm(p):
    p = np.array(p, float)
    order = np.argsort(p)
    adjusted = np.empty_like(p)
    adjusted[order] = np.minimum(1, np.maximum.accumulate(p[order] * np.arange(len(p), 0, -1)))
    return adjusted


def contrasts(arms, spend_variances=None):
    """Unpooled randomization-based SE. Holm within each outcome, pointwise CIs."""
    rows = []
    for metric in OUTCOMES:
        y = arms["mean_spend" if metric == "spend" else metric + "_rate"].to_numpy()
        n = arms.n.to_numpy()
        var = y * (1-y) * n/(n-1) if metric != "spend" else spend_variances
        for a, b in [(1, 0), (2, 0), (1, 2)]:
            diff = y[a] - y[b]
            se = np.nan if var is None else np.sqrt(var[a]/n[a] + var[b]/n[b])
            p = 2*norm.sf(abs(diff/se)) if se > 0 else np.nan
            rows.append([metric, ARM[a], ARM[b], diff, diff-1.96*se, diff+1.96*se, p])
    out = pd.DataFrame(rows, columns="metric arm reference delta ci_low ci_high p_value".split())
    out["p_holm"] = out.groupby("metric").p_value.transform(holm)
    return out


def economics(ate):
    rows = []
    select = ate[(ate.metric == "spend") & (ate.reference == "Control")]
    for a in select.itertuples(index=False):
        for margin in [0.20, 0.35, 0.50]:
            for cost in [0.02, 0.10, 0.20, 0.30]:
                rows.append([a.arm, margin, cost, margin*a.delta, 1000*(margin*a.delta-cost),
                             1000*(margin*a.ci_low-cost), 1000*(margin*a.ci_high-cost)])
    return pd.DataFrame(rows, columns="arm margin cost break_even_cost net_per_1k ci_low ci_high".split())


def next_trial(baseline):
    """Future two-arm trial, equal allocation, two-sided alpha=.05, 80% power."""
    rows = []
    for lift in [0.001, 0.002, 0.003, 0.005]:
        p1, pooled = baseline + lift, baseline + lift/2
        n = int(np.ceil(((norm.ppf(.975)*np.sqrt(2*pooled*(1-pooled))
                         +norm.ppf(.8)*np.sqrt(baseline*(1-baseline)+p1*(1-p1)))/lift)**2))
        rows.append([baseline, lift, 0.05, 0.80, n, 2*n])
    return pd.DataFrame(rows, columns="baseline absolute_lift alpha power per_arm total".split())


def channel_scenario(d, margin=.35, cost=.10, cap=12800):
    """In-sample planning exercise. Never use it as an out-of-sample policy evaluation."""
    channels = ["Multichannel", "Phone", "Web"]
    size = d.groupby("channel").size().loc[channels].to_numpy()
    table = d.groupby(["channel", "arm"])[["conversion", "spend"]].mean().unstack().loc[channels]
    means = table["spend"].to_numpy()
    rates = table["conversion"].to_numpy()
    conv = rates[:, 1:]-rates[:, [0]]
    source = "in_sample"
    delta = means[:, 1:] - means[:, [0]]
    net = margin*delta-cost
    choice, remaining = np.argmax(net, axis=1), cap
    rows = []
    for i in np.argsort(-net.max(axis=1)):
        j = choice[i]
        count = min(remaining, size[i]) if net[i, j] > 0 else 0
        remaining -= count
        rows.append([source, channels[i], size[i], *conv[i], *delta[i], ARM[j+1], count,
                     count*cost, count*net[i, j]])
    return pd.DataFrame(rows, columns=("basis channel pool mens_conversion_lift womens_conversion_lift "
                                      "mens_sales_lift womens_sales_lift selected contacts outlay "
                                      "in_sample_net").split())


def subgroup(d):
    groups = []
    for dim in ["channel", "newbie", "mens", "womens"]:
        for value, sub in d.groupby(dim):
            arms = summarize(sub)
            cmp = contrasts(arms, sub.groupby("arm").spend.var().to_numpy())
            cmp = cmp[cmp.reference == "Control"].drop(columns="p_holm")
            cmp["dimension"], cmp["level"], cmp["n"] = dim, str(value), len(sub)
            groups.append(cmp)
    g = pd.concat(groups, ignore_index=True)
    g["p_holm"] = g.groupby("metric").p_value.transform(holm)
    return g


def heterogeneity(g):
    """Within one partition, strata are disjoint. Test equality of their effects."""
    rows = []
    for (dimension, arm, metric), sub in g.groupby(["dimension", "arm", "metric"]):
        effect = sub.delta.to_numpy()
        sd = (sub.ci_high.to_numpy() - sub.ci_low.to_numpy())/3.92
        if not np.all(np.isfinite(sd) & (sd > 0)):
            continue
        weights = sd**(-2)
        q = np.sum(weights * (effect - np.average(effect, weights=weights))**2)
        rows.append([dimension, arm, metric, q, len(sub)-1, chi2.sf(q, len(sub)-1)])
    out = pd.DataFrame(rows, columns="dimension arm metric statistic df p_value".split())
    out["p_holm"] = out.groupby("metric").p_value.transform(holm)
    return out


def design(d):
    x = pd.get_dummies(d[FEATURES], columns=["zip_code", "channel"], dtype=float)
    x["history"] = np.log1p(x.history)
    # Interactions are fixed in advance. Do not use any post-treatment variables.
    x["dual"] = x.mens * x.womens
    x["recent_new"] = (x.recency <= 3) * x.newbie
    return x.astype(float)


def balance(x, arms):
    rows = []
    for a in [1, 2]:
        left, right = x[arms == a], x[arms == 0]
        diff = left.mean() - right.mean()
        sd = np.sqrt(0.5*(left.var() + right.var()))
        rows += [[ARM[a], col, left[col].mean(), right[col].mean(), diff[col]/sd[col]]
                 for col in x.columns]
    return pd.DataFrame(rows, columns="arm feature mean_treated mean_control smd".split())


def honest_forest(x, t, y, x_eval, seed, trees=200, leaf=550):
    """Honest causal forest for a binary RCT, splitting on transformed outcomes.

    A subsample of half the eligible observations is split into disjoint structure
    and estimation halves. Under equiprobable assignment, 2(2T-1)(Y-c) has
    conditional expectation tau(x) for any fixed c. Leaf estimates are actual
    arm-mean differences computed only in the estimation subsample.
    """
    rng = np.random.default_rng(seed)
    pred = np.zeros(len(x_eval))
    for _ in range(trees):
        split, estimate = np.array_split(rng.permutation(len(x))[:len(x)//2], 2)
        ystar = 2*(2*t[split]-1)*y[split]
        model = DecisionTreeRegressor(min_samples_leaf=leaf, max_depth=4,
                                      max_features=0.65, random_state=int(rng.integers(2**31-1)))
        model.fit(x[split], ystar)
        node = model.apply(x[estimate])
        width = model.tree_.node_count
        means = []
        for arm in [0, 1]:
            mask = t[estimate] == arm
            vals = y[estimate][mask]
            sizes = np.bincount(node[mask], minlength=width)
            sums = np.bincount(node[mask], weights=vals, minlength=width)
            means.append(np.divide(sums, sizes, out=np.full(width, vals.mean()), where=sizes>=15))
        pred += (means[1] - means[0])[model.apply(x_eval)]
    return pred/trees


def allocate(scores, cap, positive=False):
    """Optimal equal-cost action per customer under an upper contact limit."""
    if not 0 <= cap <= len(scores) or not np.isfinite(scores).all():
        raise ValueError("Invalid scores or capacity")
    choice = np.argmax(scores, axis=1)
    best = scores[np.arange(len(scores)), choice]
    rank = np.argsort(-best, kind="stable")
    if positive:
        rank = rank[best[rank] > 0]
    picks = rank[:cap]
    actions = np.zeros(len(scores), dtype=int)
    actions[picks] = choice[picks]+1
    return actions


def dr_scores(t, y, mu):
    """Known propensity 1/3. Each column is the orthogonal score for that arm."""
    score = mu.copy()
    idx = np.arange(len(t)), t
    score[idx] += 3 * (y - mu[idx])
    return score


def relative(scores, action):
    return scores[np.arange(len(action)), action] - scores[:, 0]


def ci(v):
    mean, error = np.mean(v), 1.96*np.std(v, ddof=1)/np.sqrt(len(v))
    return mean, mean-error, mean+error


def fit_and_score(df, trees=200, leaf=550):
    x = design(df).to_numpy()
    t, y, s = (df[v].to_numpy() for v in ["arm", "conversion", "spend"])
    rng = np.random.default_rng(SEED)
    # Fixed, independent of outcomes and assignment. Holdout is touched only for scoring.
    tr, te = np.split(rng.permutation(len(df)), [int(0.6*len(df))])
    x = (x-x[tr].mean(axis=0)) / np.maximum(x[tr].std(axis=0), 1e-8)
    p, mu = np.zeros((len(te), 3)), np.zeros((len(te), 3))
    diag = []
    for a in range(3):
        train = tr[t[tr] == a]
        model = LogisticRegression(C=0.1, max_iter=500).fit(x[train], y[train])
        p[:, a] = model.predict_proba(x[te])[:, 1]
        mu[:, a] = p[:, a] * s[train][y[train] == 1].mean()
        flag = t[te] == a
        diag.append([ARM[a], len(train), flag.sum(), y[te][flag].sum(),
                     roc_auc_score(y[te][flag], p[flag, a]), brier_score_loss(y[te][flag], p[flag, a])])

    forest = np.empty((len(te), 2))
    for a in [1, 2]:
        train = tr[np.isin(t[tr], [0, a])]
        forest[:, a-1] = honest_forest(x[train], (t[train]==a).astype(int),
                                       y[train], x[te], SEED+a, trees, leaf)
    cy = dr_scores(t[te], y[te], p)
    sy = dr_scores(t[te], s[te], mu)
    ips = dr_scores(t[te], s[te], np.zeros_like(mu))
    # Random audience benchmark gets the top single message from training data only.
    winner = 1 + np.argmax([np.mean(s[tr][t[tr]==a]) for a in [1, 2]])
    lottery = rng.permutation(len(te))
    report, deciles, sensitivity, comparisons = [], [], [], []
    rules = {"response": p[:, 1:], "t_uplift": p[:, 1:] - p[:, [0]],
             "honest_forest": forest, "revenue_uplift": mu[:, 1:] - mu[:, [0]]}
    for rule, scores in rules.items():
        nominated = scores.argmax(axis=1)+1
        order = np.argsort(-scores.max(axis=1), kind="stable")
        for i, idx in enumerate(np.array_split(order, 10), 1):
            deciles.append([rule, i, len(idx), scores.max(axis=1)[idx].mean(),
                            *ci(relative(cy, nominated)[idx]), relative(sy, nominated)[idx].mean()])
    for share in [0.10, 0.20, 0.30, 0.50, 1.0]:
        cap = int(len(te)*share)
        random_a = np.zeros(len(te), dtype=int)
        random_a[lottery[:cap]] = winner
        choices = {"no_send": np.zeros_like(random_a), "random_single": random_a,
                   **{k: allocate(v, cap) for k, v in rules.items()}}
        for margin in [0.20, 0.35, 0.50]:
            for cost in [0.02, 0.10, 0.20, 0.30]:
                a = allocate(margin*rules["revenue_uplift"] - cost, cap, positive=True)
                value = 1000*(margin*relative(sy, a) - cost*(a>0))
                sensitivity.append([share, margin, cost, cap, cap*cost, (a>0).sum(),
                                    (a>0).sum()*cost, *ci(value)])
                if (margin, cost) == (0.35, 0.10):
                    choices["net_optimizer"] = a
        values = {k: 1000*(0.35*relative(sy, a) - 0.10*(a>0)) for k, a in choices.items()}
        # Integrate out the uniform audience draw. The single message was frozen
        # using training spend; each candidate has inclusion probability cap/n.
        rate = cap / len(te)
        marginal = np.full(len(te), winner, dtype=int)
        expected = 1000 * rate * (0.35*relative(sy, marginal) - 0.10)
        for k, v in {**values, "random_expected": expected}.items():
            comparisons.append([share, k, len(te), cap, ARM[winner], *ci(v), *ci(v-expected)])
        for k, a in choices.items():
            report.append([share, k, len(te), cap, (a==1).sum(), (a==2).sum(), (a>0).sum()*0.10,
                           1000*relative(cy, a).mean(), 1000*relative(sy, a).mean(),
                           1000*relative(ips, a).mean(), *ci(values[k]),
                           *ci(values[k]-values["response"]), *ci(values[k]-values["random_single"])])

    return {
        "policy_expected": pd.DataFrame(comparisons, columns=(
            "cap_share policy n cap benchmark_arm net_per_1k ci_low ci_high vs_expected "
            "expected_low expected_high").split()),
        "models": pd.DataFrame(diag, columns="arm train_n test_n test_conversions roc_auc brier".split()),
        "deciles": pd.DataFrame(deciles, columns=("policy decile n mean_score conversion_lift ci_low "
                                                  "ci_high spend_lift").split()),
        "policy": pd.DataFrame(report, columns=(
            "cap_share policy n cap mens womens total_cost incremental_orders_per_1k sales_per_1k "
            "sales_ips_per_1k net_per_1k ci_low ci_high vs_response response_low response_high "
            "vs_random random_low random_high").split()),
        "sensitivity": pd.DataFrame(sensitivity, columns=(
            "cap_share margin cost cap budget contacts total_cost net_per_1k ci_low ci_high").split())
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=RAW)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    tables = {}
    d, digest, source = read_raw(args.input)
    arms = summarize(d)
    var = d.groupby("arm").spend.var().to_numpy()
    meta = {"mode": "customer_level", "source": DATA_URL, "loaded_from": source, "sha256": digest,
            "crlf_sha256": CANONICAL_SHA256,
            "seed": SEED, "train_share": 0.60, "margin": 0.35, "contact_cost": 0.10,
            "optimizer_cap_share": 0.20}
    tables["balance"] = balance(design(d), d.arm)
    tables["cate"] = subgroup(d)
    tables["heterogeneity"] = heterogeneity(tables["cate"])
    with threadpool_limits(limits=1):
        tables.update(fit_and_score(d))
    tables["arms"] = arms
    tables["ate"] = contrasts(arms, var)
    tables["economics"] = economics(tables["ate"])
    tables["next_trial"] = next_trial(arms.conversion_rate.iloc[0])
    tables["channel_scenario"] = channel_scenario(d)
    meta.update(n=int(arms.n.sum()), srm_p=float(chisquare(arms.n).pvalue), tables=list(tables))
    args.out.mkdir(parents=True, exist_ok=True)
    for label, table in tables.items():
        table.to_csv(args.out / f"hillstrom_{label}.csv", index=False, float_format="%.12g")
    (args.out / "hillstrom_run.json").write_text(json.dumps(meta, indent=2)+"\n", encoding="utf8")
    print(json.dumps(meta, indent=2))
    print(tables["ate"].to_string(index=False))


if __name__ == "__main__":
    main()
