$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
    Where-Object { $_.CommandLine -like "*$dir*bot.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
