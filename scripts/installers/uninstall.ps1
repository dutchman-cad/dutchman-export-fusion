param([Parameter(Mandatory)][string]$Program, [Parameter(Mandatory)][string]$Log)
$ErrorActionPreference = 'Stop'
# -Wait waits for the process tree, including the temporary uninstaller copy.
$p = Start-Process -FilePath $Program -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=`"$Log`"") -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "Uninstaller exited with $($p.ExitCode)" }
