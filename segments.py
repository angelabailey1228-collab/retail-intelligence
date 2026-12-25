"""Fit pre-October household clusters and evaluate frozen lists on Q4.

Inputs are produced in PostgreSQL. Only aggregate tables leave the private area.
Run from any directory with python scripts/segments.py.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / 'data' / 'private' / 'households.csv'
OUT = ROOT / 'output'
SEED = 20261226
RFM = ['recency', 'frequency', 'monetary']
SHARES = ['deal_share', 'private_share', 'top_store_share']
FEATURES = RFM + SHARES + ['active_months']
TARGETS = ['future_sales', 'future_orders']
CAPS = np.array([0.10, 0.20, 0.30])
REPEATS, DRAWS = 16, 1500


def read_panel(path: Path) -> pd.DataFrame:
    panel = pd.read_csv(path, dtype={'household_id': str})
    if panel['household_id'].isna().any() or not panel['household_id'].is_unique:
        raise ValueError('Expected one row per distinct household')
    panel = panel.sort_values('household_id').reset_index(drop=True)
    frame = panel[FEATURES + TARGETS].apply(pd.to_numeric, errors='raise').astype(float)
    if not np.isfinite(frame.to_numpy()).all() or frame.lt(0).any().any():
        raise ValueError('Check SQL null handling and the nonnegative metric contract')
    if frame[SHARES].gt(1).any().any() or not frame.active_months.between(1, 9).all():
        raise ValueError('Expected shares in [0,1] and active_months in [1,9]')
    if (frame.frequency < frame.active_months).any() or not frame.recency.between(1, 273).all():
        raise ValueError('Check history start and cutoff')
    if (frame.future_orders.eq(0) & frame.future_sales.ne(0)).any() or frame.future_sales.sum() <= 0:
        raise ValueError('Check Q4 coverage')
    return frame


def fit_transform(train: np.ndarray, apply: np.ndarray, shrink: bool = True):
    """Fit preprocessing on history rows in the current training subset only."""
    cap = np.quantile(train[:, :3], .99, axis=0)
    center = train[:, 3:6].mean(axis=0)

    def prepare(values: np.ndarray):
        a = values.copy()
        a[:, :3] = np.log1p(np.minimum(a[:, :3], cap))
        if shrink:
            # Frequency is a reliability proxy, not a binomial trial denominator.
            reliability = values[:, 1:2] / (values[:, 1:2] + 5)
            a[:, 3:6] = center + reliability * (a[:, 3:6] - center)
        return a

    x = prepare(train)
    scaler = StandardScaler().fit(x)
    return scaler.transform(x), scaler.transform(prepare(apply))


def fit(x, k, seed, initializations=20):
    return KMeans(n_clusters=k, n_init=initializations, random_state=seed,
                  algorithm='lloyd').fit(x)


def select_clusters(history: pd.DataFrame):
    """No target columns enter model selection, naming, or list construction."""
    data = history[FEATURES].to_numpy(dtype=float)
    x, _ = fit_transform(data, data)
    alternate, _ = fit_transform(data, data, shrink=False)
    rng = np.random.default_rng(SEED)
    pairs = []
    for _ in range(REPEATS):
        indices = rng.permutation(len(x))
        assess, pool = np.split(indices, [len(indices) // 5])
        # Same assessment households, excluded from both training resamples.
        pairs.append([fit_transform(data[rng.choice(pool, int(.8 * len(pool)), replace=False)],
                                    data[assess]) for _ in range(2)])
    candidates, labels = [], {}
    for k in range(2, 7):
        lab = labels[k] = fit(x, k, SEED + k).labels_
        agreements = []
        for j, pair in enumerate(pairs):
            y = [fit(a, k, SEED + 100 * k + 2 * j + i, 6).predict(b)
                 for i, (a, b) in enumerate(pair)]
            agreements.append(adjusted_rand_score(*y))
        p10, median, p90 = np.quantile(agreements, [.1, .5, .9])
        smallest = np.bincount(lab).min() / len(x)
        candidates.append(dict(
            k=k, silhouette=silhouette_score(x, lab), min_share=smallest,
            ari_p10=p10, ari_median=median, ari_p90=p90,
            ari_unsmoothed=adjusted_rand_score(lab, fit(alternate, k, SEED + k).labels_),
            eligible=int(smallest >= .05 and median >= .75),
        ))
    scores = pd.DataFrame(candidates)
    admissible = scores[scores.eligible.eq(1)]
    if admissible.empty:
        # Diagnostic fallback only. Do not label this choice stable.
        best = int(scores.sort_values(['ari_median', 'silhouette'], ascending=False).iloc[0].k)
    else:
        # Prefer parsimony if silhouette differs by at most one hundredth.
        best = int(admissible.loc[admissible.silhouette >= admissible.silhouette.max() - .01,
                                  'k'].min())
    scores['selected'] = scores.k.eq(best).astype(int)
    means = history.monetary.groupby(labels[best]).mean().sort_values(ascending=False)
    names = {i: f'S{j}' for j, i in enumerate(means.index, 1)}
    return pd.Series(labels[best], index=history.index).map(names), scores


def profiles(data, label):
    d = data.assign(segment=label, returns=data.future_orders.gt(0))
    g = d.groupby('segment')
    result = g[FEATURES + TARGETS].mean()
    result.insert(0, 'households', g.size())
    result.insert(1, 'household_share', result.households / len(data))
    result['return_rate'] = g.returns.mean()
    result['future_revenue_share'] = g.future_sales.sum() / d.future_sales.sum()
    result['future_revenue'] = g.future_sales.sum()
    result['future_sales_median'] = g.future_sales.median()
    result['history_sales_median'] = g.monetary.median()
    result['history_revenue_share'] = g.monetary.sum() / d.monetary.sum()
    # Percentile intervals conditional on fixed clusters. No individual output.
    rng = np.random.default_rng(SEED)
    for name, rows in g:
        v = rows.future_sales.to_numpy()
        sample = v[rng.integers(0, len(v), size=(DRAWS, len(v)))].mean(axis=1)
        result.loc[name, ['future_mean_lo', 'future_mean_hi']] = np.quantile(sample, [.025, .975])
    return result.reset_index()


def make_scores(history, label):
    return {
        'history_sales': history.monetary,
        'rfm': (history.recency.rank(pct=True, ascending=False)
                + history.frequency.rank(pct=True) + history.monetary.rank(pct=True)) / 3,
        'cluster': history.monetary.groupby(label).transform('mean'),
    }


def preference_cells(history, label, targets):
    """Describe potential tests within S1. Never use Q4 to set thresholds."""
    h = history.loc[label.eq('S1') & history.frequency.ge(10)].copy()
    cut = h[['deal_share', 'private_share']].quantile(.75)
    h['high_deal'] = h.deal_share.ge(cut.deal_share).astype(int)
    h['high_private'] = h.private_share.ge(cut.private_share).astype(int)
    h = h.join(targets)
    g = h.groupby(['high_deal', 'high_private'])
    result = g[['frequency', 'monetary', 'deal_share', 'private_share', 'future_sales']].mean()
    result['households'] = g.size()
    result['share_of_eligible'] = g.size() / len(h)
    result['deal_cut'] = cut.deal_share
    result['private_cut'] = cut.private_share
    result['eligible_households'] = len(h)
    return result.loc[result.households.ge(20)].reset_index()


def audit_lists(scores, targets):
    """Expected results of uniform tie-breaking. Recompute quotas on paired draws."""
    sales = targets.future_sales.to_numpy()
    returns = targets.future_orders.gt(0).to_numpy(dtype=float)
    n = len(sales)
    quotas = np.floor(CAPS * n)
    groups = [np.unique(-np.asarray(s), return_inverse=True)[1].reshape(-1)
              for s in scores.values()]

    def evaluate(count):
        values = []
        total = sales @ count
        for ids in groups:
            sizes = np.bincount(ids, weights=count)
            before = sizes.cumsum() - sizes
            fraction = np.clip((quotas[:, None] - before) / np.maximum(1, sizes), 0, 1)
            weights = fraction[:, ids] * count
            coverage = weights @ sales / total
            return_rate = weights @ returns / quotas
            values.append(np.column_stack([coverage, return_rate]))
        return np.asarray(values)

    rng = np.random.default_rng(SEED + 1)
    point = evaluate(np.ones(n))
    paired = np.stack([evaluate(np.bincount(rng.integers(0, n, n), minlength=n))
                       for _ in range(DRAWS)])
    base = list(scores).index('history_sales')
    out = []
    for i, name in enumerate(scores):
        for j, q in enumerate(quotas):
            coverage, rate = point[i, j]
            delta = paired[:, i, j, 0] - paired[:, base, j, 0]
            lo, hi = np.quantile(delta, [.025, .975])
            out.append(dict(method=name, capacity=CAPS[j], households=int(q),
                            future_sales_share=coverage, random_baseline=q/n,
                            coverage_multiple=coverage/(q/n), return_rate=rate,
                            delta_vs_history=coverage-point[base, j, 0],
                            delta_lo=lo, delta_hi=hi))
    return pd.DataFrame(out)


def run(panel):
    history = panel[FEATURES].copy()
    with threadpool_limits(limits=1):
        label, candidates = select_clusters(history)
        frozen = make_scores(history, label)
        report = profiles(panel, label)
        preferences = preference_cells(history, label, panel[TARGETS])
        ranking = audit_lists(frozen, panel[TARGETS])
    for metric in ['household_share', 'history_revenue_share', 'future_revenue_share']:
        assert np.isclose(report[metric].sum(), 1)
    assert report.households.sum() == len(panel) and candidates.selected.sum() == 1
    assert np.isclose(report.future_revenue.sum(), panel.future_sales.sum())
    assert ranking.future_sales_share.between(0, 1 + 1e-10).all()
    assert ranking.groupby('method')['future_sales_share'].apply(lambda s: s.is_monotonic_increasing).all()
    return {'segments': report, 'segment_candidates': candidates,
            'segment_lists': ranking, 'segment_preferences': preferences}


if __name__ == '__main__':
    tables = run(read_panel(INPUT))
    OUT.mkdir(exist_ok=True)
    for name, frame in tables.items():
        frame.to_csv(OUT / (name + '.csv'), index=False, float_format='%.8f')
        print(name, frame.round(4).to_string(index=False), sep='\n')
