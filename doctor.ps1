#Requires -Version 7
[CmdletBinding()]
param()

. (Join-Path $PSScriptRoot 'packaging\windows.ps1')
function Write-CommunityCheck([string]$Label, [bool]$Healthy) {
    if ($Healthy) { Write-Output "[OK] $Label" } else { Write-Output "[--] $Label" }
}
$ready = $false
if (Get-Command python -ErrorAction SilentlyContinue) {
    try {
        & python -I -B -c $pythonCheck *> $null
        $ready = $LASTEXITCODE -eq 0
    } catch { $ready = $false }
}
Write-CommunityCheck 'Windows x64 with 64-bit Python 3.11' $ready
Write-CommunityCheck 'Codex CLI found' ([bool](Get-Command codex -ErrorAction SilentlyContinue))
Write-CommunityCheck 'Antigravity CLI found' ([bool](Get-Command agy -ErrorAction SilentlyContinue))
$installed = $false
$dependencies = $false
try {
    $record = Read-CommunityReceipt
    $installed = $record.version -eq $release -and (Test-Path -LiteralPath $entry -PathType Leaf)
    if ($installed) {
        Assert-CommunityPath $python
        & $python -I -B -c 'import PySide6, PIL, zstandard, shiboken6' *> $null
        $dependencies = $LASTEXITCODE -eq 0
    }
} catch { $dependencies = $false }
Write-CommunityCheck "OGMi Community $release installed" $installed
Write-CommunityCheck 'Python runtime imports' $dependencies
Write-Output 'Local checks only. Sign-in, account access, model availability and plugin activation are not checked.'
