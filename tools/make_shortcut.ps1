# Creates the Primer icon on the Desktop and in the Start Menu. Run by "Install Primer.bat".
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\pythonw.exe"
$icon = Join-Path $root "primer\ui\primer.ico"
if (-not (Test-Path $python)) { throw "Primer is not installed yet: $python was not found." }

$shell = New-Object -ComObject WScript.Shell
$folders = @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))
foreach ($folder in $folders) {
    $link = $shell.CreateShortcut((Join-Path $folder "Primer.lnk"))
    $link.TargetPath = $python
    $link.Arguments = "-m primer gui"
    $link.WorkingDirectory = $root
    $link.IconLocation = "$icon,0"
    $link.Description = "Primer - understand any video from zero"
    $link.Save()
    Write-Host "Shortcut created: $folder\Primer.lnk"
}
