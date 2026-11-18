# Promo BOT 🤖

Bot de Telegram que **lê os grupos e canais de promoção em que a sua conta está** e te avisa, por um bot seu, só do que importa:

- 🔔 **Alertas de produto:** `/alerta air fryer até 300`, `/alerta tv 32 entre 600 e 900 -suporte`.
- 🔥 **"Vale a pena":** o produto está bem abaixo do **preço típico** dele nos seus grupos (histórico de 30 dias), tem um desconto entre os maiores daquele grupo, ou a **mesma oferta foi postada em vários grupos**.
- 🎟️ **Cupons de loja que valem a pena** ("R$100 OFF em R$300", código MP1111), sem repetir o mesmo cupom de vários grupos.
- 🔎 **Busca em linguagem natural:** mande "tem fone bluetooth bom até 200?" e ele procura nas ofertas dos últimos 30 dias.
- 🕓 **Recupera o que perdeu:** se o computador dormir, quando acordar ele lê o que os grupos postaram. O que for de até 2h atrás ainda vira aviso.
- ⚠️ **"Esgotou":** se o grupo editar a oferta para esgotado ou encerrado, ele avisa em cima do aviso que mandou.
- 👥 **Amigos** usam o mesmo bot por convite, cada um com os próprios alertas.
- 🤖 **IA opcional e grátis** com o Gemini (Google): conversa nas buscas e pode dar nota às ofertas.

Tudo roda no seu computador, de graça. O bot **só lê** os grupos e nunca posta neles.

---

## Instalação no Windows

1. **Chaves da sua conta:** entre em <https://my.telegram.org>, depois em *API development tools*, e crie um app (nome e descrição quaisquer). Anote o **api_id** e o **api_hash**.
2. **Seu bot de avisos:** no Telegram, fale com **@BotFather**, mande `/newbot` e anote o **token**.
3. Baixe este projeto (botão verde **Code → Download ZIP**), descompacte e dê dois cliques em **`INSTALAR.bat`**.
   O instalador instala o Python se precisar, pede as chaves, faz o login da sua conta (telefone e código do Telegram), liga o bot e, se você quiser, faz ele iniciar junto com o Windows.
4. Abra o seu bot no Telegram e mande **/start**.

Para controlar: `parar.bat` desliga, `iniciar.bat` liga, e `promobot.log` mostra o que ele está fazendo.

> O bot só funciona com o computador ligado. Em **Configurações → Sistema → Energia**, ajuste "Suspender o dispositivo após" para quando você não estiver usando. Se ele dormir mesmo assim, o bot recupera o que perdeu quando o computador acordar.

## IA grátis (opcional)

1. Crie uma chave em <https://aistudio.google.com/apikey>. É grátis, com limite diário.
2. Abra o arquivo `.env` no Bloco de Notas e preencha a linha `GEMINI_API_KEY=` com a chave.
3. Reinicie o bot (`parar.bat` e depois `iniciar.bat`).

O bot escolhe sozinho o modelo grátis mais novo e não passa de 150 pedidos por dia (`AI_MAX_PER_DAY`). Se a cota do Google acabar, a IA pausa por algumas horas e o resto continua normal. Também funciona com o Claude, usando `ANTHROPIC_API_KEY`, que é pago por uso.

## Comandos

| Comando | O que faz |
|---|---|
| `/alerta <produto> [preço] [-palavra]` | alerta de produto. Preço: `até 300`, `acima de 500`, `entre 600 e 900`. Alternativas: `ps5\|"playstation 5"` |
| `/alertas`, `/remover <n>` | ver e apagar alertas |
| *(mensagem sem comando)* ou `/buscar ...` | busca nas ofertas dos últimos 30 dias |
| `/boas on\|off` | promoções que valem a pena |
| `/rigor exigente\|equilibrado\|generoso` | ~7, ~15 ou ~30 avisos de "vale a pena" por dia |
| `/cupons exigente\|equilibrado\|generoso\|off` | ~2, ~5 ou ~10 cupons por dia |
| `/resumo 20` / `/resumo off` | junta as "vale a pena" num resumo diário às 20h |
| `/silencio 23 7` / `/silencio off` | avisos sem som nesse horário |
| `/silenciados`, `/reativar <n>` | produtos silenciados pelo botão 🔕 |
| `/pausar`, `/retomar` | pausar ou voltar |
| `/teste [texto]` | mostra como um aviso chega |
| **Só o dono:** `/convidar`, `/usuarios`, `/expulsar <id>` | amigos usando o bot |
| **Só o dono:** `/grupos`, `/aprender`, `/vigia`, `/status`, `/nota` | grupos, reestudar o histórico, vigia de conexão, status, nota mínima da IA |

Nos avisos: **🛒 Abrir oferta**, **📢 Ver no grupo**, **🔕 Silenciar produto** (30 dias) e **👎 Não era boa**. Toque no cupom para copiar.

## Como ele decide o que "vale a pena"

- **Histórico:** ao ligar, e sempre que você entra num grupo, ele lê os últimos 30 dias de cada grupo e guarda o preço de cada produto.
- **Mesmo produto:** reconhecido pelo **código do anúncio no link** (Amazon, Shopee, KaBuM, Terabyte, Pichau, Magalu), abrindo links curtos como amzn.to e s.shopee.com.br. Quando não há código, ele compara pelo nome, e números diferentes (28L × 20L, kit × avulso) separam os produtos.
- **Produto conhecido:** avisa quando o preço está bem abaixo do **preço típico (mediana)**, e não do mínimo. Assim, um anúncio lido errado no histórico não engana a conta.
- **Produto novo:** avisa quando o desconto anunciado está entre os maiores daquele grupo. Grupos que sempre anunciam "70% OFF" não lotam o seu celular.
- **Repostagem:** a mesma oferta em vários grupos diferentes nas últimas 24h é sinal de oferta quente.
- **Calibração automática:** uma vez por dia, e quando entra grupo novo, ele recalcula as regras para manter a quantidade de avisos de cada nível (`calibrate.py`).
- **Filtros:** posts de sorteio, indicação e "entre no canal" são ignorados, assim como grupos de conversa, onde quase nada tem preço, e preços em linhas de cupom ("Resgate R$50 aqui").

## Persona

O nome, o jeito de falar, a bio, a descrição e o menu ficam em `persona.py`, e a foto em `avatar.jpg`. Reinicie o bot depois de mudar: ele atualiza o perfil no Telegram sozinho.

## Segurança

- **O arquivo `conta.session` dá acesso total à sua conta do Telegram.** Não compartilhe esse arquivo nem o `.env`. Os dois já ficam fora do Git (`.gitignore`). Se vazarem, encerre a sessão em *Telegram → Configurações → Dispositivos*.
- Nunca rode duas cópias do bot com a mesma sessão. O próprio bot impede isso no mesmo computador.
- Use com moderação: o bot só lê os grupos em que você já está e não entra em grupos sozinho.

## Arquivos

| Arquivo | O que faz |
|---|---|
| `bot.py` | programa principal: leitura dos grupos, decisões, avisos e comandos |
| `parsing.py` | entende preços, descontos, cupons, títulos, sinônimos, lixo e "esgotou" |
| `links.py` | código do produto a partir do link |
| `search.py` | busca em linguagem natural |
| `calibrate.py` | calibração automática dos níveis |
| `ai.py` | IA opcional (Gemini grátis ou Claude) |
| `persona.py` | personalidade, textos e menu do Promo BOT |
| `storage.py` | banco SQLite (`promobot.db`) |
| `login.py` | login da sua conta |
| `INSTALAR.bat`, `instalar_windows.ps1`, `iniciar.bat`, `parar.bat` | instalar, ligar e desligar no Windows |
| `install.sh`, `deploy.ps1` | instalação num servidor Linux |
| `test_parsing.py` | testes (`python test_parsing.py`) |

Licença: MIT.
