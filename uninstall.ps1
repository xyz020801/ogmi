#Requires -Version 7
[CmdletBinding(SupportsShouldProcess)]
param()

. (Join-Path $PSScriptRoot 'packaging\windows.ps1')
$record = Read-CommunityReceipt
if (-not $record) { Write-Output 'No managed OGMi Community installation was found.'; return }
if (-not $PSCmdlet.ShouldProcess('OGMi Community (current user)', 'Unregister only managed entries and remove unchanged files, keeping history')) { return }

if ($record.market) {
    if (-not (Get-Command codex -ErrorAction SilentlyContinue)) {
        throw 'Restore Codex CLI before removing its registered plugin.'
    }
    if (Get-CommunityMarket) {
        $plugins = @(Get-CommunityPlugins)
        if ($plugins | Where-Object { $_.pluginId -ne $pluginId -or -not $record.plugin }) {
            throw 'An unmanaged plugin uses this marketplace. Preserving it.'
        }
        if ($plugins.Count) {
            $null = Invoke-CommunityCodex plugin remove $pluginId --json
            if (@(Get-CommunityPlugins).Count) { throw 'Codex did not confirm plugin removal.' }
        }
        $null = Invoke-CommunityCodex plugin marketplace remove $market --json
        if (Get-CommunityMarket) { throw 'Codex did not confirm marketplace removal.' }
    }
}
Assert-CommunityPath $marker
if ($record.marker -and (Test-Path -LiteralPath $marker) -and (Get-Content -LiteralPath $marker -Raw).Trim() -eq $venv) {
    Remove-Item -LiteralPath $marker -Force
}
$parents = [Collections.Generic.HashSet[string]]::new()
foreach ($name in $record.venvDirectories) {
    $dir = Join-Path $target $name
    Assert-CommunityPath $dir
    if ($dir.StartsWith("$venv\", [StringComparison]::OrdinalIgnoreCase) -and [IO.Directory]::Exists($dir)) {
        $null = $parents.Add($dir)
    }
}
foreach ($name in $record.files.Keys) {
    $file = Join-Path $target $name
    if (-not [IO.Path]::GetFullPath($file).StartsWith("$target\", [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Unexpected receipt entry.'
    }
    if (-not [IO.File]::Exists($file)) { continue }
    Assert-CommunityPath $file
    if ((Get-CommunityDigest $file) -ne $record.files[$name]) { continue }
    Remove-Item -LiteralPath $file -Force
    $parent = [IO.Path]::GetDirectoryName($file)
    while ($parent -ne $target) {
        $null = $parents.Add($parent)
        $parent = [IO.Path]::GetDirectoryName($parent)
    }
}
Remove-Item -LiteralPath $receipt
foreach ($folder in ($parents | Sort-Object Length -Descending)) {
    if (-not [IO.Directory]::GetFileSystemEntries($folder).Length) { [IO.Directory]::Delete($folder) }
}
if (-not (Get-ChildItem -LiteralPath $target -Force)) { [IO.Directory]::Delete($target) }
Write-Output 'Managed files removed. History and any modified files have been kept.'
