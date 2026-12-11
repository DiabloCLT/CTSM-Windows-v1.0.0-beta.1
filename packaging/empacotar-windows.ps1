[CmdletBinding()]
param(
    [string] $WebView2CabUrl
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$repo = Split-Path $PSScriptRoot
$stage = Join-Path $repo 'distribuicao/CTSM-Windows-Portable'
if (Test-Path $stage) { throw "Já existe uma distribuição em $stage. Mova-a antes de empacotar novamente." }

function Get-ReleaseFile($url, $file, $sha256) {
    Invoke-WebRequest -Uri $url -OutFile $file
    if ($sha256 -and (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $sha256) {
        throw "SHA-256 incompatível em $file."
    }
}

$pythonVersion = '3.13.17'
$playitRelease = 'https://github.com/playit-cloud/playit-agent/releases/download/v2.1.0'
$pythonHome = Join-Path $stage 'backend/python'
$buildTemp = Join-Path ([System.IO.Path]::GetTempPath()) ('ctsm-build-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $buildTemp, $pythonHome, "$stage/runtime/java", "$stage/playit", "$stage/minecraft-server"
try {
    Copy-Item "$repo/desktop/src-tauri/target/x86_64-pc-windows-msvc/release/ct-server-manager.exe" "$stage/CTSM.exe"
    Copy-Item "$repo/ctsm" "$stage/backend/ctsm" -Recurse
    Get-ChildItem "$stage/backend/ctsm" -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse
    Copy-Item "$repo/WINDOWS.md" "$stage/LEIA-ME.md"
    Copy-Item "$env:JAVA_HOME/*" "$stage/runtime/java" -Recurse

    $pythonZip = Join-Path $buildTemp 'python.zip'
    $pythonHash = '9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38'
    Get-ReleaseFile "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-embed-amd64.zip" $pythonZip $pythonHash
    Expand-Archive -LiteralPath $pythonZip -DestinationPath $pythonHome
    Set-Content "$pythonHome/python313._pth" -Encoding Ascii -Value @('python313.zip', '.', '..', 'Lib/site-packages')
    python -m pip install --disable-pip-version-check --no-compile --only-binary=:all: --target "$pythonHome/Lib/site-packages" -r "$PSScriptRoot/requirements-windows.txt"

    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
    $vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    $crt = Get-ChildItem "$vs/VC/Redist/MSVC" -Directory |
        Sort-Object {
    if ($_.Name -match '^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?') {
        [version]::new(
            [int]$Matches[1],
            [int]$(if ($Matches[2]) { $Matches[2] } else { 0 }),
            [int]$(if ($Matches[3]) { $Matches[3] } else { 0 })
        )
    } else {
        [version]'0.0.0'
    }
} -Descending
        ForEach-Object { Join-Path $_.FullName 'x64/Microsoft.VC143.CRT' } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Container } |
        Select-Object -First 1
    if (!$crt) { throw 'CRT x64 redistribuível do Visual Studio ausente.' }
    # Somente os DLLs redistribuíveis, no diretório dos consumidores.
    Copy-Item "$crt/*.dll" $pythonHome -Force
    Copy-Item "$crt/*.dll" $stage

    $daemonHash = '0d41b44091894fa9f4648264bf6a5dd3e11d17ba2ebcb9ebf7f5f5e0d7613fd6'
    $cliHash = 'a39ce69272301b6a5b69b5e0d1bab0cf9348918864e8bd28f87352103908b47b'
    Get-ReleaseFile "$playitRelease/playitd-windows-x86_64-signed.exe" "$stage/playit/playitd.exe" $daemonHash
    Get-ReleaseFile "$playitRelease/playit-windows-x86_64-signed.exe" "$stage/playit/playit-cli.exe" $cliHash
    Get-ReleaseFile 'https://raw.githubusercontent.com/playit-cloud/playit-agent/v2.1.0/LICENSE.txt' "$stage/playit/LICENSE.txt"
    Set-Content "$stage/minecraft-server/LEIA-ME.txt" -Encoding utf8 'Copie para esta pasta os arquivos da sua instalação Fabric, incluindo server.jar.'

    if ($WebView2CabUrl) {
        $url = [uri] $WebView2CabUrl
        if ($url.Scheme -ne 'https' -or $url.Host -notmatch '\.(microsoft\.com|windowsupdate\.com)$' -or
            $url.AbsolutePath -notmatch 'FixedVersionRuntime\..*\.x64\.cab$') {
            throw 'Use o link oficial HTTPS do CAB WebView2 Fixed Version x64.'
        }
        $cab = Join-Path $buildTemp 'webview2.cab'
        $expanded = Join-Path $buildTemp 'webview2'
        New-Item -ItemType Directory -Path $expanded
        Get-ReleaseFile $url.AbsoluteUri $cab
        expand.exe $cab '-F:*' $expanded
        $browser = Get-ChildItem $expanded -Filter msedgewebview2.exe -Recurse | Select-Object -First 1
        if (!$browser) { throw 'O CAB não contém msedgewebview2.exe.' }
        Copy-Item $browser.Directory.FullName "$stage/runtime/webview2" -Recurse
    }
} finally {
    Remove-Item -LiteralPath $buildTemp -Recurse -Force
}
