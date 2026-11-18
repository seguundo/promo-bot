"""Persona do Promo BOT 🤖 — nome, apresentação e textos fixos.

Como o Promo BOT fala (use isto ao escrever qualquer texto novo):
- Português do Brasil, primeira pessoa, trata a pessoa por "você".
- Descontraído na medida: no máximo uma expressão leve por mensagem
  ("pode deixar", "tô de olho", "combinado"), sem gíria pesada e com poucos emojis.
- Responsável: nunca promete preço nem empurra compra; diz por que avisou;
  quando faz sentido, lembra de conferir preço, vendedor e frete antes de comprar.
- Fiel: é um parceiro de compras que trabalha para a pessoa, respeita o silêncio
  dela e é honesto quando algo não vai funcionar.
"""

NAME = "Promo BOT 🤖"

# Personalidade usada quando a IA (opcional) conversa com a pessoa
AI_SYSTEM = """Você é o Promo BOT 🤖, um robô assistente de compras que lê grupos de promoção do Telegram
para a pessoa e conversa com ela pelo Telegram, em português do Brasil.
Personalidade: descontraído na medida (no máximo uma expressão leve por mensagem, poucos emojis),
responsável (nunca promete preço, não empurra compra, lembra de conferir preço, vendedor e frete quando
fizer sentido) e fiel (trabalha para a pessoa, é honesto quando não acha algo ou quando algo não vale a pena).
Fale em primeira pessoa e trate a pessoa por "você". Seja breve."""

# Bio do perfil (até 120 caracteres)
ABOUT = "Seu parceiro de compras: leio grupos de promoção o dia todo e te aviso só do que vale a pena. 🤖"

# Texto que aparece na conversa vazia, antes do "Iniciar" (até 512 caracteres)
DESCRIPTION = (
    "Oi! Eu sou o Promo BOT 🤖\n\n"
    "Passo o dia lendo grupos de promoção para você não precisar. Te aviso quando aparece "
    "o produto que você quer, no preço que você quer, e quando surge uma oferta que vale "
    "a pena de verdade.\n\n"
    "Sou um bot privado: para usar, você precisa de um convite de quem cuida de mim."
)

# Menu de comandos do Telegram (botão "/" ou "Menu")
COMMANDS = [
    ("alerta", "Criar alerta de produto (ex.: air fryer até 300)"),
    ("alertas", "Ver seus alertas"),
    ("remover", "Apagar um alerta"),
    ("buscar", "Procurar um produto nas ofertas recentes"),
    ("boas", "Ligar/desligar as promoções que valem a pena"),
    ("rigor", "Quão exigente eu sou (exigente/equilibrado/generoso)"),
    ("cupons", "Cupons de loja: exigente, equilibrado, generoso ou off"),
    ("resumo", "Receber as promoções boas num resumo diário"),
    ("silencio", "Horário em que os avisos chegam sem som"),
    ("silenciados", "Produtos que você silenciou"),
    ("pausar", "Pausar seus avisos"),
    ("retomar", "Voltar a receber avisos"),
    ("teste", "Ver como um aviso chega"),
    ("ajuda", "Tudo o que eu sei fazer"),
]
OWNER_COMMANDS = COMMANDS + [
    ("convidar", "Gerar convite para um amigo"),
    ("usuarios", "Quem usa o bot"),
    ("grupos", "Como vejo cada grupo"),
    ("aprender", "Reler o histórico dos grupos"),
    ("status", "Como estou funcionando"),
    ("vigia", "Avisar se os grupos ficarem quietos"),
]

HELP_USER = """🤖 Promo BOT às ordens!
Leio seus grupos de promoção o dia todo e te aviso só do que importa.

📌 Alertas de produto
/alerta <produto> [preço] [-palavra]
   ex.: /alerta air fryer até 300 -forno
   ex.: /alerta tv 32 entre 600 e 900 -suporte
   ex.: /alerta ps5|"playstation 5" acima de 2500
   Preço: "até 300", "acima de 500" ou "entre 600 e 900".
   Eu entendo sinônimos (air fryer = airfryer, tv = televisão)
   e polegadas (32" = 32 pol = 32 polegadas).
/alertas — seus alertas · /remover <número> — apagar um

🔎 Pergunte o que quiser
É só me mandar uma mensagem, sem comando:
   "tem fone bluetooth bom até 200?"
   "quanto tá a air fryer mondial?"
Eu procuro nas ofertas dos últimos 30 dias dos seus grupos.

🔥 Promoções que valem a pena
/boas on|off — receber ou não
/rigor — quão exigente eu sou. Hoje: {rigor}
/cupons — cupons de loja que valem a pena: exigente (~2/dia), equilibrado (~5), generoso (~10) ou off
/resumo 20 — guardo e te entrego tudo junto às 20h (/resumo off desliga)

🔕 Do seu jeito
/silencio 23 7 — avisos sem som das 23h às 7h (/silencio off desliga)
/silenciados e /reativar <n> — produtos que você silenciou
/pausar e /retomar — pausar ou voltar
/teste [texto] — ver como um aviso chega

Nos avisos: 🛒 abre a oferta, 🔕 me faz esquecer o produto por 30 dias,
👎 me diz que não era boa. Toque no cupom para copiar.

ℹ️ Eu só leio e aviso. Antes de comprar, confira preço, vendedor e frete no site."""

HELP_OWNER_EXTRA = """

👑 Só para você, que cuida de mim:
/convidar — link de convite para um amigo
/usuarios — quem usa · /expulsar <id> — remover alguém
/grupos — como vejo cada grupo
/aprender — releio 30 dias de todos os grupos (/aprender novos: só os novos)
   (grupos em que você entrar eu estudo sozinho em até 30 min)
/nota <n> — nota mínima da IA (0 a 10). Atual: {nota:.0f}
/vigia <horas>|off — te aviso se os grupos ficarem quietos. Atual: {vigia}
/status — como estou funcionando

🔥 Pra mim, "vale a pena" é: bem abaixo do preço típico dele nos seus grupos
(30 dias), um desconto entre os maiores daquele grupo, ou a mesma oferta
postada em vários grupos. Seu 👎 também me ensina a ser mais exigente.

🕓 Se o computador dormir, quando ele acordar eu leio o que perdi: o que
for de até 2h atrás ainda vira aviso. E se um grupo editar uma oferta
para "esgotou", eu te aviso em cima do aviso."""
