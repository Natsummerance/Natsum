$ErrorActionPreference='Stop'
$dst=Join-Path $env:LOCALAPPDATA 'Programs\Natsum'
New-Item -ItemType Directory -Path $dst -Force | Out-Null
Expand-Archive -LiteralPath $env:NATSUM_SETUP_ZIP -DestinationPath $dst -Force
$shell=New-Object -ComObject WScript.Shell
$programs=[Environment]::GetFolderPath('Programs')
$link=$shell.CreateShortcut((Join-Path $programs 'Natsum.lnk'))
$link.TargetPath="$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$link.Arguments='-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + (Join-Path $dst 'Windows.ps1') + '"'
$link.WorkingDirectory=$dst
$link.IconLocation=Join-Path $dst 'Natsum.ico'
$link.Save()
$uninstall=Join-Path $dst 'uninstall.ps1'
@'
$dst=Join-Path $env:LOCALAPPDATA 'Programs\Natsum'
Remove-Item -LiteralPath (Join-Path ([Environment]::GetFolderPath('Programs')) 'Natsum.lnk') -ErrorAction SilentlyContinue
Remove-Item -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Natsum' -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $dst -Recurse -Force
'@ | Set-Content -LiteralPath $uninstall
$key='HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Natsum'
New-Item -Path $key -Force | Out-Null
New-ItemProperty $key DisplayName -Value 'Natsum' -Force | Out-Null
New-ItemProperty $key DisplayVersion -Value '0.1.0' -Force | Out-Null
New-ItemProperty $key UninstallString -Value ('powershell.exe -NoProfile -ExecutionPolicy Bypass -File "'+$uninstall+'"') -Force | Out-Null
