param([switch]$Check, [switch]$SkipBrowser)
$ErrorActionPreference = 'Stop'
$InstallArgs = @("$PSScriptRoot/apps/marketing/install.py")
if ($Check) { $InstallArgs += '--check' }
if ($SkipBrowser) { $InstallArgs += '--skip-browser' }
& python @InstallArgs
exit $LASTEXITCODE
