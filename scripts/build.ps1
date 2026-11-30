<#
.SYNOPSIS
  Build Jarvis.exe (PyInstaller, onedir) and the installer JarvisSetup-<version>.exe (Inno Setup) in one go.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\build.ps1
  powershell -ExecutionPolicy Bypass -File scripts\build.ps1 -SkipTests

.NOTES
  Needs: Python 3.13 with requirements.txt + pyinstaller, and Inno Setup 6 (winget install JRSoftware.InnoSetup).
  Optional code signing: set JARVIS_SIGN_CERT to a .pfx file (and JARVIS_SIGN_PASSWORD), with signtool.exe from the
  Windows SDK on PATH (or JARVIS_SIGNTOOL). Without a certificate the build is unsigned: Windows SmartScreen then
  says "Windows protected your PC" and users click "More info" > "Run anyway".
  Output: packaging\dist\Jarvis\ (the app) and dist\JarvisSetup-<version>.exe (the installer).
#>
param(
    [switch]$SkipTests,
    [switch]$SkipVoiceCache,
    [string]$BasePython = "python"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

# A clean virtualenv with only requirements.txt: otherwise PyInstaller follows optional imports into whatever
# else is installed globally (nltk, langchain, ...) and the bundle grows or the build crashes.
$Venv = Join-Path $Root "packaging\build\venv"
$Python = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Step "Creating the build environment (packaging\build\venv)"
    & $BasePython -m venv $Venv
    & $Python -m pip install --quiet --upgrade pip
}
Step "Updating the build environment"
& $Python -m pip install --quiet -r requirements.txt pyinstaller pytest
if ($LASTEXITCODE -ne 0) { throw "pip install failed." }
# openWakeWord downloads its ONNX models on first use; fetch them now so they're bundled (the app works offline)
& $Python -c "import os, sys; os.environ['JARVIS_TESTING'] = '1'; sys.path.insert(0, '.'); from jarvis import audio; audio._skip_sklearn_import(); import openwakeword.utils; openwakeword.utils.download_models(['hey_jarvis'])"
if ($LASTEXITCODE -ne 0) { throw "Downloading the wake word models failed." }

$Version = (& $Python -c "import sys; sys.path.insert(0, '.'); from jarvis import __version__; print(__version__)").Trim()
Step "Building Jarvis $Version"

if (-not $SkipTests) {
    Step "Running the tests"
    & $Python -m pytest -q -p no:warnings
    if ($LASTEXITCODE -ne 0) { throw "Tests failed; not building." }
}

Step "Icon, offline-speech manifest, version resource"
& $Python scripts\make_icon.py
New-Item -ItemType Directory -Force packaging\build | Out-Null
& $Python -c @"
import sys, os
sys.path.insert(0, '.')
os.environ['JARVIS_TESTING'] = '1'
from jarvis import offline_speech
skip = {'numpy', 'requests', 'urllib3', 'certifi', 'idna', 'charset-normalizer', 'onnxruntime', 'packaging',
        'typing-extensions', 'coloredlogs', 'humanfriendly', 'flatbuffers', 'protobuf', 'sympy', 'mpmath',
        'pyreadline3', 'colorama', 'setuptools'}
offline_speech.write_manifest('packaging/offline_speech.json', skip=skip)
"@
$parts = ($Version.Split(".") + @("0", "0", "0"))[0..3] -join ", "
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($parts), prodvers=($parts), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Jarvis contributors'), StringStruct('FileDescription', 'Jarvis voice assistant'),
      StringStruct('FileVersion', '$Version'), StringStruct('InternalName', 'Jarvis'),
      StringStruct('LegalCopyright', 'MIT License'), StringStruct('OriginalFilename', 'Jarvis.exe'),
      StringStruct('ProductName', 'Jarvis'), StringStruct('ProductVersion', '$Version')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
"@ | Set-Content -Encoding UTF8 packaging\build\version_info.txt

if (-not $SkipVoiceCache -and -not (Test-Path packaging\build\tts_cache\*.mp3)) {
    Step "Voice cache of common replies (needs internet)"
    & $Python packaging\build_tts_cache.py
}

Step "PyInstaller (onedir)"
& $Python -m PyInstaller packaging\jarvis.spec --distpath packaging\dist --workpath packaging\build\pyi --noconfirm --log-level WARN
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }

Step "Self-test of the built app (no Python involved)"
$selftestHome = Join-Path $env:TEMP "jarvis-build-selftest"
Remove-Item -Recurse -Force $selftestHome -ErrorAction SilentlyContinue
$env:JARVIS_HOME = $selftestHome; $env:JARVIS_NO_VAULT = "1"
$report = Join-Path $env:TEMP "jarvis-build-selftest.json"
$p = Start-Process -FilePath packaging\dist\Jarvis\Jarvis.exe -ArgumentList "--selftest", "`"$report`"" -Wait -PassThru
Remove-Item Env:JARVIS_HOME; Remove-Item Env:JARVIS_NO_VAULT
if ($p.ExitCode -ne 0) { Get-Content $report; throw "The built app failed its self-test." }
Write-Host "Self-test passed."

function Sign($file) {
    if (-not $env:JARVIS_SIGN_CERT) { return }
    $signtool = if ($env:JARVIS_SIGNTOOL) { $env:JARVIS_SIGNTOOL } else { "signtool.exe" }
    $args = @("sign", "/fd", "SHA256", "/tr", "http://timestamp.digicert.com", "/td", "SHA256", "/f", $env:JARVIS_SIGN_CERT)
    if ($env:JARVIS_SIGN_PASSWORD) { $args += @("/p", $env:JARVIS_SIGN_PASSWORD) }
    & $signtool @args $file
    if ($LASTEXITCODE -ne 0) { throw "Signing $file failed." }
    Write-Host "Signed $file"
}
if ($env:JARVIS_SIGN_CERT) { Step "Code signing"; Sign "packaging\dist\Jarvis\Jarvis.exe" }
else { Write-Host "`n(Not signed: set JARVIS_SIGN_CERT to sign. Unsigned builds show a SmartScreen warning.)" }

Step "Inno Setup installer"
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found. Install it: winget install JRSoftware.InnoSetup --scope user" }
& $iscc "/DAppVersion=$Version" /Q packaging\jarvis.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed." }
$installer = "dist\JarvisSetup-$Version.exe"
Sign $installer

$appMB = [math]::Round(((Get-ChildItem packaging\dist\Jarvis -Recurse | Measure-Object Length -Sum).Sum / 1MB), 1)
$setupMB = [math]::Round((Get-Item $installer).Length / 1MB, 1)
Step "Done"
Write-Host "App folder: packaging\dist\Jarvis ($appMB MB)"
Write-Host "Installer:  $installer ($setupMB MB)"
