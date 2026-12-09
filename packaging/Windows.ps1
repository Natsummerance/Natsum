$ErrorActionPreference = 'Stop'
try {
    $python = 'python3'
    $linuxDir = (& wsl.exe --exec wslpath -a $PSScriptRoot | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or !$linuxDir) { throw 'Install WSL 2 with a Linux distribution and Python 3.11+ before starting Natsum.' }
    $url = (& wsl.exe --exec $python "$linuxDir/desktop.py" | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $url -notmatch '^http://127\.0\.0\.1:\d+$') { throw 'Natsum startup failed. Check Python 3.11+, WSL 2, and ~/.local/share/Natsum/desktop.log inside Linux.' }
    $edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object {Test-Path $_} | Select-Object -First 1
    if ($edge) { Start-Process $edge -ArgumentList "--app=$url" } else { Start-Process $url }
} catch {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show($_.Exception.Message,'Natsum') | Out-Null
    exit 1
}
