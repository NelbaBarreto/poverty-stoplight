"""Estadística inferencial reportada en la tesis (solo lectura sobre db_rag).

Uso:  python scripts/estadistica_tesis.py .env [DB_HOST]

1. Acuerdo entre los evaluadores de la versión 4: alfa de Krippendorff (ordinal e intervalo),
   ICC(2,1) e ICC(2,k) sobre las respuestas con todas las valoraciones, y prueba de Friedman
   de severidad entre evaluadores.
2. IC 95 % bootstrap (remuestreo por respuesta, 10 000 réplicas) de la media humana de la v4.
   Las versiones 1 y 2 no se contrastan: fueron evaluadas por personas distintas y en menor número.
3. Matriz histórica, preguntas 1 a 30 (subconjunto de la Tabla de embeddings): Kruskal-Wallis por
   embedding y por chunk, épsilon², y Mann-Whitney por pares con corrección de Holm.
"""
import os, sys, itertools
from collections import defaultdict
import numpy as np, psycopg2
from scipy import stats

def env(path):
    d = {}
    for l in open(path):
        if '=' in l and not l.startswith('#'):
            k, v = l.strip().split('=', 1); d[k] = v
    return d

E = env(sys.argv[1])
if len(sys.argv) > 2: E['DB_HOST'] = sys.argv[2]
conn = psycopg2.connect(host=E['DB_HOST'], port=E['DB_PORT'], dbname=E['DB_NAME'],
                        user=E['DB_USER'], password=E['DB_PASSWORD'])
cur = conn.cursor()
q = lambda sql, *a: (cur.execute(sql, a), cur.fetchall())[1]
rng = np.random.default_rng(20261126)

# ---------------------------------------------------------------- helpers
def kripp_alpha(units, metric):
    """units: list of lists of values (one list per unit). metric in {'interval','ordinal'}."""
    units = [u for u in units if len(u) >= 2]
    vals = sorted({v for u in units for v in u}); idx = {v: i for i, v in enumerate(vals)}
    V = len(vals); o = np.zeros((V, V))
    for u in units:
        m = len(u)
        for i, j in itertools.permutations(range(m), 2):
            o[idx[u[i]], idx[u[j]]] += 1 / (m - 1)
    nc = o.sum(1); n = nc.sum()
    d = np.zeros((V, V))
    for a in range(V):
        for b in range(V):
            if metric == 'interval':
                d[a, b] = (vals[a] - vals[b]) ** 2
            else:
                lo, hi = min(a, b), max(a, b)
                d[a, b] = (nc[lo:hi + 1].sum() - (nc[a] + nc[b]) / 2) ** 2
    Do = (o * d).sum() / n
    De = (np.outer(nc, nc) * d).sum() / (n * (n - 1))
    return 1 - Do / De

def icc2(M):
    n, k = M.shape; gm = M.mean()
    msr = k * ((M.mean(1) - gm) ** 2).sum() / (n - 1)
    msc = n * ((M.mean(0) - gm) ** 2).sum() / (k - 1)
    sse = ((M - M.mean(1, keepdims=True) - M.mean(0, keepdims=True) + gm) ** 2).sum()
    mse = sse / ((n - 1) * (k - 1))
    i21 = (msr - mse) / (msr + (k - 1) * mse + k * (msc - mse) / n)
    i2k = (msr - mse) / (msr + (msc - mse) / n)
    return i21, i2k

def holm(ps):
    order = np.argsort(ps); m = len(ps); adj = [0] * m; run = 0
    for r, i in enumerate(order):
        run = max(run, (m - r) * ps[i]); adj[i] = min(1, run)
    return adj

# ---------------------------------------------------------------- 1-3 humano
H = q("""SELECT va.numero, er.knowledge_base_id, v.eval_run_id, v.user_id, v.calificacion
         FROM validaciones v JOIN version_agente va ON va.id = v.version_agente_id
         JOIN eval_runs er ON er.id = v.eval_run_id""")
print("Valoraciones por versión:", {k: sum(1 for h in H if h[0] == k) for k in sorted({h[0] for h in H})})
v4 = [h for h in H if h[0] == 4]
by_resp = defaultdict(dict)
for _, kb, run, user, c in v4: by_resp[run][user] = c
users = sorted({h[3] for h in v4})
print(f"\n== v4: {len(v4)} valoraciones, {len(by_resp)} respuestas, {len(users)} evaluadores")
units = [list(d.values()) for d in by_resp.values()]
print(f"Krippendorff alfa ordinal  = {kripp_alpha(units, 'ordinal'):.3f}")
print(f"Krippendorff alfa intervalo = {kripp_alpha(units, 'interval'):.3f}")
complete = [r for r, d in by_resp.items() if len(d) == len(users)]
M = np.array([[by_resp[r][u] for u in users] for r in complete], float)
i21, i2k = icc2(M)
print(f"ICC(2,1) = {i21:.3f}   ICC(2,k={len(users)}) = {i2k:.3f}   (n = {len(complete)} respuestas completas)")
# bootstrap por respuesta
resp = list(by_resp.values())
boots = []
for _ in range(10000):
    s = rng.integers(0, len(resp), len(resp))
    allv = [c for i in s for c in resp[i].values()]
    boots.append(np.mean(allv))
allv = [c for d in resp for c in d.values()]
print(f"Media v4 = {np.mean(allv):.2f}  IC95% bootstrap por respuesta = [{np.percentile(boots,2.5):.2f}, {np.percentile(boots,97.5):.2f}]")
for u in users:
    xs = [d[u] for d in by_resp.values() if u in d]
    print(f"  evaluador {u}: n={len(xs)} media={np.mean(xs):.2f}")

fr = stats.friedmanchisquare(*M.T)
print(f"Friedman (n={M.shape[0]}, k={M.shape[1]}): chi2={fr.statistic:.2f}, p={fr.pvalue:.3g}")
print("Medias por evaluador en respuestas completas:", dict(zip(users, M.mean(0).round(2))))
rngs = [max(d.values()) - min(d.values()) for d in by_resp.values()]
print(f"Rango intra-respuesta: mediana={np.median(rngs)}; respuestas con todas >= 8: "
      f"{sum(all(v >= 8 for v in d.values()) for d in by_resp.values())} de {len(by_resp)}")

# ---------------------------------------------------------------- 4 matriz histórica
S = q("""SELECT em.model_name, cc.name, er.id,
                AVG(es.faithfulness), AVG(es.answer_relevancy), AVG(es.context_precision), AVG(es.context_recall)
         FROM eval_runs er
         JOIN eval_scores es ON es.eval_run_id = er.id
         JOIN embedding_models em ON em.id = er.embedding_model_id
         JOIN chunk_configs cc ON cc.id = er.chunk_config_id
         JOIN llm_models lm ON lm.id = er.llm_model_id
         WHERE lm.model_name <> 'Qwen/Qwen3.5-27B-FP8' AND er.knowledge_base_id <= 30
         GROUP BY em.model_name, cc.name, er.id""")
mets = ['Faithfulness', 'Answer Relevancy', 'Context Precision', 'Context Recall']
for gi, gname in [(0, 'embedding'), (1, 'chunk')]:
    print(f"\n== Kruskal-Wallis por {gname} (matriz histórica, preguntas 1 a 30)")
    for mi, mname in enumerate(mets):
        g = defaultdict(list)
        for row in S:
            if row[3 + mi] is not None: g[row[gi]].append(row[3 + mi])
        groups = {k: v for k, v in g.items() if len(v) >= 5}
        H_, p = stats.kruskal(*groups.values()); N = sum(map(len, groups.values()))
        eps2 = H_ * (N + 1) / (N ** 2 - 1)
        print(f"  {mname:18s} H={H_:8.2f} p={p:.2e} eps2={eps2:.3f} N={N}  " +
              "  ".join(f"{k}:{np.median(v):.3f}(n={len(v)})" for k, v in sorted(groups.items())))
        if gname == 'chunk':
            ps = [stats.mannwhitneyu(groups['medium'], groups[o], alternative='two-sided').pvalue for o in ('large', 'small')]
            print("     medium vs: " + ", ".join(f"{o} p_holm={pa:.2e}" for o, pa in zip(('large', 'small'), holm(ps))))
        if gname == 'embedding' and 'bge-m3' in groups:
            others = [k for k in sorted(groups) if k != 'bge-m3']
            ps = [stats.mannwhitneyu(groups['bge-m3'], groups[o], alternative='two-sided').pvalue for o in others]
            print("     bge-m3 vs: " + ", ".join(f"{o} p_holm={pa:.2e}" for o, pa in zip(others, holm(ps))))
