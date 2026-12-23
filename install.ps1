#Requires -Version 7
[CmdletBinding(SupportsShouldProcess)]
param([switch]$DesktopOnly)

. (Join-Path $PSScriptRoot 'packaging\windows.ps1')
$changes = 'Install the desktop bubble and its isolated Python environment'
if (-not $DesktopOnly) { $changes += " and register $pluginId in Codex" }
if (-not $PSCmdlet.ShouldProcess('OGMi Community (current user)', $changes)) { return }

$record = Read-CommunityReceipt
if (-not $record) {
    if ((Test-Path -LiteralPath $target) -and (Get-ChildItem -LiteralPath $target -Force)) {
        throw 'The destination contains an unidentified installation. Nothing was overwritten.'
    }
    $record = @{ owner=$pluginId; files=@{}; market=$false; plugin=$false }
}
Assert-CommunityPath $marker
if ((Test-Path -LiteralPath $marker) -and ((Get-Content -LiteralPath $marker -Raw).Trim() -ne $venv)) {
    throw 'Another Python environment is registered. Nothing was overwritten.'
}
if (-not $DesktopOnly) {
    if (-not (Get-Command codex -ErrorAction SilentlyContinue)) {
        throw 'Install Codex CLI with plugin support or use -DesktopOnly.'
    }
    $registered = Get-CommunityMarket
    if ($registered -and -not $record.market) { throw 'Existing marketplace is not managed by this installer.' }
}
if (-not (Get-Command agy -ErrorAction SilentlyContinue)) {
    Write-Warning 'Install and sign in to Antigravity CLI before using Gemini.'
}
& python -I -B -c $pythonCheck
if ($LASTEXITCODE -ne 0) { throw 'Use 64-bit Python 3.11 on Windows x64.' }

$info = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'plugins\ogmi\.codex-plugin\plugin.json') -Raw | ConvertFrom-Json
$catalog = Get-Content -LiteralPath (Join-Path $PSScriptRoot '.agents\plugins\marketplace.json') -Raw | ConvertFrom-Json
if ($info.name -ne 'ogmi-public' -or $info.version -ne $release -or $catalog.name -ne $market) {
    throw 'Package version or marketplace does not match this installer.'
}

# Copy only runtime files, never the checkout, current virtual environment or user data.
$payload = @(
    'install.ps1', 'start.ps1', 'doctor.ps1', 'uninstall.ps1', 'packaging\windows.ps1',
    'requirements.lock', 'requirements.txt', '.agents\plugins\marketplace.json'
    foreach ($notice in 'LICENSE','NOTICE','THIRD_PARTY_NOTICES.md','PRIVACY.md') {
        if (Test-Path -LiteralPath (Join-Path $PSScriptRoot $notice) -PathType Leaf) { $notice }
    }
    foreach ($file in Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'plugins\ogmi') -Force -File -Recurse) {
        $relative = [IO.Path]::GetRelativePath($PSScriptRoot, $file.FullName)
        if ($relative -match '\\(__pycache__|\.venv|\.git)\\') { continue }
        if ($file.Extension -in '.py','.ps1','.svg','.png','.webp','.ico','.md','.qss','.css','.html' -or
            $relative -eq 'plugins\ogmi\.codex-plugin\plugin.json') { $relative }
    }
)
if ($payload -notcontains 'plugins\ogmi\ogmi.py') { throw 'Missing desktop entry point.' }
foreach ($name in $payload) {
    $file = Join-Path $target $name
    Assert-CommunityPath $file
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $name) -PathType Leaf)) {
        throw "Missing package file: $name"
    }
    if ((Test-Path -LiteralPath $file) -and (Get-CommunityDigest $file) -ne $record.files[$name]) {
        throw "Local changes in $name. Back up your edits before upgrading."
    }
}

$null = [IO.Directory]::CreateDirectory($target)
Save-CommunityReceipt
Assert-CommunityPath $python
$lock = Join-Path $PSScriptRoot 'requirements.lock'
$lockHash = Get-CommunityDigest $lock
if (-not (Test-Path -LiteralPath $python) -or $record.lockHash -ne $lockHash) {
    if ((Test-Path -LiteralPath $venv) -and
        (Get-ChildItem -LiteralPath $venv -Force) -and -not $record.environment) {
        throw 'Unrecognized Python environment.'
    }
    if ($record.environment -and $record.lockHash -and $record.lockHash -ne $lockHash) {
        throw 'Dependencies changed. Uninstall this release first. Your history is retained.'
    }
    $record.environment = $true
    Save-CommunityReceipt
    try {
        & python -I -B -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the isolated Python environment.' }
        & $python -I -B -m pip install --disable-pip-version-check --no-input --no-cache-dir --no-compile --only-binary :all: --require-hashes -r $lock
        if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check the network and retry.' }
        $record.lockHash = $lockHash
    } finally {
        $record.venvDirectories = @(
            foreach ($dir in Get-ChildItem -LiteralPath $venv -Force -Directory -Recurse -ErrorAction SilentlyContinue) {
                [IO.Path]::GetRelativePath($target, $dir.FullName)
            }
        )
        foreach ($file in Get-ChildItem -LiteralPath $venv -Force -File -Recurse -ErrorAction SilentlyContinue) {
            $record.files[[IO.Path]::GetRelativePath($target, $file.FullName)] = Get-CommunityDigest $file.FullName
        }
        Save-CommunityReceipt
    }
}

try {
    foreach ($name in $payload) {
        $source = Join-Path $PSScriptRoot $name
        $file = Join-Path $target $name
        $hash = Get-CommunityDigest $source
        if (-not (Test-Path -LiteralPath $file) -or (Get-CommunityDigest $file) -ne $hash) {
            $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($file))
            $temp = Join-Path $target ([IO.Path]::GetRandomFileName())
            [IO.File]::Copy($source, $temp)
            [IO.File]::Move($temp, $file, $true)
        }
        $record.files[$name] = $hash
    }
    $null = [IO.Directory]::CreateDirectory($state)
    if (-not (Test-Path -LiteralPath $marker)) {
        [IO.File]::WriteAllText($marker, $venv)
        $record.marker = $true
    }
    $record.version = $release
} finally { Save-CommunityReceipt }

if (-not $DesktopOnly) {
    if (-not $registered) {
        $null = Invoke-CommunityCodex plugin marketplace add $target --json
        $record.market = $true
        Save-CommunityReceipt
        if (-not (Get-CommunityMarket)) { throw 'Codex did not register the local marketplace.' }
    }
    $null = Invoke-CommunityCodex plugin add $pluginId --json
    $record.plugin = $true
    Save-CommunityReceipt
    $enabled = Get-CommunityPlugins | Where-Object {
        $_.pluginId -eq $pluginId -and $_.enabled -and $_.version -eq $release
    }
    if (-not $enabled) { throw 'Codex did not confirm the expected plugin version. Check the CLI.' }
    Write-Output "Codex enabled $pluginId."
}
Write-Output "OGMi Community $release installed. Launch with pwsh -File .\start.ps1."
