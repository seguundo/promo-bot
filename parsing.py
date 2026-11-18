"""Leitura de mensagens de promoção: normalização de texto, preços e alertas."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# ---------------------------------------------------------------- texto

_UNIT_JOIN = re.compile(
    r"(\d)\s+(tb|gb|mb|mah|w|hz|kg|g|ml|l|mp|v|btus?|litros)\b"
)
# 32" / 32'' / 32' / 32 pol / 32 polegadas / 32 in  ->  32pol
_INCHES = re.compile(
    r"(?<![\d.,])(\d{2,3}(?:[.,]\d)?)\s*(?:\"|''|'|”|″|′′|′|polegadas?\b|pol\b\.?|inch(?:es)?\b|in\b)"
)

# Palavras que significam a mesma coisa nos alertas
SYNONYMS = [
    ["air fryer", "airfryer", "fritadeira eletrica", "fritadeira sem oleo"],
    ["ps5", "playstation 5", "play 5", "play5"],
    ["ps4", "playstation 4", "play 4"],
    ["notebook", "laptop"],
    ["celular", "smartphone"],
    ["geladeira", "refrigerador"],
    ["tv", "televisao", "televisor", "smart tv", "smarttv"],
    ["fone", "headphone", "headset", "earbuds", "fones"],
    ["microondas", "micro-ondas", "micro ondas"],
    ["maquina de lavar", "lavadora", "lava e seca"],
    ["aspirador", "aspirador de po"],
    ["cadeira gamer", "cadeira gaming"],
    ["placa de video", "gpu", "placa video"],
]
_SYN_INDEX = {w: g for g in SYNONYMS for w in g}


def _basic(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def normalize(text: str) -> str:
    """Minúsculas, sem acentos e sem 'letras estilizadas' (𝗦𝗦𝗗 -> ssd)."""
    text = _basic(text)
    text = _INCHES.sub(r"\1pol", text)    # 32" -> 32pol
    text = _UNIT_JOIN.sub(r"\1\2", text)  # "1 tb" -> "1tb"
    return re.sub(r"\s+", " ", text).strip()


def contains_term(norm_text: str, term: str) -> bool:
    """Verifica se o termo aparece como palavra (não no meio de outra palavra).

    Um número sozinho ("32") também vale com unidade colada ("32pol", "32gb").
    """
    term = normalize(term)
    if not term:
        return False
    if term.isdigit():
        pattern = r"(?<![a-z0-9.,])(?<!r\$ )(?<!r\$)" + term + r"(?![0-9])"
    else:
        pattern = r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])"
    return re.search(pattern, norm_text) is not None


def term_matches(norm_text: str, term: str) -> bool:
    """Termo de alerta: aceita alternativas com | e sinônimos conhecidos."""
    for alt in term.split("|"):
        alt = normalize(alt.strip())
        if any(contains_term(norm_text, w) for w in _SYN_INDEX.get(alt, [alt])):
            return True
    return False


# ---------------------------------------------------------------- preços

_PRICE_RE = re.compile(
    r"r\$\s*(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+\.\d{2}(?!\d)|\d+(?:,\d{1,2})?)"
)

# Contextos em que o valor NÃO é o preço do produto
_IGNORE_BEFORE = re.compile(
    r"(\d+\s*x\s*(de\s*)?|acima\s+de\s*|a\s+partir\s+de\s*|minimo\s+(de\s*)?|"
    r"frete\s*(gratis)?\s*(acima\s+de\s*)?|cashback\s*(de\s*)?|economize\s*|"
    r"desconto\s+de\s*|cupom\s+de\s*|ganhe\s*|parcelas?\s+de\s*|compras\s+(acima\s+)?de\s*)$"
)
_IGNORE_AFTER = re.compile(
    r"^\s*(off|de\s+desconto|de\s+cashback|em\s+cashback|de\s+volta|sem\s+juros|/mes|por\s+mes|ao\s+mes)"
)
_OLD_BEFORE = re.compile(r"(\bde\s*|\bantes\s*:?\s*|\bera\s*|\bpreco\s+normal\s*:?\s*)$")
_NEW_BEFORE = re.compile(r"(\bpor\s*(apenas\s*|so\s*)?|\bagora\s*:?\s*|\bsai\s+(por\s*)?|\bpaga\s*)$")
_COUPON_LINE = re.compile(r"\b(cupo[mn]s?|resgate|resgatar|resgata|cashback|de volta|economize|no anuncio)\b")
_PRODUCT_LINE = re.compile(r"\b(por|pix|preco|sai|a vista|valor|apenas)\b")
_PCT_RE = re.compile(r"(\d{1,2})\s*%\s*(off|de\s+desconto|abaixo)")


def to_float(raw: str) -> float:
    raw = raw.strip()
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", raw):
        raw = raw.replace(".", "")
    return float(raw)


@dataclass
class PriceInfo:
    price: float | None = None       # preço atual (o que você paga)
    old_price: float | None = None   # preço "de"
    discount: float | None = None    # 0.0 a 1.0
    all_prices: list[float] = field(default_factory=list)


def extract_prices(text: str, strike_texts: list[str] | None = None) -> PriceInfo:
    """Descobre o preço atual e o antigo de uma mensagem de promoção.

    strike_texts: trechos com formatação ~~riscada~~ (normalmente o preço antigo).
    """
    norm = normalize(text)
    strike_vals = set()
    for s in strike_texts or []:
        for m in _PRICE_RE.finditer(normalize(s)):
            strike_vals.add(to_float(m.group(1)))
        # às vezes o riscado é só o número, sem "R$"
        n = normalize(s).strip()
        if re.fullmatch(r"\d[\d.,]*", n):
            try:
                strike_vals.add(to_float(n))
            except ValueError:
                pass

    candidates, olds, news = [], [], []
    for line in (text or "").splitlines() or [""]:
        ln = normalize(line)
        # linha de cupom ("Resgate R$50 aqui", "cupom R$ 90 OFF", "R$300 no anúncio"): o valor é do cupom,
        # não do produto — a não ser que a linha também diga "por"/"pix"/"preço"
        coupon_line = bool(_COUPON_LINE.search(ln)) and not _PRODUCT_LINE.search(ln)
        for m in _PRICE_RE.finditer(ln):
            try:
                value = to_float(m.group(1))
            except ValueError:
                continue
            if value <= 0 or coupon_line:
                continue
            before = ln[max(0, m.start() - 30):m.start()]
            after = ln[m.end():m.end() + 20]
            if _IGNORE_BEFORE.search(before) or _IGNORE_AFTER.search(after):
                continue
            if value in strike_vals or _OLD_BEFORE.search(before):
                olds.append(value)
                continue
            if _NEW_BEFORE.search(before):
                news.append(value)
            candidates.append(value)

    # "Preço de R$ 99" sozinho: o "de" não indica preço antigo
    if not candidates and olds and not strike_vals:
        candidates, olds = olds, []

    info = PriceInfo(all_prices=candidates + olds)
    if news:
        info.price = min(news)
    elif candidates:
        info.price = min(candidates)

    if olds:
        info.old_price = max(olds)
    elif info.price is not None and len(set(candidates)) >= 2 and re.search(r"\bde\b.*\bpor\b", norm):
        info.old_price = max(candidates)

    if info.price and info.old_price and info.old_price > info.price:
        info.discount = 1 - info.price / info.old_price
    else:
        info.old_price = None
        pct = _PCT_RE.search(norm)
        if pct:
            info.discount = int(pct.group(1)) / 100
    return info


# ---------------------------------------------------------------- alertas

@dataclass
class AlertSpec:
    terms: list[str]
    max_price: float | None = None
    excludes: list[str] = field(default_factory=list)
    min_price: float | None = None

    def describe(self) -> str:
        s = " ".join(f'"{t}"' if " " in t and "|" not in t else t for t in self.terms)
        if self.min_price is not None and self.max_price is not None:
            s += f" entre {fmt_brl(self.min_price)} e {fmt_brl(self.max_price)}"
        elif self.max_price is not None:
            s += f" até {fmt_brl(self.max_price)}"
        elif self.min_price is not None:
            s += f" acima de {fmt_brl(self.min_price)}"
        if self.excludes:
            s += " " + " ".join("-" + e for e in self.excludes)
        return s


_NUM = r"(?:r\$)?\s*(\d[\d.,]*)"
_RANGE_RE = re.compile(r"(?:\bentre\b|\bde\b)\s*" + _NUM + r"\s*(?:\be\b|\ba\b|\bate\b|-)\s*" + _NUM)
_MIN_RE = re.compile(r"(?:\bacima de\b|\ba partir de\b|\bmais de\b|\bmin(?:imo)?\b|>=?)\s*" + _NUM)
_MAX_RE = re.compile(r"(?:\bate\b|\bmax(?:imo)?\b|\bmenos de\b|\babaixo de\b|<=?)\s*" + _NUM)
_TOKEN_RE = re.compile(r'-?(?:"[^"]+"|[^\s"|]+)(?:\|(?:"[^"]+"|[^\s"|]+))*')


def _cut(text: str, m: re.Match) -> str:
    return (text[:m.start()] + " " + text[m.end():]).strip()


def _join_known_phrases(tokens: list[str]) -> list[str]:
    """['air', 'fryer', 'mondial'] -> ['air fryer', 'mondial'] (para os sinônimos valerem)."""
    out, i = [], 0
    while i < len(tokens):
        for size in (3, 2):
            chunk = tokens[i:i + size]
            if len(chunk) == size and all("|" not in t for t in chunk) and " ".join(chunk) in _SYN_INDEX:
                out.append(" ".join(chunk))
                i += size
                break
        else:
            out.append(tokens[i])
            i += 1
    return out


def parse_alert_command(arg: str) -> AlertSpec | None:
    """'tv 32 entre 600 e 800 -suporte'  ->  AlertSpec.

    Faixa: "até 300", "acima de 500", "entre 600 e 800".
    Frase exata entre aspas: '"rtx 4060"'.  Alternativas: 'ps5|"playstation 5"'.
    """
    text = _basic(arg)
    for ch in "“”«»„":
        text = text.replace(ch, '"')
    text = text.replace("—", "-").replace("–", "-")

    min_price = max_price = None
    try:
        if m := _RANGE_RE.search(text):
            min_price, max_price = sorted((to_float(m.group(1)), to_float(m.group(2))))
            text = _cut(text, m)
        else:
            if m := _MIN_RE.search(text):
                min_price = to_float(m.group(1))
                text = _cut(text, m)
            if m := _MAX_RE.search(text):
                max_price = to_float(m.group(1))
                text = _cut(text, m)
    except ValueError:
        return None

    terms, excludes = [], []
    for token in _TOKEN_RE.findall(text):
        neg = token.startswith("-")
        token = "|".join(a.strip('"').strip() for a in token.lstrip("-").split("|"))
        if not token.strip("|"):
            continue
        (excludes if neg else terms).append(token)
    terms, excludes = _join_known_phrases(terms), _join_known_phrases(excludes)
    if not terms:
        return None
    return AlertSpec(terms=terms, max_price=max_price, excludes=excludes, min_price=min_price)


def alert_matches(spec: AlertSpec, norm_text: str, info: PriceInfo) -> bool:
    if not all(term_matches(norm_text, t) for t in spec.terms):
        return False
    if any(term_matches(norm_text, e) for e in spec.excludes):
        return False
    if spec.max_price is not None or spec.min_price is not None:
        if info.price is None:
            return False
        if spec.max_price is not None and info.price > spec.max_price:
            return False
        if spec.min_price is not None and info.price < spec.min_price:
            return False
    return True


# ---------------------------------------------------------------- "promoção muito boa"

HOT_WORDS = [
    "bug", "bugou", "bugado", "erro de preco", "preco errado", "preco bugado",
    "menor preco historico", "minimo historico", "menor preco da historia",
    "preco historico", "nunca vi esse preco",
]


def hot_words_found(norm_text: str) -> list[str]:
    return [w for w in HOT_WORDS if contains_term(norm_text, w)]


# ---------------------------------------------------------------- produto

# Linhas que não são o nome do produto
_SKIP_LINE = re.compile(
    r"(r\$|https?:|t\.me/|www\.|cupom|link|compre|pegar|resgate|aplique|selecione|vendido|"
    r"loja|frete|parcel|\bpix\b|grupo|sorteio|anuncio|programe e poupe|esgot|\bate \d|"
    r"dias gratis|teste gratis|assine|cadastr|\bprime \(|clique|rodape|\bapp\b|alerta de preco|criar alerta|"
    r"toque |baixe|instale|mostrar mais|lista de|publi\b|me paga um cafe|tempo limitado)"
)
_STOP = {
    "de", "da", "do", "das", "dos", "com", "para", "pra", "e", "em", "o", "a", "os", "as",
    "no", "na", "nos", "nas", "um", "uma", "kit", "original", "novo", "nova", "promo", "oferta",
}


def extract_title(text: str) -> str | None:
    """Acha a linha com o nome do produto (ignora chamadas EM MAIÚSCULAS, preço, cupom e link)."""
    best, best_score, best_shouting = None, 0, False
    for raw in (text or "").splitlines():
        clean = re.sub(r"[^\w\s\-.,/\"'’+%()]", " ", raw)  # tira emojis e símbolos
        clean = re.sub(r"\s+", " ", clean).strip(" -:|.,")
        if len(clean) < 10 or _SKIP_LINE.search(normalize(raw)):
            continue
        words = re.findall(r"[^\W\d_]{2,}", clean)
        if len(words) < 2:
            continue
        letters = [c for c in clean if c.isalpha()]
        shouting = sum(c.isupper() for c in letters) / max(len(letters), 1) > 0.7
        score = min(len(words), 12) + (0 if shouting else 6)
        if score > best_score:
            best, best_score, best_shouting = clean, score, shouting
    # só uma chamada EM MAIÚSCULAS ("CORRE QUE ACABA", nome do grupo): não dá para saber o produto
    if best_shouting:
        return None
    return best


def is_junk_title(title: str | None) -> bool:
    """Título guardado que hoje seria rejeitado (rodapé "#publi...", "clique em mais", nome de grupo em CAIXA ALTA)."""
    if not title:
        return False
    if _SKIP_LINE.search(normalize(title)):
        return True
    letters = [c for c in title if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) / len(letters) > 0.7


def product_tokens(title: str) -> list[str]:
    n = re.sub(r"[^a-z0-9 ]", " ", normalize(title))
    # números soltos ficam (3 tomadas x 6 tomadas, kit com 2 x kit com 5)
    return [t for t in n.split() if (len(t) > 1 or t.isdigit()) and t not in _STOP][:15]


_PACK_WORDS = {"pack", "kit", "combo", "unidades", "un", "pares", "pecas", "jogo", "conjunto", "caixa"}


def same_product(a: list[str], b: list[str]) -> bool:
    """Mesmo produto se quase todas as palavras do título menor aparecem no maior,
    e os números (tamanho, quantidade, modelo) batem."""
    sa, sb = set(a), set(b)
    small = min(len(sa), len(sb))
    if small < 3:
        return sa == sb and small > 0
    if len(sa & sb) / small < 0.85:
        return False
    # números diferentes = produto diferente (28L x 20L, 3 tomadas x 6, 140mm x 120mm)
    da, db = {t for t in sa if any(c.isdigit() for c in t)}, {t for t in sb if any(c.isdigit() for c in t)}
    if da and db and not (da <= db or db <= da):
        return False
    # um é pack/kit e o outro não
    if bool(sa & _PACK_WORDS) != bool(sb & _PACK_WORDS):
        return False
    return True


# ---------------------------------------------------------------- loja, cupom e link

_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")
_STORES = [
    (r"meli\.la|mercadolivre|mercadolibre|mlb\.|\bno ml\b|mercado livre", "Mercado Livre"),
    (r"amzn\.|amazon|link\.amazon", "Amazon"),
    (r"shopee", "Shopee"),
    (r"magazineluiza|magalu|onelink\.me/589508454", "Magalu"),
    (r"kabum", "KaBuM!"),
    (r"terabyte", "Terabyte"),
    (r"pichau", "Pichau"),
    (r"aliexpress|s\.click\.ali", "AliExpress"),
    (r"netshoes", "Netshoes"),
    (r"casasbahia|casas bahia", "Casas Bahia"),
    (r"americanas", "Americanas"),
    (r"carrefour", "Carrefour"),
    (r"centauro", "Centauro"),
    (r"shein", "Shein"),
    (r"temu\.", "Temu"),
]
_COUPON_STOP = {"OFF", "PIX", "ML", "FULL", "APP", "DE", "NO", "NA", "EM", "OU", "USE", "AQUI", "LINK", "CUPOM", "CUPONS"}


def extract_urls(text: str) -> list[str]:
    return [u.rstrip(".,;!") for u in _URL_RE.findall(text or "")]


def detect_store(text: str) -> str | None:
    low = _basic(text)
    for pattern, name in _STORES:
        if re.search(pattern, low):
            return name
    return None


_STORE_WORDS = {"SHOPEE", "AMAZON", "MERCADO", "LIVRE", "MAGALU", "MAGAZINE", "KABUM", "PICHAU", "TERABYTE",
                 "ALIEXPRESS", "NETSHOES", "SHEIN", "TEMU", "AMERICANAS", "CARREFOUR", "CENTAURO", "PRIME",
                 "MERCADOPAGO", "PAGO", "BLACK", "FRIDAY"}


def _good_code(code: str) -> bool:
    return (code not in _COUPON_STOP and code not in _STORE_WORDS and not code.isdigit()
            and re.search(r"[A-Z]", code) is not None)


def extract_coupons(text: str) -> list[str]:
    """Códigos de cupom: palavras EM MAIÚSCULAS logo depois de "cupom" na mesma linha,
    ou sozinhas numa linha (ex.: "☎️ MP1111", "Use: AMAZON30") numa mensagem que fala de cupom."""
    found = []
    lines = (text or "").splitlines()
    for line in lines:
        m = re.search(r"cupo[mn]s?", line, re.IGNORECASE)
        if not m:
            continue
        for code in re.findall(r"\b[A-Z0-9]{4,25}\b", line[m.end():]):
            if _good_code(code) and code not in found:
                found.append(code)
    if re.search(r"cupo[mn]", text or "", re.IGNORECASE):
        # código logo depois de dois-pontos: "limite R$ 70 OFF: APROVEITA15"
        for code in re.findall(r":\s*([A-Z][A-Z0-9]{3,24})\b", text):
            if re.search(r"\d", code) or len(code) >= 6:
                if _good_code(code) and code not in found:
                    found.append(code)
        for line in lines:
            m = re.fullmatch(r"\W*(?:(?:use|codigo|código|cod)\s*:?\s*)?([A-Z0-9]{4,25})\W*", line.strip(), re.IGNORECASE)
            if m and m.group(1).isupper() and re.search(r"\d", m.group(1)) and _good_code(m.group(1)):
                if m.group(1) not in found:
                    found.append(m.group(1))
    return found[:3]


# ---------------------------------------------------------------- cupons de loja

@dataclass
class CouponDeal:
    codes: list[str]
    off_value: float | None = None   # R$ de desconto
    off_pct: float | None = None     # % de desconto (0 a 1)
    min_order: float | None = None   # compra mínima
    store: str | None = None
    cap: float | None = None         # desconto máximo (ex.: "15% OFF, limite R$ 70")

    @property
    def signature(self) -> str:
        """Identifica o mesmo cupom em grupos diferentes, mesmo quando o código não aparece."""
        what = f"{self.off_pct:.2f}%" if self.off_pct is not None else f"R${self.off_value:.0f}"
        return f"{self.store or '?'}|{what}|{self.min_order or 0:.0f}|{self.cap or 0:.0f}"

    @property
    def effective_pct(self) -> float | None:
        """Quanto o cupom vale de verdade, em %, na compra mínima."""
        if self.off_pct is not None:
            return self.off_pct
        if self.off_value and self.min_order:
            return self.off_value / self.min_order
        return None

    @property
    def score(self) -> float:
        """Quanto vale, de 0 a 1: % na compra mínima; sem mínimo, R$ de desconto sobre uma compra de R$ 300."""
        pct = self.effective_pct
        if pct is not None:
            return min(pct, 1.0)
        return min((self.off_value or 0) / 300, 1.0)

    def describe(self) -> str:
        if self.off_value is not None:
            s = f"{fmt_brl(self.off_value)} OFF"
        else:
            s = f"{self.off_pct:.0%} OFF"
        if self.min_order:
            s += f" em compras a partir de {fmt_brl(self.min_order)}"
            if self.off_value is not None:
                s += f" (dá {self.off_value / self.min_order:.0%})"
        if self.cap:
            s += f", desconto máximo de {fmt_brl(self.cap)}"
        return s


_NUMV = r"(\d[\d.]*(?:,\d{1,2})?)"
_OFF_VALUE = re.compile(r"r\$\s*" + _NUMV + r"\s*(?:reais\s*)?(?:off|de desconto|de cupom|de volta)")
_OFF_VALUE2 = re.compile(r"(?:desconto|cupom) de r\$\s*" + _NUMV)
_OFF_PCT = re.compile(r"(\d{1,2})\s*%\s*(?:off|de desconto)")
_CAP = re.compile(r"(?:limite|maximo|max\.?|teto)\s*(?:de\s*)?(?:desconto\s*(?:de\s*)?)?r\$\s*" + _NUMV)
_MIN_ORDER = re.compile(
    r"(?:\bem\b|acima de|a partir de|compras? (?:acima )?de|minimo de|pedidos? (?:acima )?de|minima de)\s*"
    r"(?:compras? de\s*)?r\$\s*" + _NUMV
)


def parse_coupon(text: str, product_price: float | None) -> CouponDeal | None:
    """Mensagem de cupom de loja (ex.: 'R$100 OFF em R$300', cupom MP1111)? Não vale para oferta de produto."""
    norm = normalize(text)
    if not re.search(r"\bcupo[mn]s?\b", norm):
        return None
    deal = CouponDeal(codes=extract_coupons(text), store=detect_store(text))
    if m := _OFF_PCT.search(norm):
        # "15% OFF acima de R$ 59, limite R$ 70 OFF": vale 15%, com teto de R$ 70
        deal.off_pct = int(m.group(1)) / 100
        if c := _CAP.search(norm):
            deal.cap = to_float(c.group(1))
    elif m := _OFF_VALUE.search(norm) or _OFF_VALUE2.search(norm):
        deal.off_value = to_float(m.group(1))
    else:
        return None
    if m := _MIN_ORDER.search(norm):
        deal.min_order = to_float(m.group(1))
    # se tem preço de produto diferente da compra mínima, é oferta de produto com cupom, não cupom de loja
    if product_price is not None and (deal.min_order is None or abs(product_price - deal.min_order) > 0.01):
        return None
    # "resgate o cupom de 20% OFF" dentro de anúncio de produto: sem código e sem compra mínima, não é cupom de loja
    if not deal.codes and deal.min_order is None:
        return None
    if not deal.codes and not extract_urls(text):
        return None
    return deal


# ---------------------------------------------------------------- lixo e "esgotou"

_SPAM = re.compile(
    r"\b(sorteio|sorteando|concorra|participe do|entre no (?:nosso )?(?:grupo|canal)|entrem no|"
    r"indique e ganhe|codigo de indicacao|link de indicacao|convide (?:seus )?amigos|baixe o app e ganhe|"
    r"siga (?:o|nosso) (?:perfil|instagram)|vaga de emprego|grupo vip)\b"
)
_SOLD_OUT = re.compile(
    r"\b(esgotou|esgotad[oa]s?|encerrou|encerrad[oa]s?|acabou|expirou|expirad[oa]s?|indisponivel|"
    r"finalizad[oa]s?|voltou (?:ao|pro) preco|subiu o preco|fim da promo\w*|nao (?:esta|ta) mais)\b"
)


def is_spam(text: str) -> bool:
    """Post de sorteio, indicação ou "entre no canal". Olha só o começo: muitas ofertas
    boas terminam com um rodapé de sorteio do grupo, e essas não podem ser descartadas."""
    head = [l for l in (text or "").splitlines() if l.strip()][:3]
    return bool(_SPAM.search(normalize(" ".join(head))))


def sold_out_words(text: str) -> set[str]:
    return set(_SOLD_OUT.findall(normalize(text)))


def fmt_brl(value: float) -> str:
    s = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {s}"
