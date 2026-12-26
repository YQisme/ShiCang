param(
    [string]$NsisCompiler,
    [string]$DbBrowserMsi = (Join-Path $env:USERPROFILE "Downloads\DB.Browser.for.SQLite-v3.13.1-win64.msi"),
    [ValidatePattern('^[0-9]+\.[0-9]+\.[0-9]+$')]
    [string]$Version,
    [switch]$PortableOnly
)

$ErrorActionPreference = "Stop"
$project = $PSScriptRoot
$appDir = Join-Path $project "dist\Shicang"
$outputDir = Join-Path $project "dist"
$packagingDeps = Join-Path $project "build\packaging-deps"
$readerDeps = Join-Path $project "build\reader-deps"
$previousPythonPath = $env:PYTHONPATH
Push-Location $project
try {
    if (-not $PortableOnly) {
        $DbBrowserMsi = (Resolve-Path -LiteralPath $DbBrowserMsi).Path
        if ((Get-FileHash -LiteralPath $DbBrowserMsi).Hash -ne "D023D54B3A5DB10C7E896089BB3DBE6E7F4BC4EAA9BBECB34CA414BE5970F688") {
            throw "Unexpected DB Browser MSI. Use the verified 3.13.1 win64 installer."
        }
    }
    npm run build --prefix (Join-Path $project "frontend")
    if ($LASTEXITCODE -ne 0) { throw "Frontend build failed ($LASTEXITCODE). Run npm install --prefix frontend first." }
    $dependencyPaths = @($packagingDeps, $readerDeps) | Where-Object { Test-Path -LiteralPath $_ }
    $env:PYTHONPATH = (@($dependencyPaths; $previousPythonPath) | Where-Object { $_ }) -join ";"
    $pythonArgs = @("-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
        "--name", "Shicang", "--icon", (Join-Path $project "assets\logo.ico"),
        "--add-data", ((Join-Path $project "assets\logo.ico") + ":assets"),
        "--add-data", ((Join-Path $project "assets\reader.ico") + ":assets"),
        "--add-data", ((Join-Path $project "assets\logo-48.png") + ":assets"),
        "--add-data", ((Join-Path $project "build\web-ui") + ":web-ui"),
        "--hidden-import", "comtypes.gen",
        "--hidden-import", "webview.platforms.winforms", "--hidden-import", "webview.platforms.edgechromium",
        "--exclude-module", "PySide6", "--exclude-module", "PyQt6", "--exclude-module", "PyQt5",
        "--exclude-module", "shiboken6", "--exclude-module", "numpy",
        "--distpath", $outputDir, "--workpath", (Join-Path $project "build\pyinstaller"),
        "--specpath", (Join-Path $project "build"), "app.py")
    if (-not $Version) {
        $Version = python -c "from updates import VERSION; print(VERSION)"
        if ($LASTEXITCODE -ne 0) { throw "Cannot determine default version." }
    }
    if ($Version) {
        $versionDir = Join-Path $project "build\version"
        New-Item -ItemType Directory -Force -Path $versionDir | Out-Null
        Set-Content -LiteralPath (Join-Path $versionDir "shicang_build_version.py") -Value "VERSION = '$Version'" -Encoding Ascii
        $pythonArgs += @("--paths", $versionDir)
        Write-Host "Building Shicang $Version"
    }
    python @pythonArgs
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed ($LASTEXITCODE)." }
    python (Join-Path $project "fix_runtime_dlls.py") (Join-Path $appDir "_internal")
    if ($LASTEXITCODE -ne 0) { throw "OpenSSL runtime verification failed ($LASTEXITCODE)." }
    Copy-Item -LiteralPath (Join-Path $project "README.md") -Destination $appDir
    $assetsDir = Join-Path $appDir "assets"
    New-Item -ItemType Directory -Force -Path $assetsDir | Out-Null
    Copy-Item -LiteralPath (Join-Path $project "assets\logo.png") -Destination $assetsDir

    if (-not $PortableOnly) {
        if (-not $NsisCompiler) {
            $compiler = Get-Command makensis.exe -ErrorAction SilentlyContinue
            if ($compiler) {
                $NsisCompiler = $compiler.Source
            } else {
                $localNsis = Join-Path $project "build\nsis"
                if (Test-Path -LiteralPath $localNsis) {
                    $NsisCompiler = Get-ChildItem -LiteralPath $localNsis -Filter makensis.exe -File -Recurse |
                        Select-Object -First 1 -ExpandProperty FullName
                }
            }
        }
        if ($NsisCompiler) {
            & $NsisCompiler /INPUTCHARSET UTF8 "/DSETUP_NAME=Shicang-Setup-$Version.exe" "/DDB_BROWSER_MSI=$DbBrowserMsi" "/DAPP_DIR=$appDir" "/DOUTPUT_DIR=$outputDir" (Join-Path $project "installer.nsi")
            if ($LASTEXITCODE -ne 0) { throw "NSIS build failed ($LASTEXITCODE)." }
            $installer = Join-Path $outputDir "Shicang-Setup-$Version.exe"
            $digest = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
            Set-Content -LiteralPath "$installer.sha256" -Value $digest -Encoding Ascii
            $legacyInstaller = Join-Path $outputDir "Shicang-Setup.exe"
            Copy-Item -LiteralPath $installer -Destination $legacyInstaller -Force
            Copy-Item -LiteralPath "$installer.sha256" -Destination "$legacyInstaller.sha256" -Force
            Write-Host $installer
            Write-Host "$installer.sha256"
            return
        }
        Write-Warning "NSIS not found. Creating the portable distribution instead."
    }
    $archive = Join-Path $outputDir "Shicang-Portable.zip"
    Compress-Archive -LiteralPath $appDir -DestinationPath $archive -CompressionLevel Optimal -Force
    Write-Host $archive
} finally {
    if ($versionDir) {
        Remove-Item -LiteralPath (Join-Path $versionDir "shicang_build_version.py") -ErrorAction SilentlyContinue
    }
    $env:PYTHONPATH = $previousPythonPath
    Pop-Location
}
