"""Código do produto a partir do link da oferta (Amazon, Shopee, KaBuM, Terabyte, Pichau, Magalu, ML...).

Com o código, o mesmo produto é reconhecido com certeza, mesmo com títulos diferentes em cada grupo.
- Muitos links já trazem o código (amazon.com.br/dp/..., kabum.com.br/produto/...): lido sem internet.
- Links curtos (link.amazon, amzn.to, s.shopee.com.br, tidd.ly...) são abertos uma vez e guardados.
- meli.la (Mercado Livre) cai numa vitrine do afiliado, sem o código confiável: fica sem código.
"""
from __future__ import annotations

import re
import urllib.parse
import urllib.request

_PATTERNS = [
    (re.compile(r"amazon\.com\.br/(?:[^/]+/)?(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})", re.I), "amz"),
    (re.compile(r"kabum\.com\.br/produto/(\d+)", re.I), "kabum"),
    (re.compile(r"terabyteshop\.com\.br/produto/(\d+)", re.I), "terabyte"),
    (re.compile(r"pichau\.com\.br/([a-z0-9-]{12,})", re.I), "pichau"),
    (re.compile(r"shopee\.com\.br/.*?-i\.(\d+\.\d+)", re.I), "shopee"),
    (re.compile(r"shopee\.com\.br/product/(\d+)/(\d+)", re.I), "shopee"),
    (re.compile(r"magazineluiza\.com\.br/.*?/p/([a-z0-9]{6,})/", re.I), "magalu"),
    (re.compile(r"mercadoli[bv]re\.com(?:\.br)?/.*?(MLB-?\d{6,})", re.I), "ml"),
    (re.compile(r"aliexpress\.com/item/(\d+)", re.I), "ali"),
]
# links curtos que vale a pena abrir para descobrir o produto
_SHORTENERS = ("link.amazon", "amzn.to", "amzn.divulgador", "s.shopee.com.br", "shope.ee", "tidd.ly",
               "a.aliexpress.com", "s.click.aliexpress.com", "bit.ly", "pruuu.me", "aoferta.net")
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/130.0 Safari/537.36")


def pid_from_url(url: str | None) -> str | None:
    """Código do produto lendo só o link (sem internet)."""
    if not url:
        return None
    # links de afiliado que carregam o destino num parâmetro (awin: ued=...)
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    for key in ("ued", "url", "u", "dest", "destination"):
        if key in q and q[key][0].startswith("http"):
            inner = pid_from_url(q[key][0])
            if inner:
                return inner
    for pattern, prefix in _PATTERNS:
        if m := pattern.search(url):
            code = ".".join(g for g in m.groups() if g).replace("-", "").upper() if prefix != "pichau" \
                else m.group(1).lower()
            return f"{prefix}:{code}"
    return None


def needs_resolving(url: str | None) -> bool:
    if not url or pid_from_url(url):
        return False
    host = urllib.parse.urlparse(url).netloc.lower()
    return any(host == s or host.endswith("." + s) for s in _SHORTENERS)


def resolve_pid(url: str, timeout: float = 6) -> str | None:
    """Abre o link curto e lê o código no endereço final (rodar fora do laço principal)."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return pid_from_url(r.geturl())
    except Exception:  # noqa: BLE001
        return None
