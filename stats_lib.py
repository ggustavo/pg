"""Contas estatísticas do projeto (ORG-02 O1). Só a biblioteca padrão, sem scipy.

Uma conta só: summarize.py (resumos e análise), battery_meta.py e o painel (visualization/server.py)
importam daqui. Nada de estatística reimplementada em outro lugar.

- t_quantile(p, gl): quantil da t de Student (função beta incompleta regularizada + bisseção).
- mean_ci(xs): média, desvio-padrão amostral, CV e IC95 % com t(0,975; n−1)·s/√n.
- pair_summary(ds): diferenças de pares: D, s_d e IC = D ± fator·s_d.
    O fator é t(0,975; n−1)/√n arredondado a 2 casas (3 pares → 2,48), como nos summary.md do REVIEW-5.
- welch(a, b): diferença de médias de grupos não pareados, IC95 % de Welch (gl de Welch–Satterthwaite).
- detectable(D, meia_largura, piso): "sim" se o IC não contém 0 e |D| passa do piso.
- make_pairs(braco_por_posicao, controle): blocos (1,2), (3,4), ... com um braço de cada.
- comparability(...): quais campos (commit, pacote, XML, CPUs, parâmetros) diferem entre rodadas.
"""
import math
import statistics

PAIR_FACTOR_DECIMALS = 2


# ----------------------------------------------------------------- t de Student

def _betacf(a, b, x):
    """Fração contínua da função beta incompleta (Numerical Recipes, método de Lentz)."""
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
    """Função beta incompleta regularizada I_x(a, b)."""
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
    """P(T ≤ t) para a t de Student com df graus de liberdade (df pode ser real, como em Welch)."""
    if df <= 0:
        raise ValueError("df deve ser positivo")
    x = df / (df + t * t)
    tail = 0.5 * _betai(df / 2.0, 0.5, x)
    return 1.0 - tail if t > 0 else tail


def t_quantile(p, df):
    """Quantil de ordem p da t de Student com df graus de liberdade (bisseção sobre t_cdf)."""
    if not 0.0 < p < 1.0:
        raise ValueError("p deve estar entre 0 e 1")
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
    """t(0,975; df): meia-largura do IC95 % em unidades de erro padrão."""
    return t_quantile(0.975, df)


# ----------------------------------------------------------------- descritivas e IC

def mean(xs):
    return statistics.fmean(xs)


def sd(xs):
    """Desvio-padrão amostral (n−1); 0 quando há uma só observação."""
    return statistics.stdev(xs) if len(xs) > 1 else 0.0


def cv_pct(xs):
    """Coeficiente de variação em %: 100·s/média."""
    return 100.0 * sd(xs) / mean(xs)


def mean_ci(xs, conf=0.95):
    """Média, desvio, CV e IC da média: média ± t(0,975; n−1)·s/√n. Com n < 2 o IC não existe."""
    if conf != 0.95:
        raise ValueError("só o IC de 95 % é usado no projeto")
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


# ----------------------------------------------------------------- pares

def pair_factor(n):
    """Fator do IC de D (n pares): t(0,975; n−1)/√n, arredondado a 2 casas (n = 3 → 2,48)."""
    return round(t975(n - 1) / math.sqrt(n), PAIR_FACTOR_DECIMALS)


def pair_summary(ds):
    """D = média das diferenças de pares, s_d = desvio-padrão, IC = D ± fator·s_d (§M.3 do REVIEW-2)."""
    n = len(ds)
    if n < 2:
        raise ValueError("análise pareada precisa de 2 pares ou mais")
    d_mean = mean(ds)
    s_d = sd(ds)
    half = pair_factor(n) * s_d
    return {"n": n, "D": d_mean, "sd": s_d, "half": half, "lo": d_mean - half, "hi": d_mean + half}


def detectable(d_mean, half, floor):
    """Detectável: o IC não contém 0 e |D| passa do piso da métrica."""
    return ((d_mean - half > 0) or (d_mean + half < 0)) and abs(d_mean) > floor


def make_pairs(arm_by_pos, control):
    """Blocos (1,2), (3,4), ... Devolve ([(pos_controle, pos_tratamento)], [blocos incompletos]).

    arm_by_pos: dict posição → braço. Cada bloco completo tem de ter um braço de cada.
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
            raise ValueError(f"bloco ({a},{b}) tem o mesmo braço nas duas posições ({arm_by_pos[a]})")
        ctrl, treat = (a, b) if arm_by_pos[a] == control else (b, a)
        pairs.append((ctrl, treat))
    return pairs, incomplete


# ----------------------------------------------------------------- não pareado (Welch)

def welch(a, b):
    """Diferença de médias B − A com IC95 % de Welch (gl de Welch–Satterthwaite)."""
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        raise ValueError("Welch precisa de 2 observações em cada grupo")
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


# ----------------------------------------------------------------- comparabilidade

PAIRED_SHARED_EXCEPT = ("commit", "parâmetros")


def differing_keys(arms_ids, paired):
    """Campos que mudam entre rodadas.

    arms_ids: lista de (braço, identidade) por rodada. Na análise pareada, commit e parâmetros só
    precisam ser iguais dentro de cada braço; os demais campos, iguais em todas as rodadas.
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
    """Resultado completo: campos que diferem, campos comuns, commit por braço (quando pareado)."""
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
