"""PromoBot: lê seus grupos de promoção (via sua conta) e avisa pelo seu bot.

Rode `python login.py` uma vez antes, para criar a sessão da sua conta.
Amigos podem usar o mesmo bot com um convite (/convidar).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import html
import io
import json
import logging
import math
import statistics
import os
import re
import sys
import time
from dataclasses import dataclass

from dotenv import load_dotenv
from telethon import Button, TelegramClient, events
from telethon.tl.types import MessageEntityStrike

from parsing import (
    PriceInfo,
    alert_matches,
    detect_store,
    extract_coupons,
    extract_prices,
    extract_title,
    extract_urls,
    fmt_brl,
    hot_words_found,
    normalize,
    parse_alert_command,
    product_tokens,
    same_product,
)
import persona
from links import needs_resolving, pid_from_url, resolve_pid
from parsing import AlertSpec, CouponDeal, is_junk_title, is_spam, parse_coupon, sold_out_words
from persona import HELP_OWNER_EXTRA, HELP_USER
from search import Result, parse_question, search, spec_to_command
from storage import Storage

# Roda a partir da pasta do bot (sessão, .env, banco e log ficam aqui)
os.chdir(os.path.dirname(os.path.abspath(__file__)))
load_dotenv()

from logging.handlers import RotatingFileHandler  # noqa: E402

_handlers: list[logging.Handler] = [
    RotatingFileHandler("promobot.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
]
if sys.stderr is not None:  # no Windows, pythonw.exe roda sem console
    _handlers.append(logging.StreamHandler())
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=_handlers,
)
logging.getLogger("telethon").setLevel(logging.WARNING)
log = logging.getLogger("promobot")


def env_list(name: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
SESSION = os.getenv("SESSION_NAME", "conta")
ONLY_CHATS = env_list("ONLY_CHATS")
IGNORE_CHATS = env_list("IGNORE_CHATS")
AI_MODEL = os.getenv("AI_MODEL", "claude-haiku-5-5")
AI_MAX_PER_DAY = int(os.getenv("AI_MAX_PER_DAY", "300"))
AI_PREFILTER_DISCOUNT = float(os.getenv("AI_PREFILTER_DISCOUNT", "30")) / 100
DEDUP_HOURS = float(os.getenv("DEDUP_HOURS", "12"))
HISTORY_DAYS = 30

if not (API_ID and API_HASH and BOT_TOKEN):
    log.error("Preencha API_ID, API_HASH e BOT_TOKEN no arquivo .env")
    sys.exit(1)

storage_path = os.getenv("DB_PATH", "promobot.db")
storage = Storage(storage_path)

judge = None       # IA julgando promoções (opcional, AI_JUDGE_DEALS=1)
assistant = None   # IA conversando nas buscas (opcional, basta uma chave: GEMINI_API_KEY é grátis)
llm = None
try:
    from ai import Assistant, DealJudge, build_llm

    llm = build_llm(os.environ)
except Exception:  # noqa: BLE001
    log.exception("IA desligada: não consegui iniciar")
if llm:
    assistant = Assistant(llm, persona.AI_SYSTEM)
    if os.getenv("AI_JUDGE_DEALS", "0") == "1":
        judge = DealJudge(llm)
    if llm.name.startswith("Gemini"):
        # o plano grátis do Gemini tem limite diário: não gasta tudo (vale mesmo com AI_MAX_PER_DAY antigo no .env)
        AI_MAX_PER_DAY = int(os.getenv("GEMINI_MAX_PER_DAY", "150"))


# ------------------------------------------------------------ estado e configurações

class AIBudget:
    def __init__(self, per_day: int):
        self.per_day = per_day
        self.day = dt.date.today()
        self.used = 0

    def take(self) -> bool:
        today = dt.date.today()
        if today != self.day:
            self.day, self.used = today, 0
        if self.used >= self.per_day:
            return False
        self.used += 1
        return True


ai_budget = AIBudget(AI_MAX_PER_DAY)
stats = {"lidas": 0, "repetidas": 0, "inicio": time.time(), "ultima_msg": time.time()}
OWNER_ID = 0  # definido ao conectar (é você)


def setting_num(key: str, default: float) -> float:
    return float(storage.get(key, str(default)))


def ukey(uid: int, key: str) -> str:
    """Configurações do dono mantêm o nome antigo; as dos amigos ganham prefixo."""
    return key if uid == OWNER_ID else f"u:{uid}:{key}"


def user_get(uid: int, key: str, default: str = "") -> str:
    return storage.get(ukey(uid, key), default)


def user_set(uid: int, key: str, value: str) -> None:
    storage.set(ukey(uid, key), value)


def user_bool(uid: int, key: str, default: bool) -> bool:
    return user_get(uid, key, "1" if default else "0") == "1"


def all_users() -> list[int]:
    return [OWNER_ID] + [r["user_id"] for r in storage.list_users()]


def in_quiet_hours(uid: int, now: dt.datetime | None = None) -> bool:
    """Horário de silêncio, ex.: "23-7" (das 23h às 7h)."""
    raw = user_get(uid, "silencio", "")
    if not raw:
        return False
    start, end = (int(x) for x in raw.split("-"))
    h = (now or dt.datetime.now()).hour
    return (start <= h < end) if start < end else (h >= start or h < end)


def text_hash(norm: str) -> str:
    core = re.sub(r"https?://\S+|t\.me/\S+", "", norm)
    core = re.sub(r"[^a-z0-9 ]", "", core)[:250]
    return hashlib.sha1(core.encode()).hexdigest()


# ------------------------------------------------------------ análise

@dataclass
class Verdict:
    kind: str        # "alerta" ou "boa"
    header: str
    basis: str = ""  # por que avisou: alerta, historico, desconto, palavras, ia


@dataclass
class Offer:
    info: PriceInfo
    title: str | None
    tokens: list[str]   # palavras do nome do produto (vazio se não deu para identificar)
    url: str | None = None
    pid: str | None = None  # código do produto tirado do link (ex.: amz:B08LBQWQV4)


def product_url(text: str) -> str | None:
    urls = [u for u in extract_urls(text) if "t.me/" not in u]
    return urls[0] if urls else None


def read_offer(text: str, strikes: list[str]) -> Offer:
    """Lê preço, nome e código do produto (o código só pelo link, sem abrir nada)."""
    info = extract_prices(text, strikes)
    title = extract_title(text) if info.price is not None else None
    tokens = product_tokens(title) if title else []
    url = product_url(text)
    pid = pid_from_url(url) if info.price is not None else None
    if pid is None and url:
        known, cached = storage.cached_link(url)
        pid = cached if known else None
    return Offer(info, title, tokens if len(tokens) >= 2 else [], url, pid)


async def resolve_offer_pid(offer: Offer) -> None:
    """Abre o link curto (uma vez por link) para descobrir o código do produto."""
    if offer.pid or offer.info.price is None or not needs_resolving(offer.url):
        return
    known, _ = storage.cached_link(offer.url)
    if known:
        return
    offer.pid = await asyncio.to_thread(resolve_pid, offer.url)
    storage.cache_link(offer.url, offer.pid)


def product_key(offer: Offer) -> str:
    """Chave do produto + faixa de preço (5%), para "já avisei disso?"."""
    band = round(math.log(max(offer.info.price or 1, 1)) / math.log(1.05))
    return f"{offer.pid or ' '.join(offer.tokens[:6])}|{band}"


def get_strikes(message) -> list[str]:
    return [
        t for ent, t in (message.get_entities_text() or [])
        if isinstance(ent, MessageEntityStrike)
    ]


def is_conversation(chat_id: int | None) -> bool:
    """Grupo de bate-papo: muitas mensagens e pouquíssimas com preço."""
    if chat_id is None:
        return False
    total, priced, *_ = storage.chat_stats(chat_id)
    return total >= 30 and priced / total < 0.25


@dataclass(frozen=True)
class Rigor:
    label: str
    min_seen: int       # quantas vezes o produto precisa ter aparecido antes
    drop: float         # quanto abaixo do preço típico (mediana)
    percentile: float   # produto novo: desconto entre os X% maiores do grupo
    base: float         # desconto mínimo em qualquer caso
    repost_min: int     # postado em N grupos diferentes em 24h = vale a pena


# Valores iniciais; o bot se recalibra sozinho com o histórico (calibrate.py) para manter
# ~7, ~15 e ~30 avisos de "vale a pena" por dia, mesmo quando você entra em grupos novos.
RIGOR = {
    "exigente": Rigor("exigente (~7 por dia)", 4, 0.30, 0.95, 0.80, 4),
    "equilibrado": Rigor("equilibrado (~15 por dia)", 3, 0.25, 0.95, 0.80, 3),
    "generoso": Rigor("generoso (~30 por dia)", 2, 0.20, 0.95, 0.70, 3),
}
_RIGOR_TARGETS = {"exigente": 7, "equilibrado": 15, "generoso": 30}
DEFAULT_RIGOR = "equilibrado"

# Cupons de loja têm o próprio nível (/cupons): valor mínimo do cupom, de 0 a 1 (ver CouponDeal.score).
# Também recalibrado sozinho para ~2, ~5 e ~10 cupons por dia.
COUPON_RIGOR = {"exigente": 0.30, "equilibrado": 0.20, "generoso": 0.10}
_COUPON_TARGETS = {"exigente": 2, "equilibrado": 5, "generoso": 10}


def apply_calibration(data: dict) -> None:
    for level, p in data.items():
        if level in RIGOR:
            old = RIGOR[level]
            RIGOR[level] = Rigor(f"{level} (~{_RIGOR_TARGETS[level]} por dia)", p["min_seen"], p["drop"],
                                 p["percentile"], p["base"], p.get("repost_min", old.repost_min))
    for level, thr in data.get("cupons", {}).items():
        if level in COUPON_RIGOR:
            COUPON_RIGOR[level] = thr


try:
    apply_calibration(json.loads(storage.get("rigor_calibrado", "{}")))
except (ValueError, KeyError):
    pass


async def recalibrate() -> None:
    """Refaz a calibração dos níveis numa thread (não trava os avisos)."""
    import calibrate
    try:
        data = await asyncio.to_thread(calibrate.compute, os.path.abspath(storage_path))
    except Exception:  # noqa: BLE001
        log.exception("Falha ao calibrar os níveis de exigência")
        return
    if data:
        storage.set("rigor_calibrado", json.dumps(data))
        apply_calibration(data)
        log.info("Níveis recalibrados: %s | cupons: %s",
                 {k: v["per_day"] for k, v in data.items() if k in RIGOR}, data.get("cupons"))


COUPON_DEDUP_HOURS = 48


def is_new_coupon(deal: CouponDeal) -> bool:
    """O mesmo cupom costuma ser postado em vários grupos, às vezes sem o código.
    É repetido se já vimos o mesmo código OU a mesma assinatura (loja + desconto + mínimo + teto)."""
    keys = ["cupom-sig:" + deal.signature] + ["cupom:" + c for c in deal.codes]
    seen = [storage.seen_before(k, COUPON_DEDUP_HOURS * 3600) for k in keys]  # registra todas as chaves
    return not any(seen)


def coupon_worth(deal: CouponDeal, level: str) -> bool:
    return deal.score >= COUPON_RIGOR[level]


def user_rigor(uid: int) -> str:
    level = user_get(uid, "rigor", DEFAULT_RIGOR)
    return level if level in RIGOR else DEFAULT_RIGOR


def user_coupon_rigor(uid: int) -> str:
    level = user_get(uid, "rigor_cupons", DEFAULT_RIGOR)
    return level if level in COUPON_RIGOR else DEFAULT_RIGOR


def discount_threshold(chat_id: int | None, level: str = DEFAULT_RIGOR) -> tuple[float, float | None]:
    """Desconto mínimo para avisar: estar entre os maiores descontos daquele grupo."""
    r = RIGOR[level]
    if chat_id is None:
        return r.base, None
    ds = storage.chat_discounts(chat_id)
    median = ds[len(ds) // 2] if ds else None
    thr = max(r.base, ds[min(int(len(ds) * r.percentile), len(ds) - 1)]) if len(ds) >= 10 else r.base
    # cada 👎 do dono num aviso deste grupo deixa o grupo 5 pontos mais exigente
    thr += setting_num(f"ajuste:{chat_id}", 0) / 100
    return min(thr, 0.95), median


def is_muted(offer: Offer, uid: int) -> bool:
    if not offer.tokens:
        return False
    return any(same_product(offer.tokens, r["tokens"].split()) for r in storage.list_muted(uid))


def product_rows(offer: Offer, since_ts: float) -> list:
    """Ofertas do mesmo produto: pelo código do link quando existe, senão pelo nome.
    Nome parecido com código diferente NÃO é o mesmo produto (ex.: kit de 3 x kit de 6)."""
    rows = {}
    if offer.tokens:
        for r in storage.similar_offers(offer.tokens, since_ts, same_product):
            if not (offer.pid and r["pid"] and r["pid"] != offer.pid):
                rows[r["id"]] = r
    if offer.pid:
        for r in storage.offers_by_pid(offer.pid, since_ts):
            rows[r["id"]] = r
    return list(rows.values())


def is_repeat(offer: Offer) -> bool:
    """Mesmo produto, mesmo preço, postado há pouco (em qualquer grupo)."""
    if not (offer.tokens or offer.pid) or offer.info.price is None:
        return False
    price = offer.info.price
    return any(abs(r["price"] - price) <= 0.03 * price
               for r in product_rows(offer, time.time() - DEDUP_HOURS * 3600))


def repost_count(offer: Offer) -> int:
    """Em quantos grupos diferentes esse produto, nesse preço (±5%), apareceu nas últimas 24h."""
    if not (offer.tokens or offer.pid) or offer.info.price is None:
        return 0
    price = offer.info.price
    return len({r["chat_id"] for r in product_rows(offer, time.time() - 86400)
                if abs(r["price"] - price) <= 0.05 * price})


def price_history(offer: Offer) -> list[float]:
    """Preços do mesmo produto vistos nos últimos 30 dias (fora as últimas 12h)."""
    now = time.time()
    return [r["price"] for r in product_rows(offer, now - HISTORY_DAYS * 86400) if now - r["ts"] >= 12 * 3600]


def already_alerted(uid: int, offer: Offer, hours: float = 24) -> bool:
    """A pessoa já recebeu aviso desse produto nas últimas horas?"""
    for r in storage.recent_sent_for(uid, time.time() - hours * 3600):
        if offer.pid and r["pid"] == offer.pid:
            return True
        if offer.tokens and r["tokens"] and same_product(offer.tokens, r["tokens"].split()):
            if not (offer.pid and r["pid"] and r["pid"] != offer.pid):
                return True
    return False


def alert_verdict(norm: str, info: PriceInfo, uid: int, conversa: bool) -> Verdict | None:
    """Alertas de produto específico daquele usuário (em grupo de conversa, só com preço)."""
    if conversa and info.price is None:
        return None
    hits = [(i, s) for i, s in storage.list_alerts(uid) if alert_matches(s, norm, info)]
    if not hits:
        return None
    names = "; ".join(f"#{i} {s.describe()}" for i, s in hits)
    return Verdict("alerta", f"🔔 Achei o que você pediu! ({names})", "alerta")


async def boa_verdict(text: str, offer: Offer, chat_id: int | None, use_ai: bool = True,
                      level: str = DEFAULT_RIGOR) -> Verdict | None:
    """Vale a pena? (depende só da mensagem e do nível de exigência)"""
    info = offer.info
    if info.price is None or is_conversation(chat_id):
        return None
    r = RIGOR[level]
    norm = normalize(text)
    hist = price_history(offer)
    hot = hot_words_found(norm)
    discount = info.discount or 0
    reason = basis = None
    candidate = False
    if hist:
        # Já vimos esse produto: vale a pena se ficou bem abaixo do preço TÍPICO (mediana).
        # A mediana não é enganada por um anúncio errado no histórico, como o mínimo era.
        median = statistics.median(hist)
        # abaixo de 15% do preço típico quase sempre é leitura errada (valor do cupom, parcela...)
        if len(hist) >= r.min_seen and median * 0.15 <= info.price <= median * (1 - r.drop):
            off = 1 - info.price / median
            reason = (f"{off:.0%} abaixo do preço típico dele nos seus grupos "
                      f"({fmt_brl(median)}, visto {len(hist)}x em {HISTORY_DAYS} dias")
            if info.price < min(hist):
                reason += "; é o menor preço que já vi"
            reason, basis = reason + ")", "historico"
    else:
        thr, median = discount_threshold(chat_id, level)
        if discount >= thr:
            reason, basis = f"{discount:.0%} de desconto", "desconto"
            if median is not None and thr > r.base:
                reason += f"; o normal deste grupo é ~{median:.0%}"
        elif hot:
            reason, basis = "menciona: " + ", ".join(hot), "palavras"
        candidate = discount >= AI_PREFILTER_DISCOUNT or bool(hot)

    if judge and use_ai:
        if (reason or candidate) and ai_budget.take():
            result = await judge.judge(text)
            if result and result.nota >= setting_num("nota", 8):
                return Verdict("boa", f"🔥 Essa vale a pena (nota {result.nota}/10)\n"
                                      f"{result.produto}: {result.motivo}", "ia")
        return None

    if reason:
        return Verdict("boa", f"🔥 Essa vale a pena: {reason}", basis)
    return None


async def plan_deliveries(text: str, offer: Offer, chat_id: int | None, use_ai: bool = True,
                          repeat: bool = False, reposts: int = 0,
                          coupon: CouponDeal | None = None) -> list[tuple[int, Verdict]]:
    """Para cada usuário (você e amigos): avisa?

    - alertas de produto são de cada um;
    - "vale a pena" depende do nível (/rigor) de cada um;
    - repost: a mesma oferta repetida em vários grupos (repeat=True) só vira aviso quando
      chega a N grupos, e nunca para quem já foi avisado desse produto.
    """
    norm = normalize(text)
    conversa = is_conversation(chat_id)
    boas: dict[str, Verdict | None] = {}   # uma análise por nível de exigência
    coupon_new = bool(coupon) and is_new_coupon(coupon)
    out = []
    for uid in all_users():
        if user_bool(uid, "pausado", False):
            continue
        verdict = None
        if repeat:
            # oferta já vista há pouco: só interessa se virou "postada em vários grupos"
            level = user_rigor(uid)
            if (user_bool(uid, "boas", True) and reposts >= RIGOR[level].repost_min
                    and not already_alerted(uid, offer)
                    and not storage.seen_before(f"repost:{uid}:{product_key(offer)}", 24 * 3600)):
                verdict = Verdict("boa", f"🔥 Essa vale a pena: postada em {reposts} grupos diferentes "
                                         "nas últimas horas (sinal de oferta quente)", "repostado")
        else:
            verdict = alert_verdict(norm, offer.info, uid, conversa)
            if coupon:
                if (not verdict and coupon_new and user_bool(uid, "cupons", True)
                        and coupon_worth(coupon, user_coupon_rigor(uid))):
                    where = f" no {coupon.store}" if coupon.store else ""
                    verdict = Verdict("cupom", f"🎟️ Cupom que vale a pena{where}: {coupon.describe()}", "cupom")
            elif not verdict and user_bool(uid, "boas", True):
                level = user_rigor(uid)
                if level not in boas:
                    boas[level] = await boa_verdict(text, offer, chat_id, use_ai, level)
                verdict = boas[level]
                if verdict and already_alerted(uid, offer):
                    verdict = None
        if verdict and not is_muted(offer, uid):
            out.append((uid, verdict))
    return out


CATCH_UP_ALERT_HOURS = 2  # mensagens perdidas mais novas que isso ainda viram aviso
LEARN_VERSION = "4"  # 4: guarda também código do produto, cupons e onde parou em cada grupo
MAX_MSGS_PER_GROUP = 6000


async def learn_history(user: TelegramClient, only_ids: set[int], ignore_ids: set[int], notify,
                        only_new: bool = False, announce: bool = True) -> int:
    """Lê os últimos 30 dias dos grupos para montar o histórico de preços.

    only_new=True: só os grupos que ainda não foram estudados (ex.: grupos em que você acabou de entrar).
    Devolve quantos grupos foram estudados.
    """
    learning_lock = bot_state.setdefault("learn_lock", asyncio.Lock())
    if learning_lock.locked():
        return 0
    async with learning_lock:
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=HISTORY_DAYS)
        n_offers = 0
        learned: list[tuple[str, int, int]] = []
        async for d in user.iter_dialogs():
            if not (d.is_group or d.is_channel):
                continue
            if (only_ids and d.id not in only_ids) or d.id in ignore_ids:
                continue
            if only_new and storage.is_learned(d.id):
                continue
            log.info("Estudando %s...", d.name)
            total = priced = offers = 0
            top_id = 0
            try:
                async for m in user.iter_messages(d.entity, limit=MAX_MSGS_PER_GROUP):
                    top_id = max(top_id, m.id)
                    if m.date < since:
                        break
                    text = m.raw_text or ""
                    if m.out or len(text) < 8 or is_spam(text):
                        continue
                    total += 1
                    offer = read_offer(text, get_strikes(m))
                    coupon = parse_coupon(text, offer.info.price)
                    if coupon:
                        storage.add_coupon(m.date.timestamp(), d.id, m.id, coupon.signature, coupon.codes,
                                           coupon.score, commit=False)
                    if offer.info.price is None:
                        continue
                    priced += 1
                    if offer.tokens or offer.pid:
                        storage.add_offer(m.date.timestamp(), d.id, m.id, offer.tokens, offer.title or "",
                                          offer.info.price, offer.info.discount, commit=False,
                                          url=offer.url, pid=offer.pid)
                        offers += 1
                    if total % 500 == 0:
                        storage.commit()
                        await asyncio.sleep(0)  # deixa os avisos em tempo real seguirem
            except Exception as e:  # noqa: BLE001
                log.warning("Não consegui ler o histórico de %s: %s", d.name, e)
                storage.commit()
                continue
            storage.commit()
            storage.set_chat_learned(d.id, d.name, total, priced, top_id or None)
            n_offers += offers
            learned.append((d.name, total, offers))
            await asyncio.sleep(1)
        storage.set("aprendido", LEARN_VERSION)
        log.info("Histórico pronto: %d ofertas de %d grupos", n_offers, len(learned))

    if announce and learned:
        lines = "\n".join(f"• {name}: {total} mensagens, {offers} ofertas" for name, total, offers in learned[:25])
        if len(learned) > 25:
            lines += f"\n… e mais {len(learned) - 25} grupos"
        what = "os grupos novos" if only_new else "todos os seus grupos"
        await notify(
            OWNER_ID,
            f"📚 Estudei {what} (últimos {HISTORY_DAYS} dias):\n{lines}\n\n"
            f"No total, {n_offers} ofertas a mais no meu histórico ({storage.offers_count()} ao todo). "
            "Agora eu sei quando um preço é bom de verdade nesses grupos. Veja como enxergo cada um em /grupos",
        )
    return len(learned)


# ------------------------------------------------------------ formato dos avisos

CAPTION_LIMIT = 1000   # legenda de foto no Telegram: 1024 caracteres
TEXT_LIMIT = 3900      # mensagem de texto: 4096


def price_line(info: PriceInfo) -> str:
    if info.price is None:
        return ""
    s = f"💰 {fmt_brl(info.price)}"
    if info.old_price:
        s += f" (antes {fmt_brl(info.old_price)}"
        s += f", -{info.discount:.0%})" if info.discount else ")"
    elif info.discount:
        s += f" (-{info.discount:.0%})"
    return s


def build_alert(verdict: Verdict, offer: Offer, text: str, chat_title: str, has_photo: bool) -> str:
    """Monta o aviso em HTML: resumo (produto, preço, loja, cupom) + mensagem original."""
    e = html.escape
    lines = [f"<b>{e(verdict.header)}</b>", ""]
    if offer.title:
        lines.append(f"📦 {e(offer.title)}")
    if verdict.kind != "cupom" and (pl := price_line(offer.info)):
        lines.append(f"<b>{e(pl)}</b>")
    if coupons := extract_coupons(text):
        lines.append("🎟️ Cupom: " + " ou ".join(f"<code>{e(c)}</code>" for c in coupons) + " (toque para copiar)")
    where = f"📢 {e(chat_title)}"
    if store := detect_store(text):
        where = f"🏬 {e(store)}  ·  " + where
    lines.append(where)
    summary = "\n".join(lines)

    visible = len(re.sub(r"<[^>]+>", "", summary))
    room = (CAPTION_LIMIT if has_photo else TEXT_LIMIT) - visible - 20
    if room > 40:
        original = text if len(text) <= room else text[:room].rstrip() + "…"
        summary += "\n―――――――――――\n" + e(original)
    return summary


def build_buttons(verdict: Verdict, offer: Offer, text: str, group_link: str, sent_id: int,
                  with_urls: bool = True) -> list:
    rows = []
    if with_urls:
        row = []
        urls = [u for u in extract_urls(text) if "t.me/" not in u]
        if urls:
            row.append(Button.url("🛒 Abrir oferta", urls[0]))
        if group_link:
            row.append(Button.url("📢 Ver no grupo", group_link))
        if row:
            rows.append(row)
    row = []
    if offer.tokens:
        row.append(Button.inline("🔕 Silenciar produto", f"mute:{sent_id}".encode()))
    if verdict.kind == "boa":
        row.append(Button.inline("👎 Não era boa", f"bad:{sent_id}".encode()))
    if row:
        rows.append(row)
    return rows


def build_digest(rows: list) -> str:
    """Resumo do dia com as promoções muito boas que ficaram guardadas."""
    e = html.escape
    lines = [f"<b>🗞️ Promo BOT: resumo do dia</b>", f"Separei {len(rows)} promoções que valem a pena:", ""]
    for r in rows:
        offer = read_offer(r["text"], [])
        title = r["title"] or offer.title or (r["text"].splitlines() or ["?"])[0]
        urls = [u for u in extract_urls(r["text"]) if "t.me/" not in u]
        name = f'<a href="{e(urls[0], quote=True)}">{e(title[:70])}</a>' if urls else e(title[:70])
        price = f"<b>{fmt_brl(r['price'])}</b> " if r["price"] else ""
        extra = []
        if offer.info.discount:
            extra.append(f"-{offer.info.discount:.0%}")
        if store := detect_store(r["text"]):
            extra.append(store)
        if coupons := extract_coupons(r["text"]):
            extra.append("cupom <code>" + e(coupons[0]) + "</code>")
        line = f"• {price}{name}" + (f" ({', '.join(extra)})" if extra else "")
        if len("\n".join(lines)) + len(line) > TEXT_LIMIT - 60:
            lines.append(f"… e mais {len(rows) - (len(lines) - 3)}")
            break
        lines.append(line)
    lines += ["", "Confira preço, vendedor e frete antes de fechar. Boas compras! 🤖"]
    return "\n".join(lines)


def human_ago(ts: float) -> str:
    days = (dt.date.today() - dt.date.fromtimestamp(ts)).days
    return "hoje" if days <= 0 else "ontem" if days == 1 else f"há {days} dias"


def format_results(results: list[Result], is_owner: bool) -> str:
    e = html.escape
    lines = []
    for i, r in enumerate(results, 1):
        link = r.url
        if not link and is_owner and r.chat_id and r.msg_id and str(r.chat_id).startswith("-100"):
            link = f"https://t.me/c/{str(r.chat_id)[4:]}/{r.msg_id}"
        name = f'<a href="{e(link, quote=True)}">{e(r.title[:75])}</a>' if link else e(r.title[:75])
        price = f"<b>{fmt_brl(r.price)}</b>"
        if r.last_price > r.price * 1.02:
            price += f" (depois voltou a {fmt_brl(r.last_price)})"
        where = detect_store(r.url or "") or r.chat
        seen = f" · visto {r.seen}x" if r.seen > 1 else ""
        lines.append(f"{i}. {price} {name}\n     {human_ago(r.best_ts)} · {e(where)}{seen}")
    return "\n".join(lines)


def results_for_ai(results: list[Result]) -> str:
    return "\n".join(
        f"{i}. {fmt_brl(r.price)} | {r.title[:90]} | {human_ago(r.best_ts)} | "
        f"{detect_store(r.url or '') or r.chat} | visto {r.seen}x"
        + (f" | desconto anunciado {r.discount:.0%}" if r.discount else "")
        for i, r in enumerate(results, 1)
    )


_GREETINGS = {"oi", "ola", "bom dia", "boa tarde", "boa noite", "e ai", "eai", "opa", "salve"}
_HELP_WORDS = {"ajuda", "me ajuda", "help", "socorro", "como funciona", "o que voce faz", "comandos", "menu"}
_THANKS = {"obrigado", "obrigada", "valeu", "vlw", "brigado", "obg", "tmj", "show", "top", "beleza", "blz", "ok"}


async def answer_question(question: str, uid: int) -> tuple[str, AlertSpec | None]:
    """Responde uma pergunta livre procurando nas ofertas dos últimos 30 dias. Devolve (HTML, busca)."""
    e = html.escape
    q = normalize(question).strip(" ?!.")
    if q in _GREETINGS:
        return ("Oi! 🤖 Tô de olho nos seus grupos. Quer procurar algo? Me pergunta, por exemplo: "
                "<i>tem fone bluetooth bom até 200?</i>"), None
    if q in _THANKS:
        return "Por nada! Qualquer coisa, tô por aqui. 🤖", None
    if q in _HELP_WORDS and not assistant:
        return e(help_for(uid)), None

    spec = None
    if assistant and ai_budget.take():
        plan = await assistant.plan(question)
        if plan and not plan.eh_busca:
            return e(plan.resposta or "Tô por aqui! Me diz o que você procura. 🤖"), None
        if plan and plan.termos:
            spec = AlertSpec(terms=[normalize(t) for t in plan.termos][:4],
                             max_price=plan.preco_max, excludes=[normalize(t) for t in plan.excluir],
                             min_price=plan.preco_min)
    if spec is None:
        spec = parse_question(question)
    if spec is None:
        return ("Não entendi qual produto você procura. 🤔 Me diga assim, por exemplo:\n"
                "<i>tem fone bluetooth até 200?</i> ou <i>quanto tá a air fryer mondial?</i>"), None

    rows = storage.recent_offers(time.time() - HISTORY_DAYS * 86400)
    results, exact = search(spec, rows)
    asked = e(spec_to_command(spec))
    if not results:
        return (f"🔎 Procurei <b>{asked}</b> nas ofertas dos últimos {HISTORY_DAYS} dias dos seus grupos "
                "e não vi nada assim. Quer que eu fique de olho e te avise quando aparecer?"), spec

    listing = format_results(results, uid == OWNER_ID)
    intro = None
    if assistant and ai_budget.take():
        intro = await assistant.answer(question, results_for_ai(results))
    if intro:
        head = e(intro)
    elif exact:
        head = (f"🔎 Procurei <b>{asked}</b> nos últimos {HISTORY_DAYS} dias dos seus grupos. "
                f"Achei {len(results)} {'opção' if len(results) == 1 else 'opções'}, da mais barata para a mais cara:")
    else:
        head = (f"🔎 Não achei <b>{asked}</b> com todas as palavras, mas estes chegam perto "
                "(da mais barata para a mais cara):")
    tail = "\n\nOs preços são de quando apareceram nos grupos e podem ter mudado. Confira no site antes de comprar."
    return f"{head}\n\n{listing}{tail}", spec


def message_link(chat, chat_id: int, msg_id: int) -> str:
    username = getattr(chat, "username", None)
    if username:
        return f"https://t.me/{username}/{msg_id}"
    s = str(chat_id)
    if s.startswith("-100"):
        return f"https://t.me/c/{s[4:]}/{msg_id}"
    return ""


# ------------------------------------------------------------ ajuda

OWNER_ONLY = {"/convidar", "/usuarios", "/expulsar", "/grupos", "/nota", "/vigia", "/status", "/aprender"}
bot_state: dict = {}  # funções criadas ao conectar (ex.: estudar grupos sob demanda)


def help_for(uid: int) -> str:
    base = HELP_USER.format(rigor=RIGOR[user_rigor(uid)].label)
    if uid != OWNER_ID:
        return base
    vigia = storage.get("vigia", "2")
    return base + HELP_OWNER_EXTRA.format(
        nota=setting_num("nota", 8), vigia="desligado" if vigia == "0" else f"{vigia}h",
    )


async def apply_persona(user: TelegramClient, bot: TelegramClient, bot_username: str) -> None:
    """Coloca nome, bio, descrição, menu de comandos e foto do Promo BOT no Telegram.

    Só refaz quando persona.py ou avatar.jpg mudam.
    """
    from telethon.tl import functions, types

    avatar = "avatar.jpg"
    sig_src = persona.NAME + persona.ABOUT + persona.DESCRIPTION + repr(persona.COMMANDS) + repr(persona.OWNER_COMMANDS)
    if os.path.exists(avatar):
        sig_src += str(int(os.path.getmtime(avatar)))
    sig = hashlib.sha1(sig_src.encode()).hexdigest()
    if storage.get("persona", "") == sig:
        return
    try:
        await bot(functions.bots.SetBotInfoRequest(
            lang_code="", name=persona.NAME, about=persona.ABOUT, description=persona.DESCRIPTION))
        await bot(functions.bots.SetBotCommandsRequest(
            scope=types.BotCommandScopeDefault(), lang_code="",
            commands=[types.BotCommand(c, d) for c, d in persona.COMMANDS]))
        await bot(functions.bots.SetBotCommandsRequest(
            scope=types.BotCommandScopePeer(peer=await bot.get_input_entity(OWNER_ID)), lang_code="",
            commands=[types.BotCommand(c, d) for c, d in persona.OWNER_COMMANDS]))
        if os.path.exists(avatar):
            # a foto de um bot só pode ser trocada pela conta dona dele (a sua)
            uploaded = await user.upload_file(avatar)
            await user(functions.photos.UploadProfilePhotoRequest(
                bot=await user.get_input_entity(bot_username), file=uploaded))
        storage.set("persona", sig)
        log.info("Persona do %s aplicada no Telegram", persona.NAME)
    except Exception as e:  # noqa: BLE001
        log.warning("Não consegui aplicar a persona no Telegram: %s", e)


async def resolve_chats(user: TelegramClient, items: list[str]) -> set[int]:
    ids = set()
    for item in items:
        try:
            if item.lstrip("-").isdigit():
                ids.add(int(item))
            else:
                ids.add(await user.get_peer_id(item))
        except Exception as e:  # noqa: BLE001
            log.warning("Não achei o grupo %r: %s", item, e)
    return ids


# ------------------------------------------------------------ principal

#: Endereços oficiais dos servidores do Telegram. A sessão às vezes guarda um
#: endereço secundário que sai do ar (aconteceu em 16/12/2026 com o 149.154.175.54).
OFFICIAL_DC = {1: "149.154.175.53", 2: "149.154.167.51", 3: "149.154.175.100",
               4: "149.154.167.91", 5: "91.108.56.130"}


def use_official_dc(client: TelegramClient) -> None:
    s = client.session
    ip = OFFICIAL_DC.get(s.dc_id)
    if ip and s.server_address != ip:
        log.info("Trocando servidor do Telegram %s -> %s", s.server_address, ip)
        s.set_dc(s.dc_id, ip, 443)


async def main() -> None:
    global OWNER_ID
    bot_state["learn_lock"] = asyncio.Lock()  # novo a cada conexão (cada asyncio.run tem seu laço)
    user = TelegramClient(SESSION, API_ID, API_HASH)
    use_official_dc(user)
    await user.connect()
    if not await user.is_user_authorized():
        log.error("Sua conta não está logada. Rode antes: python login.py")
        sys.exit(1)
    me = await user.get_me()
    OWNER_ID = me.id
    storage.claim_owner(OWNER_ID)

    bot = TelegramClient("bot", API_ID, API_HASH)
    use_official_dc(bot)
    await bot.start(bot_token=BOT_TOKEN)
    bot_me = await bot.get_me()
    await apply_persona(user, bot, bot_me.username)

    only_ids = await resolve_chats(user, ONLY_CHATS)
    ignore_ids = await resolve_chats(user, IGNORE_CHATS)

    async def notify(uid: int, text: str, **kw) -> None:
        try:
            await bot.send_message(uid, text[:4000], link_preview=kw.pop("link_preview", True), **kw)
        except Exception as e:  # noqa: BLE001
            log.error("Não consegui mandar mensagem para %s (%s). A pessoa precisa abrir @%s e mandar /start.",
                      uid, e, bot_me.username)

    async def send_alert(uid, verdict, offer, text, chat_title, group_link, sent_id, photo):
        """Envia o aviso. Tenta com foto e botões; se o Telegram recusar algo, simplifica.
        Devolve a mensagem enviada (para depois responder "esgotou" nela)."""
        silent = in_quiet_hours(uid)
        attempts = ([(True, True)] if photo else []) + [(False, True), (False, False)]
        for use_photo, with_urls in attempts:
            body = build_alert(verdict, offer, text, chat_title, has_photo=use_photo)
            buttons = build_buttons(verdict, offer, text, group_link, sent_id, with_urls) or None
            try:
                if use_photo:
                    f = io.BytesIO(photo)
                    f.name = "oferta.jpg"
                    return await bot.send_file(uid, f, caption=body, parse_mode="html", buttons=buttons,
                                               silent=silent)
                return await bot.send_message(uid, body, parse_mode="html", buttons=buttons,
                                              link_preview=True, silent=silent)
            except Exception as e:  # noqa: BLE001
                log.warning("Envio para %s falhou (foto=%s, links=%s): %s", uid, use_photo, with_urls, e)
        await notify(uid, f"{verdict.header}\n\n{text}", silent=silent)
        return None

    async def send_digest(uid: int, force: bool = False) -> int:
        rows = storage.queued_for(uid)
        if not rows:
            if force:
                await notify(uid, "🗞️ Ainda não guardei nenhuma promoção para o resumo. Tô de olho!")
            return 0
        try:
            await bot.send_message(uid, build_digest(rows), parse_mode="html", link_preview=False,
                                   silent=in_quiet_hours(uid))
        except Exception as e:  # noqa: BLE001
            log.error("Resumo para %s falhou: %s", uid, e)
            return 0
        storage.mark_delivered([r["id"] for r in rows])
        return len(rows)

    # ---------------- leitura dos grupos (sua conta)
    def watched(chat_id: int) -> bool:
        return not ((only_ids and chat_id not in only_ids) or chat_id in ignore_ids)

    async def process_message(message, chat, chat_id: int, deliver: bool = True) -> None:
        """Analisa uma mensagem de grupo: guarda no histórico e, se for o caso, avisa.
        deliver=False: só aprende (mensagens antigas recuperadas depois do PC dormir)."""
        storage.set_watermark(chat_id, message.id)
        text = message.raw_text or ""
        if message.out or len(text) < 8:
            return
        stats["lidas"] += 1
        # texto igual já visto (outro grupo repostou): conta como repetida, mas ainda soma na repostagem
        same_text = storage.seen_before(text_hash(normalize(text)), DEDUP_HOURS * 3600)
        if is_spam(text):
            return
        msg_ts = message.date.timestamp() if message.date else time.time()
        try:
            title = getattr(chat, "title", "?")
            offer = read_offer(text, get_strikes(message))
            info = offer.info
            storage.count_chat(chat_id, title, 1, 1 if info.price is not None else 0)
            if deliver:
                await resolve_offer_pid(offer)
            coupon = None if is_conversation(chat_id) else parse_coupon(text, info.price)
            if coupon:
                storage.add_coupon(msg_ts, chat_id, message.id, coupon.signature, coupon.codes, coupon.score)
            repeat = same_text or is_repeat(offer)
            if offer.tokens or offer.pid:
                storage.add_offer(msg_ts, chat_id, message.id, offer.tokens, offer.title or "",
                                  info.price, info.discount, url=offer.url, pid=offer.pid)
            if repeat:
                stats["repetidas"] += 1
            if not deliver:
                return
            deliveries = await plan_deliveries(text, offer, chat_id, repeat=repeat,
                                               reposts=repost_count(offer) if repeat else 0, coupon=coupon)
        except Exception:  # noqa: BLE001
            log.exception("Erro analisando mensagem")
            return
        if not deliveries:
            return

        group_link = message_link(chat, chat_id, message.id)
        photo = None
        for uid, verdict in deliveries:
            # "vale a pena" de quem pediu resumo fica guardado para o resumo diário
            to_digest = verdict.kind == "boa" and user_get(uid, "resumo", "") != ""
            sent_id = storage.log_sent(verdict.kind, title, info.price, text, chat_id, offer.tokens,
                                       offer.title, verdict.basis, uid, queued=to_digest,
                                       src_msg_id=message.id, pid=offer.pid)
            if to_digest:
                continue
            if photo is None and message.photo:
                try:
                    photo = await message.download_media(file=bytes)
                except Exception as e:  # noqa: BLE001
                    log.warning("Não consegui baixar a foto: %s", e)
                    photo = b""
            late = time.time() - msg_ts > 600
            v = verdict
            if late:  # recuperada depois do PC dormir: diz de quando é
                v = Verdict(verdict.kind, verdict.header + f"\n🕓 Postada às {message.date.astimezone():%H:%M} "
                                          "(eu estava offline)", verdict.basis)
            msg = await send_alert(uid, v, offer, text, title, group_link, sent_id, photo or None)
            if msg is not None:
                storage.set_bot_msg(sent_id, msg.id)
            log.info("Enviado (%s/%s) de %s para %s", verdict.kind, verdict.basis, title, uid)

    @user.on(events.NewMessage(incoming=True))
    async def on_group_message(event):
        if not (event.is_group or event.is_channel) or not watched(event.chat_id):
            return
        stats["ultima_msg"] = time.time()
        await process_message(event.message, await event.get_chat(), event.chat_id)

    async def catch_up() -> None:
        """Depois de o PC dormir ou a internet cair: lê o que os grupos postaram enquanto isso.
        Ofertas de até 2h atrás ainda viram aviso; as mais antigas só entram no histórico."""
        total = sent_window = 0
        async for d in user.iter_dialogs():
            if not (d.is_group or d.is_channel) or not watched(d.id):
                continue
            wm = storage.get_watermark(d.id)
            if not wm:
                continue  # grupo novo: o estudo do histórico cuida dele
            try:
                async for m in user.iter_messages(d.entity, min_id=wm, reverse=True, limit=1500):
                    fresh = m.date and time.time() - m.date.timestamp() < CATCH_UP_ALERT_HOURS * 3600
                    await process_message(m, d.entity, d.id, deliver=bool(fresh))
                    total += 1
                    sent_window += bool(fresh)
            except Exception as e:  # noqa: BLE001
                log.warning("Não consegui recuperar %s: %s", d.name, e)
        if total:
            log.info("Recuperei %d mensagens perdidas (%d recentes o bastante para avisar)", total, sent_window)
            stats["ultima_msg"] = time.time()

    @user.on(events.MessageEdited())
    async def on_edit(event):
        """O grupo editou a oferta para "esgotou"/"encerrado": marca o aviso que eu mandei."""
        if not (event.is_group or event.is_channel) or not watched(event.chat_id):
            return
        new_words = sold_out_words(event.raw_text or "")
        if not new_words:
            return
        for row in storage.sent_for_source(event.chat_id, event.id, time.time() - 48 * 3600):
            if new_words <= sold_out_words(row["text"] or ""):
                continue  # a palavra já estava no post original ("vai esgotar rápido" não conta)
            if storage.seen_before(f"esgotou:{row['id']}", 7 * 86400):
                continue
            try:
                await bot.send_message(row["user_id"], "⚠️ Essa já era: o grupo atualizou o post dizendo que "
                                       "esgotou ou encerrou.", reply_to=row["bot_msg_id"], silent=True)
                log.info("Avisei 'esgotou' para %s (aviso %s)", row["user_id"], row["id"])
            except Exception as e:  # noqa: BLE001
                log.warning("Não consegui avisar 'esgotou': %s", e)

    # ---------------- botões dos avisos
    @bot.on(events.CallbackQuery())
    async def on_button(event):
        action, _, sid = event.data.decode(errors="ignore").partition(":")
        if action == "mk":  # "me avisa quando aparecer" depois de uma busca
            uid = event.sender_id
            if uid != OWNER_ID and not storage.is_user(uid):
                return
            command = storage.get(f"busca:{sid}", "")
            spec = parse_alert_command(command) if command else None
            if not spec:
                await event.answer("Essa busca expirou. Crie com /alerta <produto>.")
                return
            alert_id = storage.add_alert(spec, uid)
            await event.answer(f"🔔 Combinado! Alerta #{alert_id}: {spec.describe()}. Tô de olho.", alert=True)
            return
        row = storage.get_sent(int(sid)) if sid.isdigit() else None
        if not row or row["user_id"] != event.sender_id:
            await event.answer("Não encontrei esse aviso, ele pode ser antigo.")
            return
        uid = event.sender_id
        tokens = (row["tokens"] or "").split()
        done = []
        if action in ("mute", "bad") and tokens:
            storage.mute(tokens, row["title"] or "", 30, uid)
            done.append("não falo mais desse produto por 30 dias (dá para desfazer em /silenciados)")
        if (action == "bad" and uid == OWNER_ID and row["reason"] in ("desconto", "palavras")
                and row["chat_id"]):
            key = f"ajuste:{row['chat_id']}"
            extra = setting_num(key, 0) + 5
            storage.set(key, str(extra))
            done.append(f"vou ser mais exigente com o grupo {row['chat']} (+{extra:g} pontos de desconto)")
        await event.answer(("Entendido: " + "; ".join(done) + ". Obrigado pelo retorno!") if done else "Anotado, obrigado!",
                           alert=bool(done))

    # ---------------- comandos (dono e amigos convidados)
    @bot.on(events.NewMessage(incoming=True))
    async def on_command(event):
        if not event.is_private:
            return
        uid = event.sender_id
        raw = (event.raw_text or "").strip()
        cmd, _, arg = re.sub(r"\s", " ", raw, count=1).partition(" ")
        cmd = cmd.split("@")[0].lower()
        arg = arg.strip()
        is_owner = uid == OWNER_ID
        allowed = is_owner or storage.is_user(uid)

        if not allowed:
            if cmd == "/start" and arg and storage.use_invite(arg):
                sender = await event.get_sender()
                name = " ".join(filter(None, [sender.first_name, sender.last_name])) or str(uid)
                storage.add_user(uid, name)
                await event.reply(f"👋 Oi, {sender.first_name or name}! Eu sou o Promo BOT 🤖 e, a partir de agora, "
                                  "também trabalho para você.\n\n"
                                  "Leio grupos de promoção o dia todo e te aviso quando aparecer o que você procura. "
                                  "Comece me dizendo o que quer, por exemplo:\n/alerta air fryer até 300\n\n"
                                  "Tudo o que sei fazer está em /ajuda.")
                await notify(OWNER_ID, f"👋 {name} entrou com o seu convite. Vou cuidar dos alertas dessa pessoa também. (/usuarios)")
                log.info("Novo usuário: %s (%s)", name, uid)
            else:
                await event.reply("🔒 Oi! Eu sou o Promo BOT 🤖 e trabalho só para quem foi convidado. "
                                  "Se você conhece quem cuida de mim, peça um link de convite.")
            return

        if not raw.startswith("/") or cmd == "/buscar":
            question = arg if cmd == "/buscar" else raw
            if not question:
                await event.reply("O que você procura? Ex.: /buscar fone bluetooth até 200")
                return
            async with bot.action(uid, "typing"):
                reply, spec = await answer_question(question, uid)
            buttons = None
            if spec:
                key = hashlib.sha1(f"{uid}{time.time()}".encode()).hexdigest()[:10]
                storage.set(f"busca:{key}", spec_to_command(spec))
                buttons = [[Button.inline("🔔 Me avisa quando aparecer", f"mk:{key}".encode())]]
            await event.reply(reply, parse_mode="html", link_preview=False, buttons=buttons)
            return
        if cmd in OWNER_ONLY and not is_owner:
            await event.reply("Esse comando é só para quem cuida de mim. Os seus estão em /ajuda.")
            return

        if cmd in ("/start", "/ajuda", "/help"):
            await event.reply(help_for(uid))

        elif cmd == "/alerta":
            spec = parse_alert_command(arg)
            if not spec:
                await event.reply("Me diz o produto assim: /alerta air fryer até 300 -forno")
                return
            alert_id = storage.add_alert(spec, uid)
            msg = f"✅ Anotado! Alerta #{alert_id}: {spec.describe()}\nTô de olho e te aviso quando aparecer."
            if len(spec.terms) > 5:
                msg += (f"\n\n⚠️ Sendo honesto: são {len(spec.terms)} palavras e TODAS precisam aparecer na mensagem, "
                        "então eu quase nunca vou conseguir te avisar. Que tal 2 a 4 palavras-chave? Por exemplo:\n"
                        f"/alerta {' '.join(spec.terms[:3])} entre 500 e 900\n"
                        f"(e apague este com /remover {alert_id})")
            elif spec.max_price is not None and spec.min_price is None:
                msg += ("\n💡 Dica: com uma faixa de preço eu deixo de fora os acessórios baratos, "
                        f"ex.: /alerta {' '.join(spec.terms)} entre {spec.max_price * 0.5:.0f} e {spec.max_price:.0f}")
            await event.reply(msg)

        elif cmd == "/alertas":
            alerts = storage.list_alerts(uid)
            if not alerts:
                await event.reply("Você ainda não tem alertas. Me diz o que procura: /alerta air fryer até 300")
            else:
                await event.reply("📌 Estou de olho em:\n" + "\n".join(f"#{i} — {s.describe()}" for i, s in alerts))

        elif cmd == "/remover":
            if arg.lstrip("#").isdigit() and storage.remove_alert(int(arg.lstrip("#")), uid):
                await event.reply("🗑️ Pronto, apaguei esse alerta.")
            else:
                await event.reply("Não achei esse alerta. Os números estão em /alertas")

        elif cmd == "/boas":
            on = arg.lower() not in ("off", "0", "nao", "não", "desligar")
            user_set(uid, "boas", "1" if on else "0")
            await event.reply("🔥 Combinado: vou te mandar as promoções que valem a pena." if on else
                              "Ok! A partir de agora só te aviso dos seus alertas de produto.")

        elif cmd == "/cupons":
            a = normalize(arg)
            if a in COUPON_RIGOR:
                user_set(uid, "cupons", "1")
                user_set(uid, "rigor_cupons", a)
                await event.reply(f"🎟️ Combinado: nos cupons agora sou {a} (~{_COUPON_TARGETS[a]} por dia; "
                                  f"cupom a partir de {COUPON_RIGOR[a]:.0%} de desconto).")
            elif a in ("off", "0", "nao", "desligar"):
                user_set(uid, "cupons", "0")
                await event.reply("Ok, não te mando mais cupons de loja. Seus alertas de produto continuam.")
            elif a in ("on", "1", "sim", "ligar"):
                user_set(uid, "cupons", "1")
                await event.reply("🎟️ Combinado: cupons de loja ligados.")
            else:
                lvl = user_coupon_rigor(uid)
                state = (f"{lvl} (~{_COUPON_TARGETS[lvl]} por dia, a partir de {COUPON_RIGOR[lvl]:.0%})"
                         if user_bool(uid, "cupons", True) else "desligados")
                await event.reply(
                    f"🎟️ Cupons de loja: {state}.\n\n"
                    "/cupons exigente — só os muito bons (~2 por dia)\n"
                    "/cupons equilibrado — o meio-termo (~5 por dia)\n"
                    "/cupons generoso — mais cupons (~10 por dia)\n"
                    "/cupons off — desligar\n\n"
                    "Eu me recalibro sozinho todo dia para manter esses números.")

        elif cmd == "/resumo":
            a = arg.lower().replace("h", "").strip()
            if a in ("off", "nao", "não", "desligar"):
                user_set(uid, "resumo", "")
                sent = await send_digest(uid)
                await event.reply("🔔 Resumo desligado: as promoções boas voltam a chegar na hora."
                                  + (f" (entreguei as {sent} que estavam guardadas)" if sent else ""))
            elif a == "agora":
                if not await send_digest(uid, force=True):
                    return
            elif a.isdigit() and 0 <= int(a) <= 23:
                user_set(uid, "resumo", str(int(a)))
                await event.reply(f"🗞️ Combinado: guardo as promoções que valem a pena e te entrego tudo junto "
                                  f"todo dia às {int(a)}h. Seus alertas de produto continuam chegando na hora.\n"
                                  "Para ver o que já foi guardado: /resumo agora · para desligar: /resumo off")
            else:
                atual = user_get(uid, "resumo", "")
                await event.reply("Use assim: /resumo 20 (todo dia às 20h), /resumo agora ou /resumo off\n"
                                  f"Atual: {'às ' + atual + 'h' if atual else 'desligado (chegam na hora)'}")

        elif cmd == "/silencio":
            nums = re.findall(r"\d{1,2}", arg)
            if arg.lower().startswith(("off", "nao", "não")):
                user_set(uid, "silencio", "")
                await event.reply("🔔 Horário de silêncio desligado.")
            elif len(nums) == 2 and all(0 <= int(n) <= 23 for n in nums) and nums[0] != nums[1]:
                user_set(uid, "silencio", f"{int(nums[0])}-{int(nums[1])}")
                await event.reply(f"🌙 Das {int(nums[0])}h às {int(nums[1])}h eu continuo trabalhando, "
                                  "mas os avisos chegam sem som.")
            else:
                atual = user_get(uid, "silencio", "")
                await event.reply("Use assim: /silencio 23 7 (das 23h às 7h sem som) ou /silencio off\n"
                                  f"Atual: {atual.replace('-', 'h às ') + 'h' if atual else 'desligado'}")

        elif cmd == "/rigor":
            a = normalize(arg)
            if a in RIGOR:
                user_set(uid, "rigor", a)
                await event.reply(f"🎚️ Combinado: agora sou {RIGOR[a].label} nas promoções que valem a pena. "
                                  "Seus alertas de produto não mudam.")
            else:
                await event.reply(
                    f"🎚️ Hoje estou {RIGOR[user_rigor(uid)].label}.\n\n"
                    "/rigor exigente — só o que é muito bom (~7 por dia)\n"
                    "/rigor equilibrado — o meio-termo (~15 por dia)\n"
                    "/rigor generoso — mais opções, mais avisos (~30 por dia)\n\n"
                    "Eu me recalibro sozinho todo dia (e quando você entra em grupos novos) "
                    "para manter esses números, usando o histórico real dos seus grupos.")

        elif cmd == "/nota":
            try:
                value = float(arg.replace(",", "."))
            except ValueError:
                await event.reply("Use assim: /nota 8")
                return
            storage.set(cmd[1:], str(value))
            await event.reply(f"✅ Ajustado: {cmd[1:]} = {value:g}")

        elif cmd == "/vigia":
            a = arg.lower().replace("h", "").strip()
            if a in ("off", "0", "nao", "não"):
                storage.set("vigia", "0")
                await event.reply("👀 Ok, não vou mais te avisar quando os grupos ficarem quietos.")
            elif a.replace(",", ".").replace(".", "", 1).isdigit() and float(a.replace(",", ".")) > 0:
                storage.set("vigia", a.replace(",", "."))
                await event.reply(f"👀 Combinado: se passar {a}h sem chegar nenhuma mensagem dos grupos "
                                  "(fora da madrugada), eu te aviso e me reconecto.")
            else:
                await event.reply("Use assim: /vigia 2 (avisa após 2h sem mensagens) ou /vigia off")

        elif cmd == "/pausar":
            user_set(uid, "pausado", "1")
            await event.reply("⏸️ Pausei seus avisos. Continuo lendo os grupos; quando quiser voltar, é só mandar /retomar.")

        elif cmd == "/retomar":
            user_set(uid, "pausado", "0")
            await event.reply("▶️ De volta ao trabalho! Seus avisos estão ligados.")

        elif cmd == "/teste":
            if not arg:
                last = storage.last_sent(uid)
                if not last:
                    await event.reply("Cole uma promoção depois do comando: /teste <texto da promoção>")
                    return
                offer = read_offer(last["text"], [])
                demo = Verdict(last["kind"], "🧪 Exemplo: é assim que meus avisos chegam", last["reason"] or "")
                await event.reply("Reenviando seu último aviso como exemplo. Para testar outra promoção: /teste <cole o texto>")
                await send_alert(uid, demo, offer, last["text"], last["chat"], "", last["id"], None)
                return
            offer = read_offer(arg, [])
            verdict = (alert_verdict(normalize(arg), offer.info, uid, False)
                       or await boa_verdict(arg, offer, None))
            hist = price_history(offer)
            await event.reply(
                ("✅ Essa eu avisaria. Veja abaixo como chega:" if verdict else "😴 Essa eu não avisaria.")
                + "\n" + (price_line(offer.info) or "Nenhum preço encontrado.")
                + f"\n📦 Produto: {offer.title or 'não identificado'}"
                + (f"\n📈 Visto {len(hist)}x em {HISTORY_DAYS} dias, mínimo {fmt_brl(min(hist))}" if hist else "")
            )
            if verdict:
                sent_id = storage.log_sent("teste", "teste", offer.info.price, arg, None,
                                           offer.tokens, offer.title, verdict.basis, uid)
                photo = await event.message.download_media(file=bytes) if event.message.photo else None
                await send_alert(uid, verdict, offer, arg, "teste", "", sent_id, photo)

        elif cmd == "/silenciados":
            rows = storage.list_muted(uid)
            if not rows:
                await event.reply("Você não silenciou nenhum produto. Quando algo te incomodar, é só tocar em 🔕 no aviso.")
            else:
                await event.reply(
                    "🔕 Não falo destes produtos (até a data):\n"
                    + "\n".join(f"#{r['id']} {r['title'] or r['tokens']} — até "
                                f"{dt.datetime.fromtimestamp(r['until']):%d/%m}" for r in rows)
                    + "\n\nPara voltar a receber: /reativar <número>"
                )

        elif cmd == "/reativar":
            if arg.lstrip("#").isdigit() and storage.unmute(int(arg.lstrip("#")), uid):
                await event.reply("🔔 Pronto, volto a te avisar desse produto.")
            else:
                await event.reply("Não achei. Os números estão em /silenciados")

        elif cmd == "/convidar":
            code = storage.new_invite(days=7)
            link = f"https://t.me/{bot_me.username}?start={code}"
            await event.reply(
                "🎟️ Convite pronto! Vale para 1 pessoa, por 7 dias. Mande este link:\n\n"
                f"{link}\n\n"
                "Quem entrar toca em Iniciar e já pode criar os próprios alertas. "
                "Recebe ofertas dos grupos que eu leio pela SUA conta, e ninguém vê os alertas de ninguém.",
                link_preview=False,
            )

        elif cmd == "/usuarios":
            rows = storage.list_users()
            if not rows:
                await event.reply("Por enquanto trabalho só para você. Para chamar alguém: /convidar")
            else:
                lines = []
                for r in rows:
                    n_alerts = len(storage.list_alerts(r["user_id"]))
                    n_sent = storage.count_sent_since(7 * 86400, r["user_id"])
                    lines.append(f"• {r['name']} (id {r['user_id']}): {n_alerts} alertas, "
                                 f"{n_sent} avisos em 7 dias")
                await event.reply("👥 Trabalho para:\n" + "\n".join(lines) + "\n\nPara remover: /expulsar <id>")

        elif cmd == "/expulsar":
            if arg.isdigit() and storage.remove_user(int(arg)):
                await event.reply("🚪 Feito. Removi a pessoa e apaguei os alertas dela.")
                await notify(int(arg), "Seu acesso ao Promo BOT foi encerrado. Obrigado pela parceria! 🤖")
            else:
                await event.reply("Não achei. Veja os ids em /usuarios")

        elif cmd == "/aprender":
            only_new = normalize(arg).startswith("nov")
            await event.reply(
                "📚 Combinado! Vou ler os últimos 30 dias "
                + ("dos grupos que ainda não estudei" if only_new else "de todos os seus grupos")
                + ". Grupos movimentados levam alguns minutos; continuo te avisando das promoções enquanto isso, "
                "e te mando um resumo quando terminar.")
            asyncio.create_task(bot_state["learn"](only_new, event.reply))

        elif cmd == "/grupos":
            rows = storage.all_chats()
            if not rows:
                await event.reply("Ainda estou conhecendo os grupos. Volte daqui a pouco.")
                return
            lines = []
            for r in rows[:30]:
                total, priced, median, _, n = storage.chat_stats(r["chat_id"])
                if not total:
                    continue
                if is_conversation(r["chat_id"]):
                    lines.append(f"💬 {r['title']}: conversa ({priced / total:.0%} com preço), sem avisos de \"boa\"")
                    continue
                line = f"🛒 {r['title']}: {total} msgs, {priced / total:.0%} com preço"
                if median is not None and n >= 10:
                    thr, _ = discount_threshold(r["chat_id"], user_rigor(uid))
                    line += f", desconto típico {median:.0%} → avisa a partir de {thr:.0%}"
                lines.append(line)
            await event.reply("\n".join(lines))

        elif cmd == "/status":
            uptime = dt.timedelta(seconds=int(time.time() - stats["inicio"]))
            quiet = int(time.time() - stats["ultima_msg"]) // 60
            await event.reply(
                f"{'⏸️ SEUS AVISOS PAUSADOS' if user_bool(uid, 'pausado', False) else '▶️ Monitorando'}\n"
                f"Ligado há: {uptime}\n"
                f"Última mensagem dos grupos: há {quiet} min\n"
                f"Mensagens lidas desde então: {stats['lidas']}\n"
                f"Repetidas ignoradas: {stats['repetidas']}\n"
                f"Ofertas no histórico de preços: {storage.offers_count()}\n"
                f"Seus avisos nas últimas 24h: {storage.count_sent_since(86400, uid)}\n"
                f"Seus alertas: {len(storage.list_alerts(uid))}\n"
                f"Amigos usando: {len(storage.list_users())}\n"
                f"Promoções muito boas: {'on' if user_bool(uid, 'boas', True) else 'off'}"
                f"{' (resumo às ' + user_get(uid, 'resumo') + 'h)' if user_get(uid, 'resumo') else ''}\n"
                f"Silêncio: {user_get(uid, 'silencio') or 'off'}\n"
                f"IA: {(llm.name + f', {ai_budget.used}/{ai_budget.per_day} pedidos hoje') if llm else 'desligada'}"
            )
        else:
            await event.reply("Não conheço esse comando. O que eu sei fazer está em /ajuda 🤖")

    # ---------------- tarefas de fundo: resumo diário e vigia
    async def digest_loop():
        while True:
            await asyncio.sleep(60)
            now = dt.datetime.now()
            for uid in all_users():
                hour = user_get(uid, "resumo", "")
                if not hour or now.hour != int(hour):
                    continue
                if user_get(uid, "resumo_dia", "") == now.strftime("%Y-%m-%d"):
                    continue
                user_set(uid, "resumo_dia", now.strftime("%Y-%m-%d"))
                n = await send_digest(uid)
                log.info("Resumo diário para %s: %d itens", uid, n)

    async def watchdog_loop():
        warned = False
        while True:
            await asyncio.sleep(300)
            hours = float(storage.get("vigia", "2"))
            gap = time.time() - stats["ultima_msg"]
            if warned and gap < 600:
                warned = False
                await notify(OWNER_ID, "✅ Tudo certo de novo: voltei a receber as mensagens dos grupos.")
            night = dt.datetime.now().hour < 8
            if hours > 0 and not warned and not night and gap > hours * 3600:
                warned = True
                await notify(OWNER_ID, f"⚠️ Faz {gap / 3600:.1f}h que não chega nenhuma mensagem dos seus grupos, e isso não é normal. "
                                       "Vou me reconectar. Se continuar assim, confira a internet do computador "
                                       "(ou use /vigia off se seus grupos são quietos mesmo).")
                log.warning("Sem mensagens há %.1fh; reconectando", gap / 3600)
                stats["ultima_msg"] = time.time()  # dá tempo para a reconexão
                await user.disconnect()  # o laço principal reconecta

    log.info("Logado como %s; bot @%s; IA %s; %d amigos", me.first_name, bot_me.username,
             llm.name if llm else "desligada", len(storage.list_users()))
    await notify(OWNER_ID, "🤖 Promo BOT de volta ao trabalho. Tô de olho nos seus grupos!")
    async def cleanup_history() -> int:
        """Faxina do histórico: tira "produtos" que são lixo e dados de grupos que você saiu.
        Se não conseguir ler a lista de grupos, não apaga nada de grupo."""
        removed = storage.purge_junk_titles(is_junk_title)
        try:
            current = {d.id async for d in user.iter_dialogs() if (d.is_group or d.is_channel) and watched(d.id)}
        except Exception as e:  # noqa: BLE001
            log.warning("Faxina: não consegui ler a lista de grupos (%s); não apaguei dados de grupos", e)
            current = set()
        gone_names: list[str] = []
        if len(current) >= 3:  # trava de segurança contra lista vazia ou incompleta
            n, gone_names = storage.purge_chats_except(current)
            removed += n
        if removed:
            log.info("Faxina do histórico: %d registros removidos%s", removed,
                     f" (grupos que você saiu: {', '.join(gone_names)})" if gone_names else "")
        return removed

    async def new_groups_loop():
        # Ao ligar: primeiro recupera o que perdeu enquanto estava desligado;
        # depois estuda tudo se a forma de estudar mudou, senão só os grupos novos.
        if storage.get("aprendido", "0") == LEARN_VERSION:
            await catch_up()
        full = storage.get("aprendido", "0") != LEARN_VERSION
        n = await learn_history(user, only_ids, ignore_ids, notify, only_new=not full)
        cleaned = await cleanup_history()
        last_cal = float(storage.get("calibrado_em", "0"))
        if n or cleaned or time.time() - last_cal > 86400:
            await recalibrate()
            storage.set("calibrado_em", str(time.time()))
        while True:
            await asyncio.sleep(1800)  # de 30 em 30 min procura grupos em que você entrou
            n = await learn_history(user, only_ids, ignore_ids, notify, only_new=True)
            # grupos novos mudam o volume: recalibra; e de qualquer jeito uma vez por dia
            if n or time.time() - float(storage.get("calibrado_em", "0")) > 86400:
                await recalibrate()
                storage.set("calibrado_em", str(time.time()))

    @user.on(events.ChatAction())
    async def on_join(event):
        # você entrou num grupo novo: estuda o histórico dele logo
        if (event.user_joined or event.user_added) and event.user_id == OWNER_ID:
            await asyncio.sleep(10)
            await learn_history(user, only_ids, ignore_ids, notify, only_new=True)

    async def learn_on_demand(only_new: bool, reply):
        n = await learn_history(user, only_ids, ignore_ids, notify, only_new=only_new)
        if n == 0:
            await reply("📚 " + ("Não achei grupos novos: já estudei todos." if only_new
                                 else "Já estou estudando agora; te aviso quando terminar."))

    bot_state["learn"] = learn_on_demand
    tasks = [asyncio.create_task(digest_loop()), asyncio.create_task(watchdog_loop()),
             asyncio.create_task(new_groups_loop())]
    runs = [asyncio.create_task(user.run_until_disconnected()),
            asyncio.create_task(bot.run_until_disconnected())]
    try:
        # se qualquer uma das conexões cair, encerra as duas e o laço principal reconecta
        await asyncio.wait(runs, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks + runs:
            t.cancel()
        await user.disconnect()
        await bot.disconnect()


if __name__ == "__main__":
    # Impede duas cópias rodando ao mesmo tempo (avisos duplicados)
    import socket

    _lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _lock.bind(("127.0.0.1", 47613))
    except OSError:
        log.error("O PromoBot já está rodando; esta cópia vai fechar.")
        sys.exit(0)

    while True:
        try:
            asyncio.run(main())
            log.warning("Desconectado do Telegram; reconectando em 30s")
        except SystemExit:
            raise
        except Exception:  # noqa: BLE001
            log.exception("Erro inesperado; reiniciando em 30s")
        time.sleep(30)
