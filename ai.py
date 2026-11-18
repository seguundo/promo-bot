"""IA opcional do Promo BOT: conversa nas buscas e (se ligado) dá nota às promoções.

Dois "cérebros" possíveis, escolhidos pela chave que estiver no .env:
- GEMINI_API_KEY (Google, plano GRÁTIS com limite diário) — preferido;
- ANTHROPIC_API_KEY (Claude, pago por uso).
Sem chave nenhuma, o bot funciona igual, só sem a conversa por IA.
"""
from __future__ import annotations

import asyncio
import logging
import time

from pydantic import BaseModel, Field

log = logging.getLogger("promobot.ai")


# ---------------------------------------------------------------- formatos de resposta

class Avaliacao(BaseModel):
    nota: int = Field(ge=0, le=10)
    produto: str
    motivo: str


class PlanoDeBusca(BaseModel):
    eh_busca: bool = Field(description="true se a pessoa quer achar um produto, comparar ou saber um preço")
    termos: list[str] = Field(
        description="1 a 4 palavras-chave do produto, em minúsculas e sem acento, como aparecem em anúncios. "
                    "Use 'a|b' para alternativas (ex.: 'fone|headset'). Não inclua marcas que a pessoa não pediu.")
    excluir: list[str] = Field(description="palavras que indicam acessórios ou coisas que a pessoa não quer")
    preco_min: float | None = Field(description="preço mínimo em reais, se a pessoa disse ou se ajuda a cortar acessórios")
    preco_max: float | None = Field(description="preço máximo em reais, se a pessoa disse")
    resposta: str | None = Field(description="se NÃO for busca, a resposta curta do Promo BOT; senão null")


JUDGE_PROMPT = """Você avalia mensagens de grupos brasileiros de promoção (Telegram).
Dê uma nota de 0 a 10 para o quão excepcional é a oferta para um comprador comum no Brasil:
- 9-10: preço claramente muito abaixo do normal de mercado (erro de preço, bug, mínima histórica real).
- 7-8: desconto real e relevante num produto desejado.
- 4-6: promoção comum, preço "normal de promoção".
- 0-3: sem preço, desconto inflado, produto genérico/duvidoso, propaganda ou mensagem sem oferta.
Use seu conhecimento de preços típicos no Brasil. Desconfie de "de R$ X" inflado.
Responda em português, com o motivo em uma frase curta."""

PLAN_PROMPT = """Transforme a mensagem da pessoa num plano de busca nas ofertas de grupos de promoção.
Se ela só estiver conversando, agradecendo ou perguntando o que você faz, eh_busca=false e escreva a resposta."""

ANSWER_PROMPT = """A pessoa perguntou algo e você procurou nas ofertas que passaram pelos grupos de promoção dela
nos últimos 30 dias. Abaixo estão os resultados (preço mais baixo visto, quando, loja/grupo).
Responda em até 6 linhas curtas, em texto simples (sem markdown, sem asteriscos):
- recomende 1 a 3 opções pelo número da lista e diga em poucas palavras por quê (preço, marca conhecida, recente);
- se os preços forem de dias atrás, lembre que podem ter mudado;
- se nada servir bem, diga com honestidade e sugira criar um alerta.
Não invente produtos nem preços que não estão na lista. Não repita a lista inteira (ela vai junto logo abaixo)."""


# ---------------------------------------------------------------- provedores

class LLM:
    name = "?"

    async def structured(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel | None:
        raise NotImplementedError

    async def text(self, system: str, user: str) -> str | None:
        raise NotImplementedError


class GeminiLLM(LLM):
    """Gemini do Google, plano gratuito. Escolhe sozinho o modelo "flash-lite" mais novo disponível
    (o mais generoso no plano grátis), respeita um intervalo entre pedidos e, se a cota do dia
    acabar, pausa a IA até o dia seguinte."""

    MIN_INTERVAL = 4.5  # segundos entre pedidos (~13 por minuto)

    def __init__(self, api_key: str, model: str | None = None):
        from google import genai
        from google.genai import types

        self._types = types
        self.client = genai.Client(api_key=api_key)
        self.model = model
        self.name = "Gemini"
        self._lock = asyncio.Lock()
        self._last = 0.0
        self.blocked_until = 0.0

    async def _pick_model(self) -> str:
        if self.model:
            return self.model
        names = []
        try:
            async for m in await self.client.aio.models.list():
                actions = m.supported_actions or []
                n = (m.name or "").removeprefix("models/")
                if "generateContent" in actions and "flash-lite" in n and not any(
                        x in n for x in ("preview", "exp", "tts", "image", "live", "audio")):
                    names.append(n)
        except Exception as e:  # noqa: BLE001
            log.warning("Gemini: não consegui listar os modelos (%s)", e)
        # o nome mais "alto" tende a ser a versão mais nova (3.5 > 2.5)
        self.model = sorted(names, reverse=True)[0] if names else "gemini-flash-lite-latest"
        self.name = f"Gemini ({self.model})"
        log.info("IA: usando %s", self.model)
        return self.model

    async def _call(self, system: str, user: str, schema: type[BaseModel] | None):
        if time.time() < self.blocked_until:
            return None
        model = await self._pick_model()
        cfg = {"system_instruction": system, "max_output_tokens": 2048}
        if schema is not None:
            cfg.update(response_mime_type="application/json", response_schema=schema)
        async with self._lock:
            wait = self.MIN_INTERVAL - (time.time() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = time.time()
            try:
                return await self.client.aio.models.generate_content(
                    model=model, contents=user, config=self._types.GenerateContentConfig(**cfg))
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                    # cota do plano grátis acabou: pausa até amanhã (a cota zera à meia-noite do Pacífico)
                    self.blocked_until = time.time() + 6 * 3600
                    log.warning("Gemini: cota grátis esgotada por agora; IA pausada por 6h")
                else:
                    log.warning("Gemini falhou: %s", msg[:200])
                return None

    async def structured(self, system, user, schema):
        resp = await self._call(system, user, schema)
        if resp is None:
            return None
        parsed = getattr(resp, "parsed", None)
        if isinstance(parsed, schema):
            return parsed
        try:
            return schema.model_validate_json(resp.text or "")
        except Exception:  # noqa: BLE001
            return None

    async def text(self, system, user):
        resp = await self._call(system, user, None)
        return (resp.text or "").strip() or None if resp is not None else None


class ClaudeLLM(LLM):
    """Claude (Anthropic), pago por uso."""

    def __init__(self, model: str):
        import anthropic

        self._anthropic = anthropic
        self.client = anthropic.AsyncAnthropic()
        self.model = model
        self.name = f"Claude ({model})"

    async def structured(self, system, user, schema):
        try:
            response = await self.client.messages.parse(
                model=self.model, max_tokens=2048, output_config={"effort": "low"},
                system=system, messages=[{"role": "user", "content": user}], output_format=schema)
        except self._anthropic.APIError as e:
            log.warning("Claude falhou: %s", e)
            return None
        if response.stop_reason == "refusal":
            return None
        return response.parsed_output

    async def text(self, system, user):
        try:
            response = await self.client.messages.create(
                model=self.model, max_tokens=3000, output_config={"effort": "low"},
                system=system, messages=[{"role": "user", "content": user}])
        except self._anthropic.APIError as e:
            log.warning("Claude falhou: %s", e)
            return None
        if response.stop_reason == "refusal":
            return None
        return "".join(b.text for b in response.content if b.type == "text").strip() or None


# ---------------------------------------------------------------- usos

class DealJudge:
    """Dá nota de 0 a 10 a uma promoção (só roda se AI_JUDGE_DEALS=1)."""

    def __init__(self, llm: LLM):
        self.llm = llm

    async def judge(self, text: str) -> Avaliacao | None:
        return await self.llm.structured(JUDGE_PROMPT, text[:3000], Avaliacao)


class Assistant:
    """Entende perguntas livres e responde como o Promo BOT, usando a busca como fonte."""

    def __init__(self, llm: LLM, persona_prompt: str):
        self.llm = llm
        self.persona = persona_prompt

    async def plan(self, question: str) -> PlanoDeBusca | None:
        return await self.llm.structured(self.persona + "\n\n" + PLAN_PROMPT, question[:1500], PlanoDeBusca)

    async def answer(self, question: str, results: str) -> str | None:
        return await self.llm.text(self.persona + "\n\n" + ANSWER_PROMPT,
                                   f"Pergunta: {question[:1500]}\n\nResultados:\n{results}")


def build_llm(env) -> LLM | None:
    """Escolhe o cérebro pela chave disponível: Gemini (grátis) primeiro, depois Claude."""
    if env.get("GEMINI_API_KEY"):
        return GeminiLLM(env["GEMINI_API_KEY"], env.get("GEMINI_MODEL") or None)
    if env.get("ANTHROPIC_API_KEY"):
        return ClaudeLLM(env.get("AI_MODEL") or "claude-haiku-5-5")
    return None
