# Windows PowerShell 5.1+. The default operation is offline and read-only.
[CmdletBinding(DefaultParameterSetName='Check')]
param(
    [Parameter(ParameterSetName='Check')][switch]$Check,
    [Parameter(ParameterSetName='Install', Mandatory=$true)][switch]$Install,
    [Parameter(ParameterSetName='Install')][string]$Source
)
$ErrorActionPreference = 'Stop'
$base = Join-Path $env:LOCALAPPDATA 'AgentBand'
$engine = Join-Path $base 'engine'
$utf8 = [Text.UTF8Encoding]::new($false, $true)
$hash = [Security.Cryptography.SHA256]::Create()
$files = @{}
foreach ($row in [IO.File]::ReadAllLines((Join-Path $PSScriptRoot 'runtime.sha256'))) {
    if ($row -cnotmatch '^([a-f0-9]{64})  ([A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)+$') {
        throw 'Invalid Agent Band engine manifest.'
    }
    $files.Add($row.Substring(66), $row.Substring(0,64))
}
if (!$files.ContainsKey('Install-Agent-Band.cmd')) { throw 'Missing installer in manifest.' }

function Assert-PlainPath([string]$Path) {
    if ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Agent Band cannot use links in its installation directory.'
    }
}

function Get-VerifiedText([string]$Name, [byte[]]$Bytes) {
    $text = $utf8.GetString($Bytes).Replace([Environment]::NewLine,[string][char]10)
    $digest = [BitConverter]::ToString($hash.ComputeHash($utf8.GetBytes($text))).Replace('-','')
    if ($digest -ne $files[$Name]) { throw "Version mismatch: $Name. Update the skill or use matching sources." }
    return $text
}

function Test-EngineFiles {
    Assert-PlainPath $engine
    foreach ($name in $files.Keys) {
        $path = $engine
        foreach ($part in $name.Split('/')) {
            $path = Join-Path $path $part
            Assert-PlainPath $path
        }
        $null = Get-VerifiedText $name ([IO.File]::ReadAllBytes($path))
    }
}

if (Test-Path -LiteralPath $base) { Assert-PlainPath $base }
if (Test-Path -LiteralPath $engine) {
    Test-EngineFiles
} elseif (!$Install) {
    Write-Output 'Missing engine. Run prepare.ps1 -Install after approving setup.'
    exit 2
} else {
    # Only allowlisted, verified text files reach the destination. No archive paths are extracted.
    $null = [IO.Directory]::CreateDirectory($base)
    if ($Source -and ![IO.Path]::IsPathRooted($Source)) { throw 'Supply the trusted absolute source path.' }
    $stage = Join-Path $base ([guid]::NewGuid().ToString('N'))
    $null = [IO.Directory]::CreateDirectory($stage)
    $zip = $null
    $download = $null
    try {
        if (!$Source) {
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            $download = "$stage.zip"
            $url = 'https://codeload.github.com/710210wan-commits/agent-band/zip/refs/heads/main'
            Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $download -TimeoutSec 90
            $zip = [IO.Compression.ZipFile]::OpenRead($download)
        }
        foreach ($name in $files.Keys) {
            if ($zip) {
                $entry = $zip.GetEntry("agent-band-main/$name")
                if (!$entry -or $entry.Length -gt 2097152) { throw "Missing or oversized file: $name" }
                $inputStream = $entry.Open()
                $buffer = [IO.MemoryStream]::new()
                try {
                    $inputStream.CopyTo($buffer)
                    $bytes = $buffer.ToArray()
                } finally {
                    $inputStream.Dispose()
                    $buffer.Dispose()
                }
            } else {
                $bytes = [IO.File]::ReadAllBytes((Join-Path $Source $name))
            }
            $content = Get-VerifiedText $name $bytes
            $file = Join-Path $stage $name
            $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($file))
            [IO.File]::WriteAllText($file, $content, $utf8)
        }
        [IO.Directory]::Move($stage, $engine)
    } finally {
        if ($zip) { $zip.Dispose() }
        if ($download -and [IO.File]::Exists($download)) { [IO.File]::Delete($download) }
        if ([IO.Directory]::Exists($stage)) {
            # Only files created by this invocation, never an existing installation.
            foreach ($name in $files.Keys) {
                $tempFile = Join-Path $stage $name
                if ([IO.File]::Exists($tempFile)) { [IO.File]::Delete($tempFile) }
            }
        }
    }
}
$venv = Join-Path $engine '.venv'
if (Test-Path -LiteralPath $venv) { Assert-PlainPath $venv }
if ($Install) {
    & (Join-Path $engine 'Install-Agent-Band.cmd') runtime --yes
    if ($LASTEXITCODE -ne 0) { throw 'Setup failed. Check Git, uv and network, then retry.' }
}
$python = Join-Path $engine '.venv\Scripts\python.exe'
if (![IO.File]::Exists($python)) { Write-Output 'Engine setup incomplete.'; exit 2 }
Assert-PlainPath (Split-Path $python)
Assert-PlainPath $python
if (!$Install) {
    Push-Location -LiteralPath $engine
    try {
        & $python -I -c "import ai_jury,sys;sys.exit(not (sys.version_info[:2]==(3,13) and sys.maxsize>2**32 and ai_jury.__version__=='1.28.0'))"
        if ($LASTEXITCODE -ne 0) { throw 'Incomplete runtime. Run prepare.ps1 -Install.' }
    } finally { Pop-Location }
}
Write-Output "Agent Band engine ready: $engine"
