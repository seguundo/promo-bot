"""Busca nas ofertas recentes a partir de uma pergunta em português (grátis, sem IA)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from parsing import AlertSpec, normalize, parse_alert_command, same_product, term_matches

# Palavras de conversa que não são o produto
_STOP = set("""
a as num numa nuns numas tem ha algum alguma alguns algumas bom boa bons boas barato barata baratos baratas baratinho
quero queria procuro procurando preciso precisando me acha ache achar encontra encontre encontrar
mostra mostre ve ver veja vendo um uma uns umas o os de do da dos das para pra com por que qual quais
quanto quanta quantos ta esta estao promo promocao promocoes oferta ofertas preco precos menor melhor
melhores ai voce vc viu algo coisa coisas hoje agora essa esse esses essas isso semana mes no na nos nas
em e ou mais muito legal show valendo vale pena reais real conto contos pila ola oi bot custando custa
sai saindo onde comprar compra gostaria poderia pode consegue favor obrigado obrigada valeu tipo
la lá aqui algum? qualquer ultimos ultimas dias recente recentes apareceu aparecer passou passando
""".split())
_STOP.discard("pro")  # "iphone 15 pro"

_MONEY_WORDS = re.compile(r"(\d[\d.,]*)\s*(?:reais|real|conto|contos|pila|r\$)\b")


def parse_question(question: str) -> AlertSpec | None:
    """'tem fone bluetooth bom até 200?' -> termos ['fone', 'bluetooth'], até R$ 200."""
    q = re.sub(r"[?!]", " ", question)
    q = normalize(q)
    # "200 reais" sem "até" também é teto de preço
    if not re.search(r"\b(ate|entre|acima|abaixo|menos|mais|min|max)\b", q):
        q = _MONEY_WORDS.sub(r"ate \1", q)
    q = re.sub(r"\bpor menos de\b|\bno maximo\b", "ate", q)
    spec = parse_alert_command(q)
    if not spec:
        return None
    spec.terms = [t for t in spec.terms if "|" in t or normalize(t) not in _STOP]
    spec.excludes = [t for t in spec.excludes if normalize(t) not in _STOP]
    return spec if spec.terms else None


@dataclass
class Result:
    title: str
    price: float          # menor preço visto
    last_price: float     # preço mais recente
    seen: int             # quantas vezes apareceu
    last_ts: float
    best_ts: float
    url: str | None
    chat: str
    chat_id: int | None
    msg_id: int | None
    discount: float | None


def search(spec: AlertSpec, rows: list, limit: int = 8) -> tuple[list[Result], bool]:
    """Procura nas ofertas. Devolve (resultados, exato). Se nada bater com todas as
    palavras, aceita os que batem com todas menos uma (exato=False)."""
    n = len(spec.terms)
    scored = []
    for r in rows:
        norm = normalize(r["title"])
        if spec.excludes and any(term_matches(norm, e) for e in spec.excludes):
            continue
        p = r["price"]
        if spec.max_price is not None and p > spec.max_price:
            continue
        if spec.min_price is not None and p < spec.min_price:
            continue
        hits = sum(term_matches(norm, t) for t in spec.terms)
        if hits:
            scored.append((hits, r))
    exact = [r for h, r in scored if h == n]
    chosen, is_exact = exact, True
    if not exact and n >= 3:
        chosen, is_exact = [r for h, r in scored if h == n - 1], False

    # junta o mesmo produto visto várias vezes (mesmo título ou mesmo código de modelo, ex.: h630bt)
    groups: list[tuple[list[str], list]] = []
    for r in chosen:  # mais recentes primeiro
        toks = r["tokens"].split()
        models = _model_codes(toks)
        for g_toks, g_rows in groups:
            if same_product(toks, g_toks) or (models and models & _model_codes(g_toks)):
                g_rows.append(r)
                break
        else:
            groups.append((toks, [r]))

    results = []
    for _, g_rows in groups:
        best = min(g_rows, key=lambda x: x["price"])
        last = max(g_rows, key=lambda x: x["ts"])
        url = best["url"] or last["url"]
        results.append(Result(
            title=last["title"], price=best["price"], last_price=last["price"], seen=len(g_rows),
            last_ts=last["ts"], best_ts=best["ts"], url=url, chat=best["chat"] or "?",
            chat_id=best["chat_id"], msg_id=best["msg_id"], discount=best["discount"],
        ))
    # preço muito abaixo dos outros costuma ser acessório, peça ou erro: vai para o fim
    prices = sorted(x.price for x in results)
    median = prices[len(prices) // 2] if prices else 0
    many = len(results) >= 4  # (dentro do sort a lista fica vazia, então mede antes)
    results.sort(key=lambda x: (many and x.price < median * 0.3, x.price))
    return results[:limit], is_exact


def _model_codes(tokens: list[str]) -> set[str]:
    """Códigos de modelo: misturam letras e números e têm 4+ caracteres (h630bt, 32s5k, rx9070)."""
    return {t for t in tokens if len(t) >= 4 and any(c.isdigit() for c in t) and any(c.isalpha() for c in t)
            and not t.endswith(("gb", "tb", "mah", "ml", "pol", "hz", "mm", "kg"))}


def spec_to_command(spec: AlertSpec) -> str:
    """Transforma a busca no texto de um /alerta."""
    parts = [f'"{t}"' if " " in t and "|" not in t else t for t in spec.terms]
    if spec.min_price is not None and spec.max_price is not None:
        parts.append(f"entre {spec.min_price:.0f} e {spec.max_price:.0f}")
    elif spec.max_price is not None:
        parts.append(f"até {spec.max_price:.0f}")
    elif spec.min_price is not None:
        parts.append(f"acima de {spec.min_price:.0f}")
    parts += [f"-{e}" for e in spec.excludes]
    return " ".join(parts)
