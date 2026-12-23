# CD Archive Station - GUI front end for cdarchive.py (redumper based disc imaging)
# Launch: CD Archive Station shortcut (runs elevated; raw drive access needs admin)

$ErrorActionPreference = 'Continue'
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Script = Join-Path $AppDir 'cdarchive.py'
$ConfigPath = Join-Path $AppDir 'config.json'

# --- self-elevate -----------------------------------------------------------
$id = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $id.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$($MyInvocation.MyCommand.Path)`""
    exit
}

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
# --- one copy per PC (the same lock the main window takes) ------------------------
$created = $false
try { $script:OneCopy = New-Object Threading.Mutex($false, 'Global\CDArchiveStation', [ref]$created) } catch { $created = $false }
if (-not $created) {
    [void][System.Windows.Forms.MessageBox]::Show("CD Archive Station is already running on this PC.`n`nOnly one copy can run at a time, so this one will not start. Use the window that is already open.",
        'CD Archive Station is already running', 'OK', 'Error')
    exit
}
[System.Windows.Forms.Application]::EnableVisualStyles()
try { Add-Type -TypeDefinition 'using System;using System.Runtime.InteropServices;public static class DpiAware{[DllImport("user32.dll")]public static extern bool SetProcessDPIAware();[DllImport("dwmapi.dll")]public static extern int DwmSetWindowAttribute(IntPtr h,int a,ref int v,int s);}' -EA 0; [void][DpiAware]::SetProcessDPIAware() } catch {}

function Load-Config {
    $c = [ordered]@{ archive_root = (Join-Path ([Environment]::GetFolderPath('Desktop')) 'iso_and_files\iso'); drive = 'D:' }
    if (Test-Path $ConfigPath) {
        $j = Get-Content $ConfigPath -Raw | ConvertFrom-Json
        # keep every key, also settings that are off (False / 0); only an empty archive folder or drive keeps the default
        foreach ($p in $j.PSObject.Properties) { if ($p.Value -or ($p.Name -notin 'archive_root', 'drive')) { $c[$p.Name] = $p.Value } }
    }
    $c
}
function Save-Config($c) {   # write config.json.tmp, then swap it in: the app never reads a half-written file
    $tmp = "$ConfigPath.tmp"
    [IO.File]::WriteAllText($tmp, ($c | ConvertTo-Json -Depth 8), (New-Object Text.UTF8Encoding $false))
    for ($i = 0; $i -lt 10; $i++) {   # File.Replace swaps in one step; it fails while the app has the file open
        try {
            if (Test-Path $ConfigPath) { [IO.File]::Replace($tmp, $ConfigPath, $null) } else { [IO.File]::Move($tmp, $ConfigPath) }
            break
        } catch { Start-Sleep -Milliseconds (50 * ($i + 1)) }
    }
    if (-not (Test-Path $tmp)) { Copy-Item -LiteralPath $ConfigPath -Destination "$ConfigPath.bak" -Force -EA 0 }
}
$Cfg = Load-Config
if (-not (Test-Path $Cfg.archive_root)) { New-Item -ItemType Directory -Force $Cfg.archive_root | Out-Null }
Save-Config $Cfg
$Py = if ($Cfg.python -and (Test-Path $Cfg.python)) { $Cfg.python } else { (Get-Command python.exe -EA 0 | Where-Object { $_.Source -notmatch 'WindowsApps' } | Select-Object -First 1).Source }
function Files-Root {
    if ($Cfg.files_root) { return $Cfg.files_root }
    $leaf = Split-Path $Cfg.archive_root -Leaf
    if ($leaf -in @('iso', 'images')) { Join-Path (Split-Path $Cfg.archive_root -Parent) 'files' } else { Join-Path $Cfg.archive_root '_files' }
}

function Run-Py([string[]]$argv) {
    $script:inPy = $true
    try { Run-PyInner $argv } finally { $script:inPy = $false }
}
function Run-PyInner([string[]]$argv) {
    $psi = New-Object Diagnostics.ProcessStartInfo $Py
    $psi.Arguments = (@('-u', "`"$Script`"") + ($argv | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } })) -join ' '
    $psi.UseShellExecute = $false; $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true; $psi.StandardOutputEncoding = [Text.Encoding]::UTF8
    $p = [Diagnostics.Process]::Start($psi)
    # read asynchronously and keep the window painting while we wait; a hung drive must never freeze the UI
    $so = $p.StandardOutput.ReadToEndAsync(); $se = $p.StandardError.ReadToEndAsync()
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while (-not $p.WaitForExit(100)) {
        [Windows.Forms.Application]::DoEvents()
        if ($sw.Elapsed.TotalSeconds -gt $script:PyTimeout) {
            try { $p.Kill() } catch {}
            return "TIMEOUT: the drive did not answer within $($script:PyTimeout) seconds (drive hung or overheating?)"
        }
    }
    $so.Result + $se.Result
}
$script:PyTimeout = 150

# drive status is polled on a background thread: WMI blocks for a long time when the drive is hung
$MediaState = [hashtable]::Synchronized(@{ Name = ''; Fw = ''; Loaded = $false; Label = ''; Updated = [datetime]::MinValue })
$mediaRs = [runspacefactory]::CreateRunspace(); $mediaRs.Open(); $mediaRs.SessionStateProxy.SetVariable('MS', $MediaState)
$mediaPs = [powershell]::Create(); $mediaPs.Runspace = $mediaRs
[void]$mediaPs.AddScript({ param($drive)
    while ($true) {
        try {
            $d = Get-CimInstance Win32_CDROMDrive -OperationTimeoutSec 10 -EA Stop | Where-Object Drive -eq $drive
            $v = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$drive'" -OperationTimeoutSec 10 -EA Stop
            $MS.Name = $d.Name; $MS.Fw = $d.MfrAssignedRevisionLevel; $MS.Loaded = [bool]$d.MediaLoaded; $MS.Label = $v.VolumeName
            $MS.Updated = Get-Date
        } catch {}
        Start-Sleep -Milliseconds 1500
    }
}).AddArgument($Cfg.drive)
[void]$mediaPs.BeginInvoke()

# --- theme --------------------------------------------------------------------
function C($hex) { [Drawing.ColorTranslator]::FromHtml($hex) }
$T = @{
    Bg = C '#0F1117'; Panel = C '#171A23'; Card = C '#1E2230'; Edge = C '#2A3042'; Input = C '#12151D'
    Text = C '#E6E9F2'; Dim = C '#8A93A8'; Accent = C '#4F8CFF'; Accent2 = C '#8B5CF6'; Cyan = C '#22D3EE'
    Good = C '#22C55E'; Warn = C '#F59E0B'; Bad = C '#EF4444'; Audio = C '#A78BFA'; Data = C '#38BDF8'
}
$F = @{
    Base = New-Object Drawing.Font('Segoe UI', 9.5); Small = New-Object Drawing.Font('Segoe UI', 8.5)
    Label = New-Object Drawing.Font('Segoe UI Semibold', 8.5); H1 = New-Object Drawing.Font('Segoe UI Semibold', 16)
    H2 = New-Object Drawing.Font('Segoe UI Semibold', 11); Big = New-Object Drawing.Font('Segoe UI Light', 40)
    Mono = New-Object Drawing.Font('Consolas', 9); Btn = New-Object Drawing.Font('Segoe UI Semibold', 10)
}

function Set-DoubleBuffer($c) { $c.GetType().GetProperty('DoubleBuffered', [Reflection.BindingFlags]'NonPublic,Instance').SetValue($c, $true, $null) }
function New-Card($parent, $x, $y, $w, $h, $title) {
    $p = New-Object Windows.Forms.Panel; $p.Location = "$x,$y"; $p.Size = "$w,$h"; $p.BackColor = $T.Card
    $p.Add_Paint({ param($s, $e) $pen = New-Object Drawing.Pen($T.Edge); $e.Graphics.DrawRectangle($pen, 0, 0, $s.Width - 1, $s.Height - 1); $pen.Dispose() })
    if ($title) { $l = New-Object Windows.Forms.Label; $l.Text = $title.ToUpper(); $l.Font = $F.Label; $l.ForeColor = $T.Dim; $l.Location = '16,12'; $l.AutoSize = $true; $p.Controls.Add($l) }
    $parent.Controls.Add($p); $p
}
function New-Label($parent, $text, $x, $y, $w, $h = 22, $font = $F.Base, $color = $T.Text) {
    $l = New-Object Windows.Forms.Label; $l.Text = $text; $l.Location = "$x,$y"; $l.Size = "$w,$h"; $l.Font = $font; $l.ForeColor = $color; $l.BackColor = [Drawing.Color]::Transparent
    $parent.Controls.Add($l); $l
}
function New-Input($parent, $x, $y, $w) {
    $tb = New-Object Windows.Forms.TextBox; $tb.Location = "$x,$y"; $tb.Width = $w; $tb.BackColor = $T.Input; $tb.ForeColor = $T.Text; $tb.BorderStyle = 'FixedSingle'; $tb.Font = $F.Base
    $parent.Controls.Add($tb); $tb
}
function New-Btn($parent, $text, $x, $y, $w, $h, $color, $primary = $false) {
    $b = New-Object Windows.Forms.Button; $b.Text = $text; $b.Location = "$x,$y"; $b.Size = "$w,$h"; $b.FlatStyle = 'Flat'; $b.Font = $F.Btn; $b.Cursor = 'Hand'
    $b.FlatAppearance.BorderSize = 1; $b.FlatAppearance.BorderColor = $color
    if ($primary) { $b.BackColor = $color; $b.ForeColor = [Drawing.Color]::White; $b.FlatAppearance.MouseOverBackColor = [Drawing.Color]::FromArgb(230, $color) }
    else { $b.BackColor = $T.Card; $b.ForeColor = $color; $b.FlatAppearance.MouseOverBackColor = [Drawing.Color]::FromArgb(40, $color) }
    $b.Tag = @{ color = $color; primary = $primary }
    $b.Add_EnabledChanged({ param($s) if ($s.Enabled) { $s.ForeColor = $(if ($s.Tag.primary) { [Drawing.Color]::White } else { $s.Tag.color }) } })
    $parent.Controls.Add($b); $b
}

# --- form -----------------------------------------------------------------------
$form = New-Object Windows.Forms.Form
$AppVersion = '0.16.16'
$form.Text = "CD Archive Station  v$AppVersion"; $form.Size = New-Object Drawing.Size(1400, 900); $form.MinimumSize = New-Object Drawing.Size(1400, 900)
$form.StartPosition = 'CenterScreen'; $form.BackColor = $T.Bg; $form.ForeColor = $T.Text; $form.Font = $F.Base
$icoPath = Join-Path $AppDir 'cdarchive.ico'; if (Test-Path $icoPath) { $form.Icon = New-Object Drawing.Icon $icoPath }
$form.Add_HandleCreated({ try { $v = 1; [void][DpiAware]::DwmSetWindowAttribute($form.Handle, 20, [ref]$v, 4) } catch {} })  # dark title bar
Set-DoubleBuffer $form

# header
$hdr = New-Object Windows.Forms.Panel; $hdr.Dock = 'Top'; $hdr.Height = 78; $hdr.BackColor = $T.Panel; $form.Controls.Add($hdr)
$hdr.Add_Paint({ param($s, $e)
    $g = $e.Graphics; $g.SmoothingMode = 'AntiAlias'
    $r = New-Object Drawing.Rectangle(22, 15, 48, 48)
    $br = New-Object Drawing.Drawing2D.LinearGradientBrush($r, $T.Accent, $T.Accent2, 45.0); $g.FillEllipse($br, $r)
    $g.FillEllipse((New-Object Drawing.SolidBrush($T.Panel)), 40, 33, 12, 12)
    $pen = New-Object Drawing.Pen([Drawing.Color]::FromArgb(90, 255, 255, 255), 1.5); $g.DrawEllipse($pen, 29, 22, 34, 34)
    $g.DrawString('CD Archive Station', $F.H1, (New-Object Drawing.SolidBrush($T.Text)), 82, 12)
    $g.DrawString('redumper  |  redump.org verified  |  offset corrected', $F.Small, (New-Object Drawing.SolidBrush($T.Dim)), 85, 44)
    $g.FillRectangle((New-Object Drawing.SolidBrush($T.Edge)), 0, $s.Height - 1, $s.Width, 1)
})
$pillDrive = New-Object Windows.Forms.Label; $pillDrive.Location = '480,22'; $pillDrive.Size = '880,34'; $pillDrive.Font = $F.Base; $pillDrive.TextAlign = 'MiddleRight'; $pillDrive.ForeColor = $T.Dim; $pillDrive.BackColor = $T.Panel; $pillDrive.Anchor = 'Top,Right'
$hdr.Controls.Add($pillDrive)

# ---- left column ----
$L = 20; $top = 96
$cardDisc = New-Card $form $L $top 560 340 'Current disc'
New-Label $cardDisc 'Title' 16 42 120 20 $F.Small $T.Dim | Out-Null;          $tbTitle = New-Input $cardDisc 16 62 528
New-Label $cardDisc 'Package folder' 16 96 200 20 $F.Small $T.Dim | Out-Null; $tbPkg = New-Input $cardDisc 16 116 340
New-Label $cardDisc 'Disc #' 372 96 80 20 $F.Small $T.Dim | Out-Null
$numDisc = New-Object Windows.Forms.NumericUpDown; $numDisc.Location = '372,116'; $numDisc.Width = 70; $numDisc.Minimum = 1; $numDisc.Maximum = 20; $numDisc.BackColor = $T.Input; $numDisc.ForeColor = $T.Text; $numDisc.BorderStyle = 'FixedSingle'; $cardDisc.Controls.Add($numDisc)
New-Label $cardDisc 'Disc kind' 16 150 200 20 $F.Small $T.Dim | Out-Null
$cbKind = New-Object Windows.Forms.ComboBox; $cbKind.Location = '16,170'; $cbKind.Width = 250; $cbKind.FlatStyle = 'Flat'; $cbKind.BackColor = $T.Input; $cbKind.ForeColor = $T.Text
$cbKind.Items.AddRange(@('install disc', 'standalone install disc', 'play disc', 'expansion disc', 'bonus / supplemental disc', 'audio CD')); $cbKind.Text = 'standalone install disc'; $cardDisc.Controls.Add($cbKind)
New-Label $cardDisc 'Output format' 280 150 200 20 $F.Small $T.Dim | Out-Null
$cbFmt = New-Object Windows.Forms.ComboBox; $cbFmt.Location = '280,170'; $cbFmt.Width = 264; $cbFmt.DropDownStyle = 'DropDownList'; $cbFmt.FlatStyle = 'Flat'; $cbFmt.BackColor = $T.Input; $cbFmt.ForeColor = $T.Text
$cbFmt.Items.AddRange(@('Auto (best for the disc)', 'ISO (+ WAV for music tracks)', 'BIN/CUE (exact raw copy)', 'ZIP (BIN/CUE inside)')); $cbFmt.SelectedIndex = 0; $cardDisc.Controls.Add($cbFmt)
$FmtArg = @('auto', 'iso', 'bincue', 'zip')
$chkDeep = New-Object Windows.Forms.CheckBox; $chkDeep.Text = 'Deep recovery for scratched discs (4 passes)'; $chkDeep.Location = '220,258'; $chkDeep.Size = '300,24'; $chkDeep.Checked = $true; $chkDeep.ForeColor = $T.Dim; $cardDisc.Controls.Add($chkDeep)
$chkAuto = New-Object Windows.Forms.CheckBox; $chkAuto.Text = 'Auto-identify on insert'; $chkAuto.Location = '16,258'; $chkAuto.Size = '190,24'; $chkAuto.Checked = $true; $chkAuto.ForeColor = $T.Dim; $cardDisc.Controls.Add($chkAuto)
New-Label $cardDisc 'Notes' 16 204 200 20 $F.Small $T.Dim | Out-Null;        $tbNotes = New-Input $cardDisc 16 224 528
$lblIdent = New-Label $cardDisc '' 16 286 528 46 $F.Small $T.Cyan

$tbPkg.Add_Leave({ $tbPkg.Text = ($tbPkg.Text -replace '[^A-Za-z0-9]+', '_').Trim('_') })
$tbTitle.Add_TextChanged({ if (-not $script:pkgEdited) { $tbPkg.Text = ($tbTitle.Text -replace '\(.*?\)', '' -replace '[^A-Za-z0-9]+', '_').Trim('_') } })
$tbPkg.Add_KeyDown({ $script:pkgEdited = $true })

# actions
$y = $top + 352
$btnIdentify = New-Btn $form 'IDENTIFY' $L $y 100 44 $T.Cyan
$btnImage = New-Btn $form 'IMAGE + VERIFY + EJECT' ($L + 108) $y 222 44 $T.Accent $true
$btnSalvage = New-Btn $form 'COPY FILES' ($L + 338) $y 110 44 $T.Warn
$btnFinish = New-Btn $form 'FINISH PKG' ($L + 456) $y 104 44 $T.Good

# live progress card
$y += 58
$cardProg = New-Card $form $L $y 560 236 'Live imaging'
$lblPct = New-Label $cardProg '--' 12 30 180 70 $F.Big $T.Text
$lblStage = New-Label $cardProg 'Idle' 196 34 352 48 $F.H2 $T.Text
$lblSub = New-Label $cardProg 'Insert a CD to begin.' 196 82 352 22 $F.Small $T.Dim
$discMap = New-Object Windows.Forms.Panel; $discMap.Location = '16,110'; $discMap.Size = '528,46'; $discMap.BackColor = $T.Card; Set-DoubleBuffer $discMap; $cardProg.Controls.Add($discMap)
# stat tiles
$tiles = @{}
$tx = 16
foreach ($k in @('Sector', 'Speed', 'ETA', 'SCSI errors', 'C2 errors')) {
    $p = New-Object Windows.Forms.Panel; $p.Location = "$tx,166"; $p.Size = '100,58'; $p.BackColor = $T.Input; $cardProg.Controls.Add($p)
    New-Label $p $k.ToUpper() 8 6 90 16 $F.Label $T.Dim | Out-Null
    $tiles[$k] = New-Label $p '-' 8 24 90 26 $F.H2 $T.Text
    $tx += 107
}

# status banner
$y += 248
$banner = New-Object Windows.Forms.Label; $banner.Location = "$L,$y"; $banner.Size = '560,64'; $banner.Font = $F.H2; $banner.TextAlign = 'MiddleCenter'; $banner.ForeColor = $T.Text; $form.Controls.Add($banner)
$banner.Tag = $T.Accent
$banner.Add_Paint({ param($s, $e) $c = $s.Tag; $e.Graphics.FillRectangle((New-Object Drawing.SolidBrush($c)), 0, 0, 5, $s.Height); $pen = New-Object Drawing.Pen([Drawing.Color]::FromArgb(120, $c)); $e.Graphics.DrawRectangle($pen, 0, 0, $s.Width - 1, $s.Height - 1) })

# ---- right column ----
$R = 600
$cardBadge = New-Card $form $R $top 760 120 'redump.org verification'
$lblBadge = New-Label $cardBadge 'No disc imaged yet this session' 16 34 660 30 $F.H2 $T.Dim
$lblBadgeSub = New-Label $cardBadge '58,837 IBM PC discs in the local redump.org database. A MATCH proves a bit-perfect copy.' 16 66 660 48 $F.Base $T.Text
$badgeDot = New-Object Windows.Forms.Panel; $badgeDot.Location = '700,40'; $badgeDot.Size = '40,40'; $badgeDot.BackColor = $T.Card; $badgeDot.Tag = $T.Edge; $cardBadge.Controls.Add($badgeDot)
$badgeDot.Add_Paint({ param($s, $e) $e.Graphics.SmoothingMode = 'AntiAlias'; $e.Graphics.FillEllipse((New-Object Drawing.SolidBrush($s.Tag)), 4, 4, 32, 32) })

$cardInv = New-Card $form $R ($top + 132) 760 226 'Inventory'
$lv = New-Object Windows.Forms.ListView; $lv.View = 'Details'; $lv.FullRowSelect = $true; $lv.Location = '16,38'; $lv.Size = '728,174'; $lv.BackColor = $T.Input; $lv.ForeColor = $T.Text; $lv.BorderStyle = 'None'; $lv.HeaderStyle = 'Nonclickable'; $lv.OwnerDraw = $true
foreach ($c in @(@('Package', 190), @('Disc', 50), @('Status', 190), @('redump.org', 110), @('Size', 90), @('Date', 95))) { [void]$lv.Columns.Add($c[0], $c[1]) }
$lv.Add_DrawColumnHeader({ param($s, $e) $e.Graphics.FillRectangle((New-Object Drawing.SolidBrush($T.Card)), $e.Bounds); $e.Graphics.DrawString($e.Header.Text.ToUpper(), $F.Label, (New-Object Drawing.SolidBrush($T.Dim)), $e.Bounds.X + 4, $e.Bounds.Y + 4) })
$lv.Add_DrawItem({ param($s, $e) $e.DrawDefault = $false })
$lv.Add_DrawSubItem({ param($s, $e)
    $bg = if ($e.ItemIndex % 2) { $T.Input } else { $T.Panel }
    $e.Graphics.FillRectangle((New-Object Drawing.SolidBrush($bg)), $e.Bounds)
    $col = $T.Text; $txt = $e.SubItem.Text
    if ($e.ColumnIndex -eq 2) { $col = if ($txt -match '^(VERIFIED|PROTECTED)$') { $T.Good } elseif ($txt -match 'ERRORS|PARTIAL') { $T.Warn } elseif ($txt -eq 'FAILED') { $T.Bad } else { $T.Dim } }
    if ($e.ColumnIndex -eq 3) { $col = if ($txt -eq 'MATCH') { $T.Good } elseif ($txt -match 'PARTIAL') { $T.Warn } else { $T.Dim } }
    $e.Graphics.DrawString($txt, $F.Base, (New-Object Drawing.SolidBrush($col)), $e.Bounds.X + 4, $e.Bounds.Y + 3)
})
$cardInv.Controls.Add($lv)

$cardTree = New-Card $form $R ($top + 370) 370 380 'Archive folder'
$tbRoot = New-Input $cardTree 16 38 338; $tbRoot.Text = $Cfg.archive_root
$btnBrowse = New-Btn $cardTree 'Browse' 16 68 80 28 $T.Dim
$btnSaveRoot = New-Btn $cardTree 'Use folder' 102 68 96 28 $T.Accent
$btnOpen = New-Btn $cardTree 'Explorer' 204 68 80 28 $T.Dim
$btnRefresh = New-Btn $cardTree 'Refresh' 290 68 64 28 $T.Dim
$btnBrowse.Font = $F.Small; $btnSaveRoot.Font = $F.Small; $btnOpen.Font = $F.Small; $btnRefresh.Font = $F.Small
$tree = New-Object Windows.Forms.TreeView; $tree.Location = '16,104'; $tree.Size = '338,240'; $tree.BackColor = $T.Input; $tree.ForeColor = $T.Text; $tree.BorderStyle = 'None'; $tree.LineColor = $T.Edge; $tree.Font = $F.Small; $cardTree.Controls.Add($tree)
$lblSize = New-Label $cardTree '' 16 350 338 22 $F.Small $T.Dim

$cardLog = New-Card $form ($R + 382) ($top + 370) 378 380 'Activity log'
$log = New-Object Windows.Forms.TextBox; $log.Multiline = $true; $log.ScrollBars = 'Vertical'; $log.ReadOnly = $true; $log.Location = '16,38'; $log.Size = '346,326'; $log.Font = $F.Mono; $log.BackColor = $T.Input; $log.ForeColor = C '#A7F3D0'; $log.BorderStyle = 'None'
$cardLog.Controls.Add($log)
function Log($m) { $log.AppendText("$(Get-Date -f HH:mm:ss)  $m`r`n") }

$btnEject = New-Btn $form 'EJECT' ($R + 640) ($top + 132 + 6) 110 26 $T.Warn
$btnEject.Font = $F.Small; $btnEject.BringToFront()

# --- helpers --------------------------------------------------------------------
function Fmt($b) { if ($b -ge 1GB) { '{0:N2} GB' -f ($b / 1GB) } elseif ($b -ge 1MB) { '{0:N1} MB' -f ($b / 1MB) } else { '{0:N0} KB' -f ($b / 1KB) } }
function Fill($node, $path, $depth) {
    foreach ($i in Get-ChildItem -LiteralPath $path -Force -EA 0 | Where-Object { $_.Name -notlike '.*' -and $_.Name -ne 'redumper' } | Sort-Object { -not $_.PSIsContainer }, Name) {
        if ($i.PSIsContainer) { $n = $node.Nodes.Add($i.Name); $n.Tag = $i.FullName; if ($depth -lt 3) { Fill $n $i.FullName ($depth + 1) } }
        else { $n = $node.Nodes.Add("$($i.Name)   $(Fmt $i.Length)"); $n.Tag = $i.FullName; $n.ForeColor = $T.Dim }
    }
}
function Refresh-Inventory {
    $lv.BeginUpdate(); $lv.Items.Clear()
    $csv = Join-Path $Cfg.archive_root 'INVENTORY.csv'
    if (Test-Path $csv) {
        foreach ($r in Import-Csv $csv) {
            $rd = if ($r.redump -match '^MATCH') { 'MATCH' } elseif ($r.redump -match 'PARTIAL') { 'PARTIAL' } elseif ($r.redump) { 'no match' } else { '-' }
            $it = New-Object Windows.Forms.ListViewItem($r.software_package)
            [void]$it.SubItems.Add($r.disc_number); [void]$it.SubItems.Add($r.verification_status); [void]$it.SubItems.Add($rd)
            [void]$it.SubItems.Add($(if ($r.image_size_bytes) { Fmt ([double]$r.image_size_bytes) } else { '' })); [void]$it.SubItems.Add(($r.imaging_date -split '[ T]')[0])
            [void]$lv.Items.Add($it)
        }
    }
    $lv.EndUpdate()
}
function Refresh-Tree {
    $tree.BeginUpdate(); $tree.Nodes.Clear()
    $r = $tree.Nodes.Add("Images   $($Cfg.archive_root)"); $r.Tag = $Cfg.archive_root
    Fill $r $Cfg.archive_root 0; $r.Expand(); foreach ($n in $r.Nodes) { $n.Expand() }
    $fr = Files-Root
    if (Test-Path $fr) { $r2 = $tree.Nodes.Add("Files   $fr"); $r2.Tag = $fr; Fill $r2 $fr 0; $r2.Expand() }
    $tree.EndUpdate()
    $sum = (Get-ChildItem $Cfg.archive_root -Recurse -File -Include *.iso, *.bin -EA 0 | Measure-Object Length -Sum).Sum
    $free = (Get-PSDrive ($Cfg.archive_root.Substring(0, 1))).Free
    $lblSize.Text = "Images $(Fmt ([double]$sum))   |   Free $(Fmt ([double]$free))"
    Refresh-Inventory
}
$tree.Add_NodeMouseDoubleClick({ param($s, $e) if ($e.Node.Tag -and (Test-Path $e.Node.Tag)) { Start-Process explorer.exe "/select,`"$($e.Node.Tag)`"" } })

# --- disc map ---------------------------------------------------------------------
$script:tracks = @(); $script:total = 0; $script:lba = 0; $script:errs = 0
function Load-Tracks($pkg, $disc) {
    $script:tracks = @(); $script:total = 0
    $logf = Join-Path $Cfg.archive_root ("{0}\Disc_{1:D2}\imaging.log" -f $pkg, [int]$disc)
    if (-not (Test-Path $logf)) { return }
    $cur = $null
    foreach ($ln in Get-Content $logf) {
        if ($ln -match '^\s*track (\d+|AA) \{\s*(data|audio)') { $cur = @{ n = $Matches[1]; kind = $Matches[2] } }
        elseif ($cur -and $ln -match 'index 01 \{ LBA:\s*(-?\d+)') {
            if ($cur.n -eq 'AA') { $script:total = [int]$Matches[1] } else { $cur.start = [int]$Matches[1]; $script:tracks += $cur }
            $cur = $null
        }
    }
}
$discMap.Add_Paint({ param($s, $e)
    $g = $e.Graphics; $w = $s.Width; $h = $s.Height - 16
    $g.FillRectangle((New-Object Drawing.SolidBrush($T.Input)), 0, 0, $w, $h)
    if ($script:total -le 0 -or $script:tracks.Count -eq 0) {
        $done = [int]($w * $prog_val / 100); if ($done -gt 0) { $br = New-Object Drawing.Drawing2D.LinearGradientBrush((New-Object Drawing.Rectangle(0, 0, [Math]::Max(1, $done), $h)), $T.Accent, $T.Accent2, 0.0); $g.FillRectangle($br, 0, 0, $done, $h) }
        $g.DrawString('Disc map appears once the table of contents is read', $F.Small, (New-Object Drawing.SolidBrush($T.Dim)), 4, $h + 1); return
    }
    for ($i = 0; $i -lt $script:tracks.Count; $i++) {
        $trk = $script:tracks[$i]; $end = if ($i + 1 -lt $script:tracks.Count) { $script:tracks[$i + 1].start } else { $script:total }
        $x0 = [int]($w * [Math]::Max(0, $trk.start) / $script:total); $x1 = [int]($w * $end / $script:total)
        $base = if ($trk.kind -eq 'data') { $T.Data } else { $T.Audio }
        $g.FillRectangle((New-Object Drawing.SolidBrush([Drawing.Color]::FromArgb(45, $base))), $x0, 0, $x1 - $x0, $h)
        $rd = [Math]::Min($x1, [int]($w * $script:lba / $script:total))
        if ($rd -gt $x0) { $g.FillRectangle((New-Object Drawing.SolidBrush($base)), $x0, 0, $rd - $x0, $h) }
        $g.FillRectangle((New-Object Drawing.SolidBrush($T.Card)), $x1 - 1, 0, 2, $h)
        if ($x1 - $x0 -gt 22) { $g.DrawString($trk.n.TrimStart('0'), $F.Small, (New-Object Drawing.SolidBrush($T.Dim)), $x0 + 2, $h + 1) }
    }
    if ($script:lba -gt 0 -and $script:lba -lt $script:total) { $hx = [int]($w * $script:lba / $script:total); $g.FillRectangle((New-Object Drawing.SolidBrush([Drawing.Color]::White)), $hx - 1, 0, 2, $h) }
    $g.DrawString('DATA', $F.Label, (New-Object Drawing.SolidBrush($T.Data)), $w - 90, $h + 1); $g.DrawString('AUDIO', $F.Label, (New-Object Drawing.SolidBrush($T.Audio)), $w - 48, $h + 1)
})
$prog_val = 0

# --- behaviour ----------------------------------------------------------------
$script:job = $null; $script:jobPkg = ''; $script:jobDisc = 0; $script:currentPkg = ''; $script:lastMedia = $null; $script:pkgEdited = $false
$script:samples = New-Object Collections.Queue

function Media-Info {
    [pscustomobject]@{ Name = $MediaState.Name; Fw = $MediaState.Fw; Loaded = $MediaState.Loaded; Label = $MediaState.Label
                       Stale = (((Get-Date) - $MediaState.Updated).TotalSeconds -gt 25) }
}
function Set-Banner($text, $color = $T.Accent) { $banner.Text = $text; $banner.Tag = $color; $banner.BackColor = [Drawing.Color]::FromArgb(28, $color); $banner.Invalidate() }
function Set-Badge($state, $text, $sub) {
    $c = switch ($state) { 'MATCH' { $T.Good } 'PARTIAL' { $T.Warn } 'NONE' { $T.Bad } default { $T.Edge } }
    $lblBadge.Text = $text; $lblBadge.ForeColor = $(if ($state -eq 'IDLE') { $T.Dim } else { $c }); $lblBadgeSub.Text = $sub; $badgeDot.Tag = $c; $badgeDot.Invalidate()
}
function Set-Busy($busy) { foreach ($b in @($btnImage, $btnEject, $btnFinish, $btnIdentify, $btnSalvage)) { $b.Enabled = -not $busy; if ($busy) { $b.ForeColor = $T.Dim } } }
function Reset-Live { $script:lba = 0; $script:samples.Clear(); $script:prog_val = 0; $lblPct.Text = '0%'; foreach ($k in $tiles.Keys) { $tiles[$k].Text = '-'; $tiles[$k].ForeColor = $T.Text } }

function Identify {
    if ($script:inPy) { return }
    Log 'Identifying disc...'; $lblStage.Text = 'Identifying disc'; $lblSub.Text = 'Reading volume info, executables and redump.org candidates'; $form.Refresh()
    $out = Run-Py @('inspect')
    try { $j = $out | ConvertFrom-Json } catch { Log "Identify failed: $out"; $lblStage.Text = 'Identify failed'; return }
    if ($j.error) { Log $j.error; $lblStage.Text = 'Identify failed'; $lblSub.Text = $j.error; return }
    $script:pkgEdited = $false
    $tbTitle.Text = $j.suggested_title; $tbPkg.Text = $j.suggested_package
    $n = if ($j.label_disc_hint) { $j.label_disc_hint } else { $j.next_disc }
    $numDisc.Value = [Math]::Max(1, [Math]::Min(20, $n))
    $lblIdent.Text = "$($j.volume.label)  |  $($j.volume.filesystem)  |  $($j.file_count) files, $(Fmt ([double]$j.content_bytes))`r`n" + (($j.exe_versioninfo | Select-Object -First 1) -join '')
    Log "Suggested: $($j.suggested_title) -> $($j.suggested_package), disc $($numDisc.Value)"
    if ($j.redump_candidates) { Log ("redump.org: " + ($j.redump_candidates -join ' | ')); Set-Badge 'IDLE' ("In database: " + ($j.redump_candidates | Select-Object -First 1)) 'This title exists on redump.org. After imaging, every track is checked against it.' }
    $lblStage.Text = 'Ready to image'; $lblSub.Text = 'Check the title and disc number.'
    if ($script:currentPkg -and $j.suggested_package -ne $script:currentPkg) { Set-Banner "Looks like a DIFFERENT package ($($j.suggested_package)). Finish '$($script:currentPkg)' first." $T.Bad }
    else { Set-Banner "Check title and disc number, then press IMAGE." $T.Accent }
}

function Start-Image {
    if ($script:job -and -not $script:job.HasExited) { return }
    if (-not $tbTitle.Text -or -not $tbPkg.Text) { [Windows.Forms.MessageBox]::Show('Enter a title and package folder first.') | Out-Null; return }
    $script:jobPkg = $tbPkg.Text; $script:jobDisc = [int]$numDisc.Value; $script:currentPkg = $tbPkg.Text
    $out = Join-Path $AppDir 'last_run.txt'
    Remove-Item (Join-Path $Cfg.archive_root '.progress') -EA 0
    $sub = $(if ($Cfg.read_mode -eq 'standard') { 'standard' } else { 'image' })
    $a = @('-u', "`"$Script`"", $sub, '--package', "`"$($tbPkg.Text)`"", '--disc', $numDisc.Value, '--title', "`"$($tbTitle.Text -replace '"', "'")`"", '--kind', "`"$($cbKind.Text)`"", '--notes', "`"$($tbNotes.Text -replace '"', "'")`"", '--format', $FmtArg[$cbFmt.SelectedIndex]) + $(if ($chkDeep.Checked) { @('--deep') } else { @() }) + $(if ($script:forceNext) { @('--force') } else { @() })
    if ($script:forceNext) { Log 'Drive health check overridden for this disc (you pressed IMAGE again).' }
    $script:forceNext = $false
    $script:job = Start-Process $Py -ArgumentList $a -WindowStyle Hidden -PassThru -RedirectStandardOutput $out -RedirectStandardError (Join-Path $AppDir 'last_run_err.txt')
    $script:attached = $false; Reset-Live; $script:tracks = @(); $script:total = 0
    Log "Imaging $($tbPkg.Text) disc $($numDisc.Value) (pid $($script:job.Id))"
    Set-Banner "Imaging $($tbPkg.Text) Disc $($numDisc.Value).  Do not eject." $T.Accent
    $lblStage.Text = 'Drive health check'; $lblSub.Text = "Output: $($cbFmt.Text)$(if ($chkDeep.Checked) { '  |  deep recovery on' })"
    Set-Badge 'IDLE' 'Waiting for image...' 'Every track will be compared with redump.org after the read.'
    Set-Busy $true
}

function Start-Salvage {
    if ($script:job -and -not $script:job.HasExited) { return }
    if (-not $tbTitle.Text -or -not $tbPkg.Text) { [Windows.Forms.MessageBox]::Show('Enter a title and package folder first.') | Out-Null; return }
    $script:jobPkg = $tbPkg.Text; $script:jobDisc = [int]$numDisc.Value; $script:currentPkg = $tbPkg.Text
    $out = Join-Path $AppDir 'last_run.txt'
    Remove-Item (Join-Path $Cfg.archive_root '.progress') -EA 0
    $a = @('-u', "`"$Script`"", 'salvage', '--package', "`"$($tbPkg.Text)`"", '--disc', $numDisc.Value, '--title', "`"$($tbTitle.Text -replace '"', "'")`"", '--kind', "`"$($cbKind.Text)`"", '--notes', "`"$($tbNotes.Text -replace '"', "'")`"")
    $script:job = Start-Process $Py -ArgumentList $a -WindowStyle Hidden -PassThru -RedirectStandardOutput $out -RedirectStandardError (Join-Path $AppDir 'last_run_err.txt')
    $script:attached = $false; Reset-Live; $script:tracks = @(); $script:total = 0
    Log "Copying files from $($tbPkg.Text) disc $($numDisc.Value) (pid $($script:job.Id))"
    Set-Banner "Copying every readable file from $($tbPkg.Text) Disc $($numDisc.Value).  Do not eject." $T.Warn
    $lblStage.Text = 'Copying files'; $lblSub.Text = "To $(Files-Root)"
    Set-Busy $true
}

function Job-Finished {
    $out = Get-Content (Join-Path $AppDir 'last_run.txt') -Raw -EA 0
    $err = Get-Content (Join-Path $AppDir 'last_run_err.txt') -Raw -EA 0
    $status = 'UNKNOWN'; $rd = ''
    if ($out -match 'RESULT (\{.*\})') { $r = $Matches[1] | ConvertFrom-Json; $status = $r.verification_status; $rd = "$($r.redump)"; Log "Result: $status  $($r.image_filename)"; Log "redump.org: $rd"; if ($r.notes) { Log "Notes: $($r.notes)" } }
    elseif ($out -match 'DRIVE_HOT ([^\r\n;]*)') {
        Log "Drive watchdog stopped imaging: $($Matches[1])"
        Set-Banner "Drive problem: $($Matches[1]). Eject and let it cool 15-20 min. Or press IMAGE again to image anyway." $T.Bad
        $lblStage.Text = 'Stopped: drive overheating?'; $script:forceNext = $true; Set-Busy $false; $script:job = $null; return }
    elseif ($out -match 'DRIVE_SLOW ([^\r\n]*)') { Log "Drive health check failed: $($Matches[1])"; Set-Banner "Drive is reading too slowly ($(($Matches[1] -split ';')[0])). Clean the disc or restart, then press IMAGE again." $T.Bad; $lblStage.Text = 'Stopped: drive too slow'; Set-Busy $false; $script:job = $null; return }
    elseif ($out -match 'EXISTS') { Log $out; Set-Banner 'An image for this disc number already exists. Nothing was overwritten.' $T.Bad }
    elseif ($script:attached) {
        $r = Import-Csv (Join-Path $Cfg.archive_root 'INVENTORY.csv') | Where-Object { $_.software_package -eq $script:jobPkg -and [int]$_.disc_number -eq $script:jobDisc } | Select-Object -Last 1
        if ($r) { $status = $r.verification_status; $rd = "$($r.redump)"; Log "Result: $status  $($r.image_filename)" }
    }
    elseif ($out -match 'SALVAGE (\{.*\})') { $status = 'FILES_ONLY' }
    else { Log "Imaging ended unexpectedly: $out $err" }
    if ($out -match 'SALVAGE (\{.*\})') {
        $sv = $Matches[1] | ConvertFrom-Json
        Log "Files: $($sv.summary)"
        $script:salvageMsg = if ($sv.complete) { "All $($sv.files) files copied complete." } else { "$($sv.incomplete) of $($sv.files) files incomplete (saved as .INCOMPLETE)." }
    } else { $script:salvageMsg = '' }
    $script:prog_val = 100; $lblPct.Text = '100%'; $script:lba = $script:total; $discMap.Invalidate()
    if ($rd -match '^MATCH') { Set-Badge 'MATCH' 'MATCH  -  bit-perfect copy' $rd }
    elseif ($rd -match 'PARTIAL (.+?): (\d+)/(\d+) tracks match after offset ([+-]?\d+); not matching: (.*)$') {
        $bad = ([regex]::Matches($Matches[5], 'Track (\d+)') | ForEach-Object { 'track ' + [int]$_.Groups[1].Value }) -join ', '
        Set-Badge 'PARTIAL' "PARTIAL MATCH  -  $($Matches[2]) of $($Matches[3]) tracks" "Matches '$($Matches[1])' on redump.org (audio offset $($Matches[4])). Different: $bad. Usually a scratch or a sector this drive cannot read." }
    elseif ($rd -match 'PARTIAL') { Set-Badge 'PARTIAL' 'PARTIAL MATCH' $rd }
    elseif ($rd) { Set-Badge 'NONE' 'Not matched' $rd }
    $lblStage.Text = "Finished: $status"; $lblSub.Text = ''
    if ($status -ne 'UNKNOWN') {
        Log 'Ejecting...'; $e = Run-Py @('eject'); Log $e.Trim()
        $color = if ($status -match '^(VERIFIED|PROTECTED)$') { $T.Good } else { $T.Warn }
        if ($status -eq 'FILES_ONLY') { $color = $T.Warn }
        Set-Banner "Disc $($script:jobDisc) of $($script:jobPkg): $status. $($script:salvageMsg)  Insert the next CD, or FINISH PKG." $color
        $numDisc.Value = [Math]::Min(20, $script:jobDisc + 1)
    }
    Set-Busy $false
    $script:job = $null; $script:attached = $false; Refresh-Tree
}

function Update-Progress {
    $warn = Get-Content (Join-Path $Cfg.archive_root '.drivewarn') -Raw -EA 0
    if ($warn) { if (-not $script:warned) { Log "Drive watchdog: $warn"; $script:warned = $true }; Set-Banner "$warn  Imaging continues; let it cool after this disc." $T.Warn }
    elseif ($script:warned) { $script:warned = $false; Set-Banner "Imaging $($script:jobPkg) Disc $($script:jobDisc).  Do not eject." $T.Accent }
    $line = Get-Content (Join-Path $Cfg.archive_root '.progress') -Raw -EA 0
    if (-not $line) { return }
    if ($script:tracks.Count -eq 0) { Load-Tracks $script:jobPkg $script:jobDisc }
    if ($line -match '\[\s*(\d+)%\].*?LBA:\s*(-?\d+)/(\d+).*?SCSIs?:\s*(\d+).*?C2s?:\s*(\d+)') {
        $pct = [int]$Matches[1]; $script:lba = [int]$Matches[2]; $tot = [int]$Matches[3]; $sc = [int]$Matches[4]; $c2 = [int]$Matches[5]
        if ($script:total -le 0) { $script:total = $tot }
        $script:prog_val = $pct; $lblPct.Text = "$pct%"
        $now = Get-Date; $script:samples.Enqueue(@($now, $script:lba)); while ($script:samples.Count -gt 15) { [void]$script:samples.Dequeue() }
        $first = $script:samples.Peek(); $dt = ($now - $first[0]).TotalSeconds
        if ($dt -gt 3) {
            $rate = ($script:lba - $first[1]) / $dt
            $tiles['Speed'].Text = '{0:N1}x' -f ($rate / 75)
            $tiles['Speed'].ForeColor = $(if ($rate -lt 75) { $T.Bad } else { $T.Text })
            $tiles['ETA'].Text = $(if ($rate -gt 1) { $s = ($tot - $script:lba) / $rate; if ($s -gt 5940) { '{0:N0} h' -f ($s / 3600) } else { '{0}:{1:D2}' -f [int][Math]::Floor($s / 60), [int]($s % 60) } } else { 'stalled' })
        }
        $tiles['Sector'].Text = '{0:N0}' -f $script:lba
        $tiles['SCSI errors'].Text = "$sc"; $tiles['SCSI errors'].ForeColor = $(if ($sc) { $T.Bad } else { $T.Good })
        $tiles['C2 errors'].Text = "$c2"; $tiles['C2 errors'].ForeColor = $(if ($c2) { $T.Warn } else { $T.Good })
        $lblStage.Text = 'Reading disc'; $lblSub.Text = "{0:N0} of {1:N0} sectors" -f $script:lba, $tot
        $discMap.Invalidate()
    } elseif ($line -match 'STAGE Copying files (\d+)%: (.*)') {
        $script:prog_val = [int]$Matches[1]; $lblPct.Text = "$($Matches[1])%"; $lblStage.Text = 'Copying files'; $lblSub.Text = $Matches[2]; $discMap.Invalidate()
    } elseif ($line -match 'STAGE (.*)') {
        $st = $Matches[1].Trim(); $lblStage.Text = $st
        if ($st -match '^Drive health') { $lblSub.Text = 'Test-reading the disc before the full dump' }
        else { $lblSub.Text = 'Read complete. Finishing up.'; $script:lba = $script:total; $discMap.Invalidate() }
    }
}

# remote control: an assistant (or script) drops a JSON command file; the app performs it visibly
$CmdFile = Join-Path $AppDir 'gui_command.json'
function Check-Command {
    if (-not (Test-Path $CmdFile)) { return }
    try { $c = Get-Content $CmdFile -Raw | ConvertFrom-Json } catch { return }
    Remove-Item $CmdFile -EA 0
    Log "Remote command: $($c.action)"
    switch ($c.action) {
        'identify' { Identify }
        'image' {
            if ($c.title) { $script:pkgEdited = $true; $tbTitle.Text = $c.title }
            if ($c.package) { $tbPkg.Text = $c.package }
            if ($c.disc) { $numDisc.Value = [int]$c.disc }
            if ($c.kind) { $cbKind.Text = $c.kind }
            if ($c.notes) { $tbNotes.Text = $c.notes }
            if ($c.format) { $ix = [array]::IndexOf($FmtArg, $c.format); if ($ix -ge 0) { $cbFmt.SelectedIndex = $ix } }
            if ($null -ne $c.deep) { $chkDeep.Checked = [bool]$c.deep }
            if ($c.force) { $script:forceNext = $true }
            $form.Refresh(); Start-Sleep 2; $btnImage.PerformClick()
        }
        'finish' { if ($c.package) { $tbPkg.Text = $c.package }; $btnFinish.PerformClick() }
        'salvage' {
            if ($c.title) { $script:pkgEdited = $true; $tbTitle.Text = $c.title }
            if ($c.package) { $tbPkg.Text = $c.package }
            if ($c.disc) { $numDisc.Value = [int]$c.disc }
            $form.Refresh(); Start-Sleep 2; $btnSalvage.PerformClick()
        }
        'eject' { $btnEject.PerformClick() }
        'message' { Set-Banner $c.text $(if ($c.color -eq 'red') { $T.Bad } elseif ($c.color -eq 'green') { $T.Good } elseif ($c.color -eq 'yellow') { $T.Warn } else { $T.Accent }) }
    }
}

$timer = New-Object Windows.Forms.Timer; $timer.Interval = 1500
$timer.Add_Tick({
    if ($script:inPy) { return }   # a helper call is running; DoEvents keeps painting, do not re-enter
    if (-not $script:job) { Check-Command }
    if ($script:job) {
        Update-Progress
        if ($script:job.HasExited) { Job-Finished }
        return
    }
    $m = Media-Info
    if ($m.Stale) {
        $pillDrive.Text = "$($Cfg.drive)   DRIVE NOT RESPONDING"; $pillDrive.ForeColor = $T.Bad
        if (-not $script:staleShown) { $script:staleShown = $true; Log 'Drive is not answering status requests (hung or overheating?).'; Set-Banner 'The CD drive is not responding. Eject, let it cool 15-20 min (full shut down if it stays stuck).' $T.Bad }
        return
    }
    if ($script:staleShown) { $script:staleShown = $false; Log 'Drive is answering again.' }
    $pillDrive.Text = "$($Cfg.drive)   $($m.Name)   fw $($m.Fw)      " + $(if ($m.Loaded) { "DISC:  $($m.Label)" } else { 'NO DISC' })
    $pillDrive.ForeColor = $(if ($m.Loaded) { $T.Good } else { $T.Dim })
    if ($m.Loaded -ne $script:lastMedia) {
        if ($m.Loaded -and $chkAuto.Checked -and $null -ne $script:lastMedia) { Identify }
        if (-not $m.Loaded) { Set-Banner $(if ($script:currentPkg) { "Insert the next CD for $($script:currentPkg), or press FINISH PACKAGE." } else { 'Insert the first CD of a software package.' }) $T.Accent }
    }
    $script:lastMedia = $m.Loaded
})

$btnBrowse.Add_Click({ $d = New-Object Windows.Forms.FolderBrowserDialog; $d.SelectedPath = $tbRoot.Text; if ($d.ShowDialog() -eq 'OK') { $tbRoot.Text = $d.SelectedPath } })
$btnSaveRoot.Add_Click({
    if ($script:job) { [Windows.Forms.MessageBox]::Show('Wait until the current disc finishes.') | Out-Null; return }
    if (-not (Test-Path $tbRoot.Text)) { New-Item -ItemType Directory -Force $tbRoot.Text | Out-Null }
    $Cfg.archive_root = $tbRoot.Text; Save-Config $Cfg; Log "Archive folder set to $($tbRoot.Text)"; Refresh-Tree
})
$btnOpen.Add_Click({ Start-Process explorer.exe $Cfg.archive_root })
$btnIdentify.Add_Click({ Identify })
$btnImage.Add_Click({ Start-Image })
$btnSalvage.Add_Click({ Start-Salvage })
$btnEject.Add_Click({ if (-not $script:job) { Log (Run-Py @('eject')).Trim() } })
$btnRefresh.Add_Click({ Refresh-Tree })
$btnFinish.Add_Click({
    if (-not $tbPkg.Text) { return }
    $r = Run-Py @('finish', '--package', $tbPkg.Text); Log $r.Trim()
    Set-Banner "$($tbPkg.Text) is complete. Insert the first CD of the next package." $T.Good
    $script:currentPkg = ''; $tbTitle.Text = ''; $tbPkg.Text = ''; $tbNotes.Text = ''; $numDisc.Value = 1; Refresh-Tree
})
$form.Add_FormClosing({ param($s, $e) if ($script:job -and -not $script:job.HasExited) { if ([Windows.Forms.MessageBox]::Show('A disc is still being imaged. It will keep running in the background. Close the window anyway?', 'CD Archive Station', 'YesNo') -ne 'Yes') { $e.Cancel = $true } } })

# attach to an imaging run that was started outside the app
$running = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'cdarchive\.py.*\s(image|salvage)\s' } | Select-Object -First 1
if ($running) {
    $script:job = Get-Process -Id $running.ProcessId; $script:attached = $true
    Remove-Item (Join-Path $AppDir 'last_run.txt') -EA 0
    if ($running.CommandLine -match '--package\s+"?([^"\s]+)') { $script:jobPkg = $Matches[1]; $script:currentPkg = $Matches[1]; $tbPkg.Text = $Matches[1] }
    if ($running.CommandLine -match '--disc\s+(\d+)') { $script:jobDisc = [int]$Matches[1] }
    Set-Banner "Imaging $($script:jobPkg) Disc $($script:jobDisc).  Do not eject." $T.Accent
    Set-Busy $true; Log "Attached to running imaging job (pid $($running.ProcessId))"
} else { Set-Banner 'Insert the first CD of a software package.' $T.Accent }

Refresh-Tree
$timer.Start()
[void]$form.ShowDialog()
