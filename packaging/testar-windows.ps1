[CmdletBinding()]
param([switch] $FabricEula)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$repo = Split-Path $PSScriptRoot
$stage = Join-Path $repo 'distribuicao/CTSM-Windows-Portable'
$tempRoot = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [System.IO.Path]::GetTempPath() }
$smoke = Join-Path $tempRoot 'CTSM USB smoke'
if (Test-Path $smoke) { throw 'O diretório do teste já existe.' }
Copy-Item $stage $smoke -Recurse
$server = Join-Path $smoke 'minecraft-server'
$javaBin = Join-Path $smoke 'runtime/java/bin'

if ($FabricEula) {
    Invoke-WebRequest 'https://meta.fabricmc.net/v2/versions/loader/1.21.1/0.16.14/1.0.3/server/jar' -OutFile "$server/server.jar"
    Set-Content "$server/eula.txt" -Encoding Ascii 'eula=true'
} else {
    $classes = New-Item -ItemType Directory -Path (Join-Path $smoke 'fixture-classes')
    & "$javaBin/javac.exe" -encoding UTF-8 -d $classes.FullName "$repo/tests/PortableFixture.java"
    & "$javaBin/jar.exe" --create --file "$server/server.jar" --main-class PortableFixture -C $classes.FullName .
}
Set-Content "$server/server.properties" -Encoding Ascii @(
    'server-ip=127.0.0.1', 'server-port=39565', 'online-mode=true', 'level-type=minecraft:flat',
    'view-distance=3', 'simulation-distance=3'
)

$bridge = Start-Process "$smoke/CTSM.exe" -ArgumentList ('--check-bridge "{0}"' -f $server) -Wait -PassThru
if ($bridge.ExitCode -ne 0) { throw "Falha na ponte nativa. Código $($bridge.ExitCode)." }

$ui = Start-Process "$smoke/CTSM.exe" -PassThru
try {
    $until = (Get-Date).AddSeconds(40)
    do {
        Start-Sleep -Milliseconds 250
        $ui.Refresh()
        if ($ui.HasExited) { throw "O Tauri encerrou com código $($ui.ExitCode)." }
        $rendered = $ui.MainWindowTitle -eq 'CT Server Manager' -and
            (Test-Path "$smoke/data/bridge-poller.log")
    } until ($rendered -or (Get-Date) -ge $until)
    if (!$rendered) { throw 'A interface Tauri não abriu ou o frontend não acionou o poller Python.' }
} finally {
    if (!$ui.HasExited -and (!$ui.CloseMainWindow() -or !$ui.WaitForExit(10000))) {
        $ui.Kill()
        $ui.WaitForExit()
    }
}

$testArgs = @('-X', 'utf8', "$repo/tests/windows_smoke.py", $server)
if ($FabricEula) { $testArgs += '--fabric' }
& "$smoke/backend/python/python.exe" @testArgs
