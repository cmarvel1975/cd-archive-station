$AppDir = 'C:\Users\chris\cdarchive'
$ico = Join-Path $AppDir 'cdarchive.ico'
Add-Type -AssemblyName System.Drawing
# draw a simple CD icon
$bmp = New-Object Drawing.Bitmap 64, 64
$g = [Drawing.Graphics]::FromImage($bmp); $g.SmoothingMode = 'AntiAlias'; $g.Clear([Drawing.Color]::Transparent)
$br = New-Object Drawing.Drawing2D.LinearGradientBrush((New-Object Drawing.Rectangle 2, 2, 60, 60), [Drawing.Color]::Silver, [Drawing.Color]::SteelBlue, 45)
$g.FillEllipse($br, 2, 2, 60, 60); $g.DrawEllipse((New-Object Drawing.Pen ([Drawing.Color]::DimGray), 2), 2, 2, 60, 60)
$g.FillEllipse([Drawing.Brushes]::White, 24, 24, 16, 16); $g.DrawEllipse([Drawing.Pens]::DimGray, 24, 24, 16, 16)
$g.FillEllipse([Drawing.Brushes]::OrangeRed, 40, 40, 22, 22)
$g.DrawString('ISO', (New-Object Drawing.Font('Segoe UI', 6, [Drawing.FontStyle]::Bold)), [Drawing.Brushes]::White, 41, 46)
$g.Dispose()
$icon = [Drawing.Icon]::FromHandle($bmp.GetHicon()); $fs = [IO.File]::Create($ico); $icon.Save($fs); $fs.Close()

$ws = New-Object -ComObject WScript.Shell
$targets = @(
    [Environment]::GetFolderPath('Desktop') + '\CD Archive Station.lnk',
    [Environment]::GetFolderPath('Programs') + '\CD Archive Station.lnk'
)
foreach ($p in $targets) {
    $s = $ws.CreateShortcut($p)
    $s.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $s.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$AppDir\CDArchiveStation.ps1`""
    $s.WorkingDirectory = $AppDir; $s.IconLocation = "$ico,0"; $s.Description = 'Image, verify and catalogue game CDs'
    $s.Save(); "shortcut: $p"
}
# taskbar pin (verb exists only on some Windows builds)
$sh = New-Object -ComObject Shell.Application
$item = $sh.Namespace([Environment]::GetFolderPath('Programs')).ParseName('CD Archive Station.lnk')
$verb = $item.Verbs() | Where-Object { $_.Name.Replace('&', '') -match 'Pin to taskbar|taskbarpin' }
if ($verb) { $verb.DoIt(); 'taskbar: pinned' } else { 'taskbar: pin verb not available' }
