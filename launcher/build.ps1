# Build QYingLocal.exe with the .NET Framework 4.8 csc.exe (no SDK needed).
# Usage:  pwsh -File launcher\build.ps1   (or powershell -File ...)
# Output: app\QYingLocal.exe  (same exe works in dev app\ and packaged root)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) {
    throw 'csc.exe not found (requires .NET Framework 4.x shipped with Windows 10/11)'
}
$out = Join-Path $here '..\app\QYingLocal.exe'
$cscArgs = @(
    '/nologo',
    '/target:winexe',
    '/platform:x64',
    '/optimize+',
    '/codepage:65001',
    "/out:$out",
    "/win32icon:$here\app.ico",
    "/win32manifest:$here\app.manifest",
    "/resource:$here\app.ico,QYingLocal.app.ico",
    '/r:System.dll',
    '/r:System.Drawing.dll',
    '/r:System.Windows.Forms.dll',
    '/r:System.IO.Compression.dll',
    '/r:System.IO.Compression.FileSystem.dll',
    "$here\QYingLocal.cs"
)
& $csc @cscArgs
if ($LASTEXITCODE -ne 0) { throw "build failed (exit $LASTEXITCODE)" }
$size = (Get-Item -LiteralPath $out).Length
Write-Host ("built: {0} ({1} KB)" -f (Resolve-Path -LiteralPath $out), [math]::Round($size / 1KB, 1))
