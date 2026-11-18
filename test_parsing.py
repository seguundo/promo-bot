"""Testes da leitura de preços e alertas.  Rode:  .venv/bin/python test_parsing.py"""
from parsing import (
    alert_matches,
    extract_prices,
    hot_words_found,
    normalize,
    parse_alert_command,
)


def check(name, got, expected):
    ok = got == expected
    print(("OK   " if ok else "FALHA"), name, "" if ok else f"-> veio {got!r}, esperado {expected!r}")
    return ok


results = []

i = extract_prices("🔥 Air Fryer Mondial 4L\nDe R$ 499,90 por R$ 279,90\n🔗 https://amzn.to/xyz")
results += [check("de/por: preço", i.price, 279.90), check("de/por: antigo", i.old_price, 499.90),
            check("de/por: desconto", round(i.discount, 2), 0.44)]

i = extract_prices("SSD Kingston 1 TB\nR$ 349\nou 10x de R$ 34,90\nCupom: PROMO10")
results += [check("parcelas ignoradas", i.price, 349.0)]

i = extract_prices("Cupom R$ 20 OFF acima de R$ 199")
results += [check("cupom não é preço", i.price, None)]

i = extract_prices("Notebook Acer\nR$ 2.999,00 à vista no PIX")
results += [check("milhar com vírgula", i.price, 2999.0)]

i = extract_prices("Monitor LG R$ 1.299")
results += [check("milhar sem centavos", i.price, 1299.0)]

i = extract_prices("Fone JBL por R$ 129.90")
results += [check("ponto decimal", i.price, 129.90)]

i = extract_prices("Preço de R$ 99,90")
results += [check("'preço de' sozinho", i.price, 99.90)]

i = extract_prices("Echo Dot R$ 499 R$ 249", strike_texts=["R$ 499"])
results += [check("riscado = antigo", (i.price, i.old_price), (249.0, 499.0))]

i = extract_prices("Smart TV 50% OFF R$ 1.999")
results += [check("% off explícito", i.discount, 0.5)]

results += [check("letras estilizadas", normalize("𝗦𝗦𝗗 𝗞𝗶𝗻𝗴𝘀𝘁𝗼𝗻 1 TB"), "ssd kingston 1tb")]

spec = parse_alert_command("air fryer até 300 -forno")
results += [check("cmd termos", spec.terms, ["air fryer"]), check("cmd preço", spec.max_price, 300.0),
            check("cmd excluir", spec.excludes, ["forno"])]

spec = parse_alert_command("“rtx 4060” até R$ 2.000 -notebook")
results += [check("cmd aspas", spec.terms, ["rtx 4060"]), check("cmd preço milhar", spec.max_price, 2000.0)]

msg = "Placa de vídeo RTX 4060 8GB\nDe R$ 2.499 por R$ 1.899"
results += [check("alerta bate", alert_matches(spec, normalize(msg), extract_prices(msg)), True)]
msg2 = "Notebook gamer RTX 4060 por R$ 1.899"
results += [check("alerta excluído", alert_matches(spec, normalize(msg2), extract_prices(msg2)), False)]
msg3 = "RTX 4060 por R$ 2.199"
results += [check("alerta caro demais", alert_matches(spec, normalize(msg3), extract_prices(msg3)), False)]

spec = parse_alert_command("ssd 1tb até 350")
msg = "SSD Kingston NV2 1 TB NVMe por R$ 329"
results += [check("1 TB == 1tb", alert_matches(spec, normalize(msg), extract_prices(msg)), True)]

results += [check("palavras quentes", hot_words_found(normalize("BUGOU!! Erro de preço")), ["bugou", "erro de preco"])]
results += [check("ps5 não bate em 'ps55'", alert_matches(parse_alert_command("ps5"), normalize("ps55 x"), extract_prices("")), False)]

# ---- nome do produto e "mesmo produto" (mensagens reais de grupos)
from parsing import extract_title, product_tokens, same_product  # noqa: E402

results += [check("título sob chamada em maiúsculas", extract_title(
    "PREÇÃO NO BUDS CORE\nFone de Ouvido Samsung Galaxy Buds Core\nDe R$ 649 por R$ 153 no Pix\n"
    "Use o Cupom: OPORTUNIDADEML 🎟️\nLoja Oficial Samsung no ML\nhttps://meli.la/1Kw3v1Y"),
    "Fone de Ouvido Samsung Galaxy Buds Core")]
results += [check("título com emoji", extract_title(
    "👉🏼 Polo Masculina Lacoste Slim Fit - Original\nDe: R$487,90 ❌\nPor:  R$176,00 🔥🔥\n"
    "⚠️ Pegar a  Promo: https://meli.la/2y1mbdZ 😎"), "Polo Masculina Lacoste Slim Fit - Original")]
results += [check("link não é título", extract_title("CORREEEE\nDe R$ 189 por R$ 34\nhttps://s.shopee.com.br/5VWp6GGEIW"), None)]
results += [check("'2x' no nome", extract_title(
    "CORRE, 65 CONTO CADA QUASAR\n2x Perfume Boticário Quasar Blue 100ml\nDe R$ 328 por R$ 131"),
    "2x Perfume Boticário Quasar Blue 100ml")]

t = lambda s: product_tokens(s)  # noqa: E731
results += [check("mesmo tênis, tamanhos no título", same_product(
    t("Tênis Nike SB Chron 2 Canvas (36 ao 44)"), t("Tênis Nike SB Chron 2 Canvas")), True)]
results += [check("marcas diferentes", same_product(
    t("Kit com 10 Cuecas Boxer Lupo Algodão"), t("Kit com 10 Cuecas Boxer Algodão Polo Wear")), False)]
results += [check("modelos diferentes", same_product(
    t("Stanley Copo Térmico Stacking Black 2.0 354ml"), t("Stanley Quencher H2.0 FlowState 887ml")), False)]

# ---- alertas: faixa de preço, sinônimos, "ou" e polegadas
def bate(cmd, msg):
    return alert_matches(parse_alert_command(cmd), normalize(msg), extract_prices(msg))


spec = parse_alert_command("tv 32 entre 600 e 900 -suporte")
results += [check("faixa: termos", spec.terms, ["tv", "32"]),
            check("faixa: preços", (spec.min_price, spec.max_price), (600.0, 900.0)),
            check("faixa: excluir", spec.excludes, ["suporte"])]
spec = parse_alert_command("monitor acima de R$ 1.000")
results += [check("acima de", (spec.terms, spec.min_price, spec.max_price), (["monitor"], 1000.0, None))]
spec = parse_alert_command('ps5|"playstation 5" -controle')
results += [check("ou + aspas", spec.terms, ["ps5|playstation 5"])]

tv = "Smart TV TCL 32\" QLED Full HD 32S5K\nDe R$ 1.299 por R$ 749"
results += [check("tv 32 com aspas", bate("tv 32 entre 600 e 900", tv), True),
            check("tv 32 polegadas", bate("tv 32 entre 600 e 900", "Smart TV 32 Polegadas LG por R$ 799"), True),
            check("32' do alerta antigo = 32\"", bate("tv 32' até 800", tv), True),
            check("suporte barato fora da faixa", bate("tv 32 entre 600 e 900",
                  "Suporte Articulado para TV de Até 32 Polegadas por R$ 88,00"), False),
            check("tv 43 não bate em tv 32", bate("tv 32 entre 600 e 900", "Smart TV 43\" por R$ 799"), False),
            check("preço não conta como polegada", bate("tv 32", "Smart TV 43\" por R$ 32,90"), False)]
results += [check("sinônimo airfryer", bate("air fryer até 300", "Fritadeira Airfryer Mondial 4L por R$ 279"), True),
            check("sinônimo televisão", bate("tv 50", "Televisão Samsung 50 pol por R$ 1.999"), True),
            check("ou: playstation 5", bate('ps5|"playstation 5" -controle', "Console PlayStation 5 Slim por R$ 3.299"), True),
            check("ou: excluir controle", bate('ps5|"playstation 5" -controle', "Controle DualSense PS5 por R$ 349"), False),
            check("acima de: barato fora", bate("monitor acima de 1000", "Monitor LG 24 por R$ 599"), False)]

# ---- cupons de loja (mensagens reais)
from parsing import parse_coupon  # noqa: E402


def cupom(t):
    return parse_coupon(t, extract_prices(t).price)


c1 = cupom("🚨 Cupom Mercado Livre\n🏷 15% OFF acima de R$ 59, limite R$ 70 OFF: APROVEITA15\n"
           "🔗 Válido na Lista, clique \"mostrar mais\": https://meli.la/2vt1HUX")
c2 = cupom("Cupom Mercado Livre!\n🎟️ 15% OFF em R$ 59, Limite de R$ 70 OFF - Cupom: APROVEITA15\n🔗 LINK: https://meli.la/2v2rCZA")
c3 = cupom("🔥NOVO CUPOM NO MERCADO LIVRE\n🎟15% OFF em R$ 59, limite R$ 70 OFF: APROVEITA15\native aqui: https://meli.la/1zAHFwb")
results += [check("cupom: código depois de 'OFF:'", c1.codes, ["APROVEITA15"]),
            check("cupom: 15% com teto (não 119%)", (c1.off_pct, c1.cap, c1.min_order), (0.15, 70.0, 59.0)),
            check("cupom: mesma assinatura em 3 grupos", len({c1.signature, c2.signature, c3.signature}), 1)]
c4 = cupom("💥 Amaciante de Roupas Aconchego 7L Ypê\n✅ Resgate o cupom de 20% OFF de Lojas Oficiais e de Frete grátis\n"
           "https://meli.la/abc")
results += [check("produto com 'resgate o cupom' não é cupom de loja", c4, None)]
c5 = cupom("🟡 Cupom  Mercado Livre: Para quem tem Mercado Pago🟡\n\nR$100 OFF em R$300 pagando com Mercado Pago\n\n"
           "☎️ MP1111\n\n📱Insira  o cupom  no Mercado Livre e use:\nhttps://meli.la/2s6HXo2")
results += [check("cupom MP1111", (c5.codes, c5.off_value, c5.min_order), (["MP1111"], 100.0, 300.0))]

# ---- lixo, esgotou, código do produto, valor do cupom
from links import pid_from_url  # noqa: E402
from parsing import is_spam, sold_out_words  # noqa: E402

results += [
    check("lixo: sorteio no topo", is_spam("🎁 SORTEIO de um PS5!\nPara participar entre no canal"), True),
    check("lixo: entre no canal", is_spam("Entre no nosso canal VIP de ofertas\nhttps://t.me/x"), True),
    check("oferta com rodapé de sorteio NÃO é lixo", is_spam(
        "➡️ Air Fryer Philco 6,5L\n✅ R$ 226\n🏷 Cupom: CUPOMEXCLUSIVO\n🛒 https://meli.la/1\n"
        "🎁 Sorteio Play 5 Slim: https://ofertou.ai/s/x"), False),
    check("esgotou: palavra nova", bool(sold_out_words("❌ ESGOTADO ❌\nFone JBL por R$ 99")), True),
    check("'vai esgotar rápido' não é esgotou", bool(sold_out_words("CORRE QUE VAI ESGOTAR RÁPIDO")), False),
    check("pid amazon", pid_from_url("https://www.amazon.com.br/dp/B07ZPLM1R1?tag=x"), "amz:B07ZPLM1R1"),
    check("pid kabum via awin", pid_from_url(
        "https://www.awin1.com/cread.php?awinmid=1&ued=https%3A%2F%2Fwww.kabum.com.br%2Fproduto%2F1078362%2F"),
        "kabum:1078362"),
    check("pid shopee", pid_from_url("https://shopee.com.br/x-i.1602856616.58272423595?a=1"),
          "shopee:1602856616.58272423595"),
    check("meli.la sem código", pid_from_url("https://meli.la/2EYg7H6"), None),
    check("valor do cupom R$100 em R$300", round(c5.score, 2), 0.33),
]

print(f"\n{sum(results)}/{len(results)} passaram")
raise SystemExit(0 if all(results) else 1)
