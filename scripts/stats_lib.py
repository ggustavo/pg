"""The project's statistics. Standard library only, no scipy.

One implementation: benchlab (benchlab/compare.py) imports from here, as did the legacy scripts.
No statistics are reimplemented anywhere else.

- t_quantile(p, df): Student's t quantile (regularized incomplete beta function + bisection).
- mean_ci(xs): mean, sample standard deviation, CV and 95% CI with t(0.975; n-1)·s/√n.
- pair_summary(ds): paired differences: D, s_d and CI = D ± factor·s_d.
    The factor is t(0.975; n-1)/√n rounded to 2 decimals (3 pairs -> 2.48).
- welch(a, b): difference of means of unpaired groups, Welch 95% CI (Welch-Satterthwaite df).
- detectable(D, half_width, floor): true if the CI excludes 0 and |D| exceeds the floor.
- make_pairs(arm_by_pos, control): blocks (1,2), (3,4), ... with one arm each.
- comparability(...): which fields (commit, package, XML, CPUs, params) differ between rounds.
"""
import math
import statistics

PAIR_FACTOR_DECIMALS = 2


# ----------------------------------------------------------------- Student's t

def _betacf(a, b, x):
    """Continued fraction of the incomplete beta function (Numerical Recipes, Lentz's method)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, 301):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < 3e-16:
            break
    return h


def _betai(a, b, x):
    """Regularized incomplete beta function I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_bt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x)
    bt = math.exp(log_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def t_cdf(t, df):
    """P(T <= t) for Student's t with df degrees of freedom (df may be real, as in Welch)."""
    if df <= 0:
        raise ValueError("df must be positive")
    x = df / (df + t * t)
    tail = 0.5 * _betai(df / 2.0, 0.5, x)
    return 1.0 - tail if t > 0 else tail


def t_quantile(p, df):
    """Quantile p of Student's t with df degrees of freedom (bisection over t_cdf)."""
    if not 0.0 < p < 1.0:
        raise ValueError("p must be between 0 and 1")
    if p == 0.5:
        return 0.0
    if p < 0.5:
        return -t_quantile(1.0 - p, df)
    lo, hi = 0.0, 1.0
    while t_cdf(hi, df) < p:
        hi *= 2.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def t975(df):
    """t(0.975; df): half-width of the 95% CI in standard errors."""
    return t_quantile(0.975, df)


# ----------------------------------------------------------------- descriptive stats and CI

def mean(xs):
    return statistics.fmean(xs)


def sd(xs):
    """Sample standard deviation (n-1); 0 with a single observation."""
    return statistics.stdev(xs) if len(xs) > 1 else 0.0


def cv_pct(xs):
    """Coefficient of variation in %: 100·s/mean."""
    return 100.0 * sd(xs) / mean(xs)


def mean_ci(xs, conf=0.95):
    """Mean, sd, CV and CI of the mean: mean ± t(0.975; n-1)·s/√n. With n < 2 there is no CI."""
    if conf != 0.95:
        raise ValueError("the project only uses the 95% CI")
    n = len(xs)
    m = mean(xs)
    s = sd(xs)
    half = t975(n - 1) * s / math.sqrt(n) if n >= 2 else None
    return {
        "n": n,
        "mean": m,
        "sd": s,
        "cv": (100.0 * s / m) if m else None,
        "half": half,
        "lo": (m - half) if half is not None else None,
        "hi": (m + half) if half is not None else None,
    }


# ----------------------------------------------------------------- pairs

def pair_factor(n):
    """CI factor of D (n pairs): t(0.975; n-1)/√n, rounded to 2 decimals (n = 3 -> 2.48)."""
    return round(t975(n - 1) / math.sqrt(n), PAIR_FACTOR_DECIMALS)


def pair_summary(ds):
    """D = mean of the paired differences, s_d = standard deviation, CI = D ± factor·s_d."""
    n = len(ds)
    if n < 2:
        raise ValueError("paired analysis needs 2 pairs or more")
    d_mean = mean(ds)
    s_d = sd(ds)
    half = pair_factor(n) * s_d
    return {"n": n, "D": d_mean, "sd": s_d, "half": half, "lo": d_mean - half, "hi": d_mean + half}


def detectable(d_mean, half, floor):
    """Detectable: the CI excludes 0 and |D| exceeds the metric's floor."""
    return ((d_mean - half > 0) or (d_mean + half < 0)) and abs(d_mean) > floor


def make_pairs(arm_by_pos, control):
    """Blocks (1,2), (3,4), ... Returns ([(control_pos, treatment_pos)], [incomplete blocks]).

    arm_by_pos: dict position -> arm. Every complete block must have one of each arm.
    """
    if not arm_by_pos:
        return [], []
    pairs, incomplete = [], []
    for first in range(1, max(arm_by_pos) + 1, 2):
        a, b = first, first + 1
        if a not in arm_by_pos or b not in arm_by_pos:
            incomplete.append((a, b))
            continue
        if arm_by_pos[a] == arm_by_pos[b]:
            raise ValueError(f"block ({a},{b}) has the same arm in both positions ({arm_by_pos[a]})")
        ctrl, treat = (a, b) if arm_by_pos[a] == control else (b, a)
        pairs.append((ctrl, treat))
    return pairs, incomplete


# ----------------------------------------------------------------- unpaired (Welch)

def welch(a, b):
    """Difference of means B - A with Welch 95% CI (Welch-Satterthwaite df)."""
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        raise ValueError("Welch needs 2 observations in each group")
    ma, mb = mean(a), mean(b)
    va, vb = statistics.variance(a) / na, statistics.variance(b) / nb
    se = math.sqrt(va + vb)
    diff = mb - ma
    if se == 0.0:
        return {"na": na, "nb": nb, "mean_a": ma, "mean_b": mb, "diff": diff, "se": 0.0,
                "df": None, "half": 0.0, "lo": diff, "hi": diff}
    df = (va + vb) ** 2 / (va ** 2 / (na - 1) + vb ** 2 / (nb - 1))
    half = t975(df) * se
    return {"na": na, "nb": nb, "mean_a": ma, "mean_b": mb, "diff": diff, "se": se,
            "df": df, "half": half, "lo": diff - half, "hi": diff + half}


# ----------------------------------------------------------------- comparability

PAIRED_SHARED_EXCEPT = ("commit", "params")


def differing_keys(arms_ids, paired):
    """Fields that change between rounds.

    arms_ids: list of (arm, identity) per round. In a paired analysis, commit and params only have
    to match within each arm; every other field must match across all rounds.
    """
    if not arms_ids:
        return []
    diff = []
    for key in arms_ids[0][1]:
        if paired and key in PAIRED_SHARED_EXCEPT:
            by_arm = {}
            for arm, ident in arms_ids:
                by_arm.setdefault(arm, set()).add(ident[key])
            bad = any(len(v) > 1 for v in by_arm.values())
        else:
            bad = len({ident[key] for _arm, ident in arms_ids}) > 1
        if bad:
            diff.append(key)
    return diff


def comparability(arms_ids, paired):
    """Full result: differing fields, common fields, commit per arm (when paired)."""
    diff = differing_keys(arms_ids, paired)
    first = arms_ids[0][1] if arms_ids else {}
    commits = {}
    for arm, ident in arms_ids:
        commits.setdefault(arm, ident.get("commit"))
    return {
        "comparable": not diff,
        "diff": diff,
        "first": first,
        "commits": commits,
    }
