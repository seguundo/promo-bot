# Instalador do PromoBot: envia o bot para o servidor Oracle, configura e liga.
# Uso: powershell -ExecutionPolicy Bypass -File deploy.ps1
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

function Ask-Secret($label) {
    $s = Read-Host $label -AsSecureString
    $p = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringAuto($p).Trim() }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($p) }
}

function Run-Remote([string]$cmd, [switch]$Interactive) {
    $sshArgs = @('-i', $script:key, '-o', 'StrictHostKeyChecking=accept-new')
    if ($Interactive) { $sshArgs += '-t' }
    & ssh @sshArgs $script:target $cmd
    if ($LASTEXITCODE -ne 0) { throw "Falhou no servidor: $cmd" }
}

Write-Host ""
Write-Host "=== Instalador do PromoBot ===" -ForegroundColor Cyan
Write-Host ""

$ip = (Read-Host "1) IP público do servidor Oracle (ex.: 129.151.10.20)").Trim()
$key = (Read-Host "2) Caminho da chave .key baixada da Oracle (pode arrastar o arquivo para esta janela)").Trim().Trim('"').Trim("'")
if (-not (Test-Path $key)) { throw "Não achei a chave em: $key" }

# O SSH recusa chaves com permissão "aberta demais" no Windows
icacls $key /inheritance:r /grant:r "$($env:USERNAME):R" | Out-Null
$script:key = $key
$script:target = "ubuntu@$ip"

Write-Host ""
Write-Host "Testando conexão com o servidor..." -ForegroundColor Yellow
Run-Remote "echo conectado; mkdir -p ~/promobot"

Write-Host "Enviando arquivos..." -ForegroundColor Yellow
$files = 'bot.py','parsing.py','ai.py','storage.py','search.py','links.py','calibrate.py','persona.py','login.py',
         'install.sh','requirements.txt','test_parsing.py','.env.example','README.md','avatar.jpg' |
    ForEach-Object { Join-Path $here $_ }
& scp -i $key -o StrictHostKeyChecking=accept-new @files "$($script:target):~/promobot/"
if ($LASTEXITCODE -ne 0) { throw "Falha ao enviar os arquivos" }
Run-Remote "cd ~/promobot && sed -i 's/\r$//' *.sh *.py .env.example requirements.txt"

$hasEnv = $false
& ssh -i $key $script:target "test -s ~/promobot/.env && grep -q '^BOT_TOKEN=.\+' ~/promobot/.env"
if ($LASTEXITCODE -eq 0) { $hasEnv = $true }

Write-Host "Instalando (leva uns 3 a 5 minutos na primeira vez)..." -ForegroundColor Yellow
Run-Remote "cd ~/promobot && bash install.sh" -Interactive

if ($hasEnv -and ((Read-Host "Já existe configuração no servidor. Manter? (S/n)") -notmatch '^[nN]')) {
    Write-Host "Mantendo a configuração atual."
} else {
    Write-Host ""
    Write-Host "Agora as credenciais (o que você digitar não aparece na tela, é normal):" -ForegroundColor Cyan
    $apiId    = (Read-Host "   api_id (número, do my.telegram.org)").Trim()
    $apiHash  = Ask-Secret "   api_hash (do my.telegram.org)"
    $botToken = Ask-Secret "   token do bot (do @BotFather)"
    $gemini   = Ask-Secret "   chave da IA grátis do Gemini (opcional, Enter para pular)"
    $anth     = ""

    $envText = @"
API_ID=$apiId
API_HASH=$apiHash
BOT_TOKEN=$botToken
SESSION_NAME=conta
ONLY_CHATS=
IGNORE_CHATS=
DEDUP_HOURS=12
GEMINI_API_KEY=$gemini
GEMINI_MODEL=
ANTHROPIC_API_KEY=$anth
AI_MODEL=claude-haiku-5-5
AI_JUDGE_DEALS=0
AI_PREFILTER_DISCOUNT=30
"@
    $envText | & ssh -i $key $script:target "tr -d '\r' > ~/promobot/.env && chmod 600 ~/promobot/.env"
    if ($LASTEXITCODE -ne 0) { throw "Falha ao salvar a configuração" }
    $apiHash = $null; $botToken = $null; $anth = $null; $gemini = $null; $envText = $null
}

& ssh -i $key $script:target "test -f ~/promobot/conta.session"
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "Login da sua conta do Telegram:" -ForegroundColor Cyan
    Write-Host "   digite seu telefone com +55 (ex.: +5511999998888), depois o código que chegar no app do Telegram"
    Write-Host "   e, se tiver, sua senha de verificação em duas etapas."
    Run-Remote "cd ~/promobot && .venv/bin/python login.py" -Interactive
}

Write-Host ""
Write-Host "ANTES DE CONTINUAR: abra o seu bot no Telegram e mande /start para ele." -ForegroundColor Magenta
Read-Host "Depois de mandar /start, aperte Enter aqui"

Run-Remote "sudo systemctl restart promobot && sleep 8 && systemctl is-active promobot && journalctl -u promobot -n 15 --no-pager"

Write-Host ""
Write-Host "Pronto! Você deve ter recebido 'PromoBot online' no seu bot. Mande /ajuda para ver os comandos." -ForegroundColor Green
