param(
    [Parameter(Position = 0)]
    [string]$Source = "src\hello.asm",
    [string]$OutName,
    [switch]$Send,
    [switch]$Run,
    [switch]$Archive
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$Spasm = Join-Path $Root "tools\spasm.exe"
$Inc = Join-Path $Root "include"
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$Usb = Join-Path $Root "tools\ti84usb.py"

$SrcPath = if ([System.IO.Path]::IsPathRooted($Source)) { $Source } else { Join-Path $Root $Source }
if (-not $OutName) {
    $OutName = ([System.IO.Path]::GetFileNameWithoutExtension($SrcPath)).ToUpperInvariant()
}
if ($OutName.Length -gt 8) {
    throw "TI-84 program names must be <= 8 characters (got '$OutName')"
}

$OutPath = Join-Path $Root "build\$OutName.8xp"
New-Item -ItemType Directory -Force -Path (Join-Path $Root "build") | Out-Null

Write-Host "Assembling $SrcPath -> $OutPath ..."
& $Spasm -I $Inc $SrcPath $OutPath
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $Py $Usb inspect $OutPath
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($Send -or $Run) {
    $sendArgs = @($Usb, "send", $OutPath)
    if ($Archive) { $sendArgs += "--archive" } else { $sendArgs += "--ram" }
    & $Py @sendArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if ($Run) {
    & $Py $Usb run $OutName --asm
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
