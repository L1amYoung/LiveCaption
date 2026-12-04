# Creates a "Live Caption" shortcut on the Desktop that opens the app with no console window.
# Run once per computer:  powershell -ExecutionPolicy Bypass -File make_shortcut.ps1
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = (& python -c "import sys; print(sys.executable)").Trim()
$pyw = Join-Path (Split-Path $py) "pythonw.exe"
if (-not (Test-Path $pyw)) { $pyw = "pythonw.exe" }
$lnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Live Caption.lnk"
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = $pyw
$s.Arguments = "-m live_caption.launcher"
$s.WorkingDirectory = $here
$s.IconLocation = (Join-Path $here "live_caption\ui\icon.ico")
$s.Description = "Live Caption EN -> VI"
$s.Save()
Write-Output "Shortcut: $lnk"
