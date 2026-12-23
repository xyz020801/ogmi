#Requires -Version 7
[CmdletBinding(SupportsShouldProcess)]
param()

. (Join-Path $PSScriptRoot 'packaging\windows.ps1')
$run = Join-Path $venv 'Scripts\pythonw.exe'
Assert-CommunityPath $run
Assert-CommunityPath $entry
if (-not (Read-CommunityReceipt) -or -not (Test-Path -LiteralPath $run -PathType Leaf) -or
    -not (Test-Path -LiteralPath $entry -PathType Leaf)) {
    throw 'Run install.ps1 before starting OGMi Community.'
}
if ($PSCmdlet.ShouldProcess('OGMi Community', 'Open the desktop bubble')) {
    Start-Process -FilePath $run -WorkingDirectory $target -ArgumentList @('-E','-s','-B','-X','utf8',('"' + $entry + '"'),'desktop')
}
