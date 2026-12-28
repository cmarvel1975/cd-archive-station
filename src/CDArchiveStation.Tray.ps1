param([Parameter(Mandatory=$true)][string]$PortFile,[Parameter(Mandatory=$true)][string]$CommandFile,[int]$AppPid = 0)
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$icon = New-Object System.Windows.Forms.NotifyIcon
$iconPath = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'cdarchive.ico'
if (Test-Path -LiteralPath $iconPath) {
    try { $icon.Icon = New-Object System.Drawing.Icon($iconPath) }
    catch { $icon.Icon = [System.Drawing.SystemIcons]::Application }
} else {
    $icon.Icon = [System.Drawing.SystemIcons]::Application
}
$icon.Text = 'CD Archive Station'
$icon.Visible = $true
$menu = New-Object System.Windows.Forms.ContextMenuStrip
# Get-DiskImage with no -ImagePath prompts for one and blocks this hidden window forever (the whole tray
# menu froze on its first timer tick). Ask per CD-ROM volume instead: Windows-mounted images are CD-ROM volumes.
function Get-MountedImages {
    @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveType -eq 'CD-ROM' } |
      ForEach-Object { Get-DiskImage -Volume $_ -ErrorAction SilentlyContinue } | Where-Object { $_ -and $_.Attached })
}
function Send-AppCommand([string]$Action) {
    $tmp = "$CommandFile.$PID.tmp"
    [IO.File]::WriteAllText($tmp, (@{action=$Action} | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $tmp -Destination $CommandFile -Force
}
function Get-AppUrl {
    if (-not (Test-Path -LiteralPath $PortFile)) { return $null }
    try { $v = (Get-Content -LiteralPath $PortFile -Raw).Trim() -split '\s+'; if ($v.Count -ge 2) { return "http://127.0.0.1:$($v[0])/?t=$($v[1])" } } catch {}
    return $null
}
function Add-Item([string]$Text,[scriptblock]$Click) {
    $item = New-Object System.Windows.Forms.ToolStripMenuItem($Text)
    $item.Add_Click($Click)
    [void]$menu.Items.Add($item)
    return $item
}
[void](Add-Item 'Open CD Archive Station' { Send-AppCommand 'open' })
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
[void](Add-Item 'Eject Physical Disc' { Send-AppCommand 'eject' })
[void](Add-Item 'Mount Disc Image…' {
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Title = 'Mount a CD Archive Station disc image'
    $dialog.Filter = 'Disc images (*.iso;*.img;*.vhd;*.vhdx)|*.iso;*.img;*.vhd;*.vhdx|ISO images (*.iso)|*.iso|All files (*.*)|*.*'
    if ($dialog.ShowDialog() -eq [Windows.Forms.DialogResult]::OK) {
        try { Mount-DiskImage -ImagePath $dialog.FileName -ErrorAction Stop | Out-Null; $icon.ShowBalloonTip(3500,'CD Archive Station','Disc image mounted.','Info') }
        catch { [Windows.Forms.MessageBox]::Show($_.Exception.Message,'Could not mount image','OK','Error') | Out-Null }
    }
})
[void](Add-Item 'Unmount Mounted Disc Images' {
    $images = @(Get-MountedImages)
    if (-not $images.Count) { $icon.ShowBalloonTip(2500,'CD Archive Station','No mounted images were found.','Info'); return }
    $busy = $false
    try {
        $v = (Get-Content -LiteralPath $PortFile -Raw).Trim() -split '\s+'
        $state = Invoke-RestMethod -Uri "http://127.0.0.1:$($v[0])/api/state" -Headers @{'X-Token'=$v[1]} -TimeoutSec 3
        $busy = [bool]$state.job.running -or [bool]$state.movie.running
    } catch {}
    if ($busy -and [Windows.Forms.MessageBox]::Show('A CD Archive Station task may be active. Unmounting could interrupt it. Continue?','Unmount disc images','YesNo','Warning') -ne 'Yes') { return }
    foreach ($image in $images) { try { Dismount-DiskImage -ImagePath $image.ImagePath -ErrorAction Stop } catch {} }
    Send-AppCommand 'unmount'
})
[void](Add-Item 'Open Mounted Disc' {
    try {
        $image = Get-MountedImages | Select-Object -First 1
        if (-not $image) { $icon.ShowBalloonTip(2500,'CD Archive Station','No mounted image was found.','Info'); return }
        $vol = $image | Get-Disk | Get-Partition | Get-Volume | Where-Object DriveLetter | Select-Object -First 1
        if ($vol) { Start-Process "$($vol.DriveLetter):\" } else { Start-Process explorer.exe 'This PC' }
    } catch { Start-Process explorer.exe 'This PC' }
})
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
[void](Add-Item 'Current Status' {
    $text = 'CD Archive Station is running.'
    try {
        $v = (Get-Content -LiteralPath $PortFile -Raw).Trim() -split '\s+'
        $state = Invoke-RestMethod -Uri "http://127.0.0.1:$($v[0])/api/state" -Headers @{'X-Token'=$v[1]} -TimeoutSec 3
        if ($state.job.running) { $text = "Busy: $($state.job.action)" } else { $text = 'Idle — ready for a disc.' }
        $mounted = @(Get-MountedImages)
        if ($mounted.Count) { $text += [Environment]::NewLine + 'Mounted: ' + (($mounted | ForEach-Object { Split-Path $_.ImagePath -Leaf }) -join ', ') }
    } catch {}
    [Windows.Forms.MessageBox]::Show($text,'CD Archive Station','OK','Information') | Out-Null
})
[void](Add-Item 'Stop Current Operation' { Send-AppCommand 'cancel' })
[void](Add-Item 'Settings' { Send-AppCommand 'settings' })
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
[void](Add-Item 'Exit CD Archive Station' {
    $answer = [Windows.Forms.MessageBox]::Show('Exit CD Archive Station? A disc read, movie copy or transfer must finish first. Sharing stops now and comes back on at the next start.','CD Archive Station','YesNo','Question')
    if ($answer -eq 'Yes') { Send-AppCommand 'exit' }
})
$icon.ContextMenuStrip = $menu
$icon.Add_DoubleClick({ Send-AppCommand 'open' })
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 2500
$timer.Add_Tick({
    # Leave with the app: when its port file is gone, or when the app process that started this tray has ended
    # (a crashed or killed app leaves its port file behind, and a restarted app writes a new one, so the old
    # tray used to stay forever next to the new one).
    $appGone = $AppPid -gt 0 -and -not (Get-Process -Id $AppPid -ErrorAction SilentlyContinue)
    if ($appGone -or -not (Test-Path -LiteralPath $PortFile)) { $timer.Stop(); $icon.Visible = $false; $icon.Dispose(); $menu.Dispose(); [Windows.Forms.Application]::Exit() }
})
$timer.Start()
[Windows.Forms.Application]::Run()
