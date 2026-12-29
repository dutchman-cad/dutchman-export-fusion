param([Parameter(Mandatory)][string]$Installer, [Parameter(Mandatory)][string]$Output)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force $Output | Out-Null
$Output = (Resolve-Path $Output).Path
$report = Join-Path $Output 'screenshots.txt'
$profile = Join-Path $Output 'profile'
New-Item -ItemType Directory -Force "$profile\Roaming\Autodesk\Autodesk Fusion 360\API" | Out-Null
$process = $null
try {
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Drawing, System.Windows.Forms
    if (![Environment]::UserInteractive) { throw 'No interactive desktop.' }
    $process = Start-Process -FilePath $Installer -ArgumentList @('/SP-', "/PROFILE=`"$profile`"") -PassThru
    $root = [Windows.Automation.AutomationElement]::RootElement
    $condition = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::ClassNameProperty, 'TWizardForm')
    # UI waits are bounded; no release-run or build polling occurs here.
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    $window = $null
    while (!$window -and [DateTime]::UtcNow -lt $deadline) {
        $window = $root.FindFirst([Windows.Automation.TreeScope]::Children, $condition)
        if (!$window) { Start-Sleep -Milliseconds 200 }
    }
    if (!$window) { throw 'The wizard is not available on the runner desktop.' }
    function Capture([string]$Name) {
        $rect = $window.Current.BoundingRectangle
        if ($rect.Width -le 0 -or $rect.Height -le 0) { throw 'The wizard window is not visible.' }
        $bitmap = New-Object Drawing.Bitmap([int]$rect.Width, [int]$rect.Height)
        $graphics = [Drawing.Graphics]::FromImage($bitmap)
        try {
            $graphics.CopyFromScreen([int]$rect.X, [int]$rect.Y, 0, 0, $bitmap.Size)
            $bitmap.Save((Join-Path $Output "$Name.png"), [Drawing.Imaging.ImageFormat]::Png)
        } finally { $graphics.Dispose(); $bitmap.Dispose() }
    }
    function Button([string]$Name) {
        $c = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::NameProperty, $Name)
        $b = $window.FindFirst([Windows.Automation.TreeScope]::Descendants, $c)
        if (!$b) { throw "Wizard control unavailable: $Name" }
        return $b
    }
    function Click([string]$Name) {
        $b = Button $Name
        $b.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
        Start-Sleep -Milliseconds 350
    }
    Capture '01-welcome'
    Click 'Next >'
    Capture '02-license'
    $accept = Button 'I accept the agreement'
    $accept.GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Select()
    Click 'Next >'
    Capture '03-ready'
    # The installing page can be very brief; capture repeatedly during the transition.
    $install = Button 'Install'
    $install.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
    Capture '04-installing-attempt'
    $deadline = [DateTime]::UtcNow.AddSeconds(60)
    $finished = $false
    while (!$finished -and [DateTime]::UtcNow -lt $deadline) {
        try { $b = Button 'Finish'; $finished = $b.Current.IsEnabled } catch { Start-Sleep -Milliseconds 200 }
    }
    if (!$finished) { throw 'The installer did not reach the finish page.' }
    Capture '05-finished'
    Click 'Finish'
    'Wizard screenshots captured. Inspect 04-installing-attempt.png: installation may complete before capture; that page is not guaranteed.' | Set-Content $report
} catch {
    "Wizard screenshots unavailable or incomplete on this runner: $($_.Exception.Message)" | Set-Content $report
} finally {
    # Cancel any remaining wizard, then remove only this scratch installation through its uninstaller.
    Get-Process | Where-Object { $_.ProcessName -like 'dutchman-export-fusion-*-windows-setup*' } | Stop-Process -ErrorAction SilentlyContinue
    $uninstaller = "$profile\Local\DutchmanExportInstaller\unins000.exe"
    if (Test-Path $uninstaller) {
        & "$PSScriptRoot/uninstall.ps1" -Program $uninstaller -Log (Join-Path $Output 'uninstall.log')
    }
}
