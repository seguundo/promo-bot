# Instala e liga o PromoBot neste computador Windows.
# Uso: powershell -ExecutionPolicy Bypass -File instalar_windows.ps1
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $dir

function Ask-Secret($label) {
    $s = Read-Host $label -AsSecureString
    $p = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringAuto($p).Trim() }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($p) }
}

function Find-Python {
    $candidates = @(
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe"
    )
    foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        try {
            $exe = & py -3 -c "import sys; print(sys.executable)"
            if ($LASTEXITCODE -eq 0 -and $exe) { return "$exe".Trim() }
        } catch { }
    }
    return $null
}

function Stop-Bot {
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
        Where-Object { $_.CommandLine -like "*$dir*bot.py*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
}

Write-Host ""
Write-Host "=== Instalador do PromoBot (Windows) ===" -ForegroundColor Cyan

# 1) Python
$python = Find-Python
if (-not $python) {
    Write-Host ""
    Write-Host "O Python (gratuito, python.org) não está instalado." -ForegroundColor Yellow
    if ((Read-Host "Instalar o Python 3.12 agora pelo winget, só para o seu usuário? (S/n)") -match '^[nN]') {
        throw "Instale o Python 3.12 em https://www.python.org/downloads/ e rode este instalador de novo."
    }
    winget install -e --id Python.Python.3.12 --scope user
    $python = Find-Python
    if (-not $python) { throw "Python instalado, mas não encontrado. Feche e rode este instalador de novo." }
}
Write-Host "Python: $python"

# 2) Ambiente e dependências
if (-not (Test-Path "$dir\.venv\Scripts\python.exe")) {
    Write-Host "Criando ambiente Python..." -ForegroundColor Yellow
    & $python -m venv "$dir\.venv"
}
$vpy = "$dir\.venv\Scripts\python.exe"
$vpyw = "$dir\.venv\Scripts\pythonw.exe"
Write-Host "Instalando bibliotecas (1 a 2 minutos)..." -ForegroundColor Yellow
& $vpy -m pip install --disable-pip-version-check -q -r "$dir\requirements.txt"
if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar as bibliotecas" }

Write-Host "Testando a leitura de preços..." -ForegroundColor Yellow
& $vpy "$dir\test_parsing.py"

# 3) Credenciais
$envFile = "$dir\.env"
$configured = (Test-Path $envFile) -and ((Get-Content $envFile -Raw) -match '(?m)^BOT_TOKEN=.+')
if (-not $configured -or (Read-Host "Já existe configuração. Trocar as credenciais? (s/N)") -match '^[sS]') {
    Write-Host ""
    Write-Host "Credenciais (o que você digitar como segredo não aparece na tela, é normal):" -ForegroundColor Cyan
    $apiId    = (Read-Host "   api_id (número, do my.telegram.org)").Trim()
    $apiHash  = Ask-Secret "   api_hash (do my.telegram.org)"
    $botToken = Ask-Secret "   token do bot (do @BotFather)"
    $text = @"
API_ID=$apiId
API_HASH=$apiHash
BOT_TOKEN=$botToken
SESSION_NAME=conta
ONLY_CHATS=
IGNORE_CHATS=
DEDUP_HOURS=12
GEMINI_API_KEY=
GEMINI_MODEL=
ANTHROPIC_API_KEY=
AI_MODEL=claude-haiku-5-5
AI_JUDGE_DEALS=0
AI_PREFILTER_DISCOUNT=30
"@
    [IO.File]::WriteAllText($envFile, ($text -replace "`r", ""), (New-Object Text.UTF8Encoding $false))
    $apiHash = $null; $botToken = $null; $text = $null
    Remove-Item "$dir\conta.session" -ErrorAction SilentlyContinue
}

# 4) Login da conta
if (-not (Test-Path "$dir\conta.session")) {
    Write-Host ""
    Write-Host "Login da sua conta do Telegram:" -ForegroundColor Cyan
    Write-Host "   digite seu telefone com +55 (ex.: +5511999998888), depois o código que chegar no app do Telegram"
    Write-Host "   e, se tiver, sua senha de verificação em duas etapas."
    & $vpy "$dir\login.py"
    if ($LASTEXITCODE -ne 0) { throw "O login não foi concluído. Rode o instalador de novo." }
}

Write-Host ""
Write-Host "ANTES DE CONTINUAR: abra o seu bot no Telegram e mande /start para ele." -ForegroundColor Magenta
Read-Host "Depois de mandar /start, aperte Enter aqui"

# 5) Iniciar com o Windows
$startup = [Environment]::GetFolderPath('Startup')
$lnk = Join-Path $startup "PromoBot.lnk"
if ((Read-Host "Ligar o PromoBot automaticamente sempre que você entrar no Windows? (S/n)") -notmatch '^[nN]') {
    $sh = New-Object -ComObject WScript.Shell
    $s = $sh.CreateShortcut($lnk)
    $s.TargetPath = $vpyw
    $s.Arguments = "`"$dir\bot.py`""
    $s.WorkingDirectory = $dir
    $s.Save()
    Write-Host "Atalho criado na inicialização do Windows."
}

# 6) Ligar agora (em segundo plano, sem janela)
Stop-Bot
Start-Process -FilePath $vpyw -ArgumentList "`"$dir\bot.py`"" -WorkingDirectory $dir
Write-Host "Ligando..." -ForegroundColor Yellow
Start-Sleep -Seconds 12
if (Test-Path "$dir\promobot.log") { Get-Content "$dir\promobot.log" -Tail 8 }

Write-Host ""
Write-Host "Pronto! Você deve ter recebido 'PromoBot online' no seu bot. Mande /ajuda para ver os comandos." -ForegroundColor Green
Write-Host "Para parar: parar.bat   |   Para ligar de novo: iniciar.bat"
