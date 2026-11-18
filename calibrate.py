"""Calibra os níveis de exigência para darem ~7, ~15 e ~30 avisos de "vale a pena" por dia
e ~2, ~5 e ~10 cupons por dia.

Usa os últimos 7 dias do histórico: para cada combinação de regras, conta quantos avisos teriam
saído e escolhe a mais perto da meta. Roda numa thread separada (conexão própria, só leitura).
"""
from __future__ import annotations

import collections
import itertools
import math
import sqlite3
import statistics

from parsing import same_product

TARGETS = {"exigente": 7, "equilibrado": 15, "generoso": 30}
COUPON_TARGETS = {"exigente": 2, "equilibrado": 5, "generoso": 10}
REPOST_OPTIONS = (3, 4, 5, 6, 8, 10)          # em quantos grupos a oferta precisa aparecer
EVAL_DAYS = 7
GRID = list(itertools.product(
    (2, 3, 4, 5, 6, 8),                          # vezes que o produto apareceu antes
    (0.20, 0.25, 0.30, 0.35, 0.40, 0.50, 0.60),  # quanto abaixo do preço típico (mediana)
    (0.90, 0.95, 0.98, 0.99),                    # produto novo: desconto entre os maiores do grupo
    (0.60, 0.70, 0.80, 0.90),                    # desconto mínimo de produto novo
))


def _same(a, b) -> bool:
    """Mesmo produto: mesmo código do link, ou nome parecido sem códigos conflitantes."""
    if a["pid"] and b["pid"]:
        return a["pid"] == b["pid"]
    return bool(a["toks"]) and bool(b["toks"]) and same_product(a["toks"], b["toks"])


def compute(db_path: str) -> dict:
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    rows = [dict(r) for r in db.execute(
        "SELECT o.ts, o.head, o.tokens, o.price, o.discount, o.chat_id, o.pid, c.total, c.priced "
        "FROM offers o LEFT JOIN chats c ON c.chat_id = o.chat_id ORDER BY o.ts")]
    coupons = db.execute("SELECT ts, signature, codes, score FROM coupons ORDER BY ts").fetchall()
    db.close()
    out: dict = {}
    if len(rows) >= 200:
        out.update(_calibrate_deals(rows))
    cup = _calibrate_coupons(coupons)
    if cup:
        out["cupons"] = cup
    return out


def _calibrate_deals(rows: list[dict]) -> dict:
    end = rows[-1]["ts"]
    recent_from = end - EVAL_DAYS * 86400
    by_chat = collections.defaultdict(list)
    for r in rows:
        r["toks"] = r["tokens"].split()
        if r["discount"] is not None:
            by_chat[r["chat_id"]].append(r["discount"])
    for v in by_chat.values():
        v.sort()
    conversa = {r["chat_id"] for r in rows
                if r["total"] and r["total"] >= 30 and (r["priced"] or 0) / r["total"] < 0.25}

    feats = []                       # (n_older, preço/mediana, desconto, grupo)
    reposts = {k: set() for k in REPOST_OPTIONS}   # produtos que chegaram a k grupos
    by_head = collections.defaultdict(list)
    by_pid = collections.defaultdict(list)
    for r in rows:
        cand = by_pid[r["pid"]] if r["pid"] else []
        cand = cand + [p for p in by_head[r["head"]] if p not in cand]
        prev = [p for p in cand if r["ts"] - p["ts"] < 30 * 86400 and _same(r, p)]
        price = r["price"]
        repeat = any(r["ts"] - p["ts"] < 12 * 3600 and abs(p["price"] - price) <= 0.03 * price for p in prev)
        if r["ts"] >= recent_from and r["chat_id"] not in conversa:
            if repeat:
                chats = {p["chat_id"] for p in prev
                         if r["ts"] - p["ts"] < 86400 and abs(p["price"] - price) <= 0.05 * price} | {r["chat_id"]}
                band = round(math.log(max(price, 1)) / math.log(1.05))
                key = (r["pid"] or " ".join(r["toks"][:6]), band, int(r["ts"] // 86400))
                for need in REPOST_OPTIONS:
                    if len(chats) >= need:
                        reposts[need].add(key)
            else:
                older = [p["price"] for p in prev if r["ts"] - p["ts"] >= 12 * 3600]
                feats.append((len(older), price / statistics.median(older) if older else None,
                              r["discount"] or 0, r["chat_id"]))
        by_head[r["head"]].append(r)
        if r["pid"]:
            by_pid[r["pid"]].append(r)

    def thr(chat, perc, base):
        ds = by_chat[chat]
        return max(base, ds[min(int(len(ds) * perc), len(ds) - 1)]) if len(ds) >= 10 else base

    scored = []
    for n, drop, perc, base in GRID:
        c = 0
        for n_older, ratio, disc, chat in feats:
            if n_older:
                c += n_older >= n and ratio <= 1 - drop
            else:
                c += disc >= thr(chat, perc, base)
        scored.append((c / EVAL_DAYS, n, drop, perc, base))

    out = {}
    for level, target in TARGETS.items():
        # combina regra de preço + repostagem; a repostagem fica com no máximo ~40% dos avisos
        best = None
        for rmin in REPOST_OPTIONS:
            rep = len(reposts[rmin]) / EVAL_DAYS
            if rep > target * 0.4:
                continue
            for per_day, n, drop, perc, base in scored:
                total = per_day + rep
                key = (abs(total - target), -rmin, -n, -drop, -base)
                if best is None or key < best[0]:
                    best = (key, rmin, rep, per_day, n, drop, perc, base)
        if best is None:  # repostagem demais até no máximo: usa o máximo e só a regra de preço
            rmin = REPOST_OPTIONS[-1]
            rep = len(reposts[rmin]) / EVAL_DAYS
            per_day, n, drop, perc, base = min(scored, key=lambda s: (s[0], -s[1]))
            best = (None, rmin, rep, per_day, n, drop, perc, base)
        _, rmin, rep, per_day, n, drop, perc, base = best
        out[level] = {"min_seen": n, "drop": drop, "percentile": perc, "base": base, "repost_min": rmin,
                      "per_day": round(per_day + rep, 1), "repost_per_day": round(rep, 1)}
    return out


def _calibrate_coupons(coupons) -> dict:
    if not coupons:
        return {}
    end = coupons[-1]["ts"]
    start = max(end - EVAL_DAYS * 86400, coupons[0]["ts"])
    days = max((end - start) / 86400, 1)
    # cupons únicos (mesmo código ou assinatura em 48h = o mesmo cupom)
    last_seen: dict[str, float] = {}
    unique_scores = []
    for c in coupons:
        keys = ["s:" + c["signature"]] + ["c:" + x for x in (c["codes"] or "").split()]
        repeated = any(c["ts"] - last_seen.get(k, -1e18) < 48 * 3600 for k in keys)
        for k in keys:
            last_seen[k] = c["ts"]
        if not repeated and c["ts"] >= start:
            unique_scores.append(c["score"])
    if len(unique_scores) < 10:
        return {}
    scores = sorted(unique_scores, reverse=True)
    out = {}
    for level, target in COUPON_TARGETS.items():
        k = int(round(target * days))
        thr = scores[min(max(k - 1, 0), len(scores) - 1)]
        out[level] = round(max(thr, 0.05), 3)
    return out
