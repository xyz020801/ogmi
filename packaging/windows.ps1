# Shared by the user-level installer, launcher, diagnostics and uninstaller.
$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw 'OGMi Community requires Windows.' }
$market = 'ogmi-community'
$pluginId = 'ogmi-public@ogmi-community'
$release = '3.8.0-beta.1'
$target = Join-Path $env:LOCALAPPDATA 'OGMi Community'
$venv = Join-Path $target '.venv'
$python = Join-Path $venv 'Scripts\python.exe'
$state = Join-Path $env:USERPROFILE '.ogmi-community'
$marker = Join-Path $state 'bubble-venv.txt'
$receipt = Join-Path $target 'community-install.json'
$entry = Join-Path $target 'plugins\ogmi\ogmi.py'
$pythonCheck = 'import struct,sys;sys.exit(0 if (sys.version_info[:2] == (3,11) and struct.calcsize("P")==8) else 1)'

function Assert-CommunityPath([string]$Path) {
    # Never follow a junction or symbolic link inside an installation or its state directory.
    $full = [IO.Path]::GetFullPath($Path)
    if ($full -ne $Path -or -not [IO.Path]::IsPathFullyQualified($full)) { throw 'Invalid path.' }
    while ($full) {
        $attributes = [IO.FileInfo]::new($full).Attributes
        if ($attributes -ne -1 -and ($attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Refusing to modify a redirected installation path.'
        }
        if ($full -in @($target, $state)) { return }
        $full = [IO.Path]::GetDirectoryName($full)
    }
    throw 'Unexpected path outside installation.'
}

function Read-CommunityReceipt {
    Assert-CommunityPath $receipt
    if (-not (Test-Path -LiteralPath $receipt)) { return }
    $record = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json -AsHashtable
    if ($record.owner -ne $pluginId -or $record.files -isnot [Collections.IDictionary]) {
        throw 'Unknown installation. No changes made.'
    }
    return $record
}

function Save-CommunityReceipt {
    $temp = Join-Path $target ([IO.Path]::GetRandomFileName())
    [IO.File]::WriteAllText($temp, ($record | ConvertTo-Json -Depth 4))
    [IO.File]::Move($temp, $receipt, $true)
}

function Get-CommunityDigest([string]$Path) {
    $stream = [IO.File]::OpenRead($Path)
    $hash = [Security.Cryptography.SHA256]::Create()
    try { [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '') }
    finally { $stream.Dispose(); $hash.Dispose() }
}

function Invoke-CommunityCodex {
    $result = & codex @args 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'Codex plugin command failed. Check the CLI version and retry.' }
    $result | ConvertFrom-Json
}

function Get-CommunityMarket {
    $catalog = Invoke-CommunityCodex plugin marketplace list --json
    if ($null -eq $catalog.marketplaces) { throw 'Unsupported Codex marketplace response.' }
    $item = @($catalog.marketplaces | Where-Object name -EQ $market)
    if ($item.Count -gt 1 -or ($item.Count -and $item[0].root -ne $target)) {
        throw 'The OGMi Community marketplace points elsewhere. No changes made.'
    }
    $item.Count -eq 1
}

function Get-CommunityPlugins {
    $list = Invoke-CommunityCodex plugin list --marketplace $market --json
    if ($null -eq $list.installed) { throw 'Unsupported Codex plugin list.' }
    $list.installed
}
