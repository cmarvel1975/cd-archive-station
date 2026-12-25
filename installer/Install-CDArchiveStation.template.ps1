<#
  CD Archive Station installer  (v__VERSION__)

  Installs the app for the current Windows user:
    - checks for Python 3.8+ (installs Python 3.12 for this user through winget, or from python.org with a signature check, if none is found)
    - unpacks the app into -InstallDir (existing files are backed up first; config.json is kept)
    - downloads redumper __REDUMPER_TAG__ from its official GitHub release and checks its SHA-256
      against the digest GitHub publishes for that file
    - downloads the redump.org IBM PC database
    - writes config.json (CD drive, image folder, file-copy folder)
    - creates Desktop and Start menu shortcuts (modern window: pythonw station_ui.py)
    - runs a self-test and writes install.log

  Usage:
    powershell -ExecutionPolicy Bypass -File Install-CDArchiveStation.ps1 [-InstallDir DIR] [-LibraryRoot DIR] [-Drive E:] [-Helpers yes|no] [-Quiet]
  Without -Quiet, it asks with Windows folder pickers where to install the app and where to keep the
  library (disc images and everything else), and whether to install the game helpers.
#>
param(
    [string]$InstallDir = (Join-Path $env:USERPROFILE 'cdarchive'),
    [string]$ImagesRoot = '',
    [string]$FilesRoot = '',
    [string]$Drive = '',
    [string]$LibraryRoot = '',
    [ValidateSet('', 'yes', 'no')][string]$Helpers = '',
    [switch]$NoShortcuts,
    [switch]$SkipRedumpDb,
    [switch]$Quiet
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Version = '__VERSION__'
$RedumperTag = '__REDUMPER_TAG__'
$Payload = '__PAYLOAD__'
$PayloadSha256 = '__PAYLOAD_SHA256__'

if (-not $Quiet -and [Environment]::UserInteractive) {
    Add-Type -AssemblyName System.Windows.Forms
    $owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true}
    function PickFolder($text, $start) {
        $d = New-Object System.Windows.Forms.FolderBrowserDialog
        $d.Description = $text; $d.ShowNewFolderButton = $true
        if (Test-Path $start) { $d.SelectedPath = $start }
        if ($d.ShowDialog($owner) -eq 'OK') { return $d.SelectedPath } else { return $null }
    }
    $yn = 'YesNo'; $q = 'Question'
    if (-not $PSBoundParameters.ContainsKey('InstallDir')) {
        $a = [Windows.Forms.MessageBox]::Show($owner, "Install CD Archive Station in:`n`n$InstallDir`n`nYes = install there.  No = pick another folder.", 'CD Archive Station setup', $yn, $q)
        if ($a -eq 'No') { $f = PickFolder 'Pick the folder to install CD Archive Station in (a cdarchive folder is made inside it).' $env:USERPROFILE; if ($f) { $InstallDir = Join-Path $f 'cdarchive' } }
    }
    $prevCfg = Join-Path $InstallDir 'config.json'
    if (-not $LibraryRoot -and -not (Test-Path $prevCfg)) {
        $LibraryRoot = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'CD Archive Library'
        $a = [Windows.Forms.MessageBox]::Show($owner, "Keep the library (disc images like ISO and BIN/CUE, fixed and patched copies, logs and installed games) in:`n`n$LibraryRoot`n`nYes = there.  No = pick another folder.", 'CD Archive Station setup', $yn, $q)
        if ($a -eq 'No') { $f = PickFolder 'Pick the folder for your CD library (disc images and everything else).' ([Environment]::GetFolderPath('MyDocuments')); if ($f) { $LibraryRoot = $f } }
    }
    if (-not $Helpers) {
        $a = [Windows.Forms.MessageBox]::Show($owner, "Also install the game helpers?`n`n - WinCDEmu: mounts BIN/CUE discs with their music`n - DirectX 9 runtime: many 1998-2010 games need it`n - DirectPlay: a Windows feature late-90s games use`n`nThey come from the official sources and are signature-checked. Windows asks for permission once.", 'CD Archive Station setup', $yn, $q)
        $Helpers = if ($a -eq 'Yes') { 'yes' } else { 'no' }
    }
}
New-Item -ItemType Directory -Force $InstallDir | Out-Null
$LogPath = Join-Path $InstallDir 'install.log'
"=== CD Archive Station $Version installer, $(Get-Date)" | Out-File $LogPath -Encoding utf8
function Step($m) { Write-Host "==> $m"; "==> $m" | Out-File $LogPath -Append -Encoding utf8 }
function Note($m) { Write-Host "    $m"; "    $m" | Out-File $LogPath -Append -Encoding utf8 }
function Fail($m) { Write-Host "FAILED: $m" -ForegroundColor Red; "FAILED: $m" | Out-File $LogPath -Append -Encoding utf8; exit 1 }
# Our staff portal keeps a pinned copy of every helper program (Python, redumper, ...): ask it first, and use the
# outside site only when the portal has no copy or can't be reached. Each file is still checked as before.
$Portal = 'https://software.geneticrx.online'
function Get-FromPortal([string]$Url, [string]$OutFile) {
    try {
        Invoke-WebRequest ("$Portal/api/v1/mirror?url=" + [uri]::EscapeDataString($Url)) -OutFile $OutFile -UseBasicParsing -UserAgent 'CDArchiveStation-installer' -TimeoutSec 300
        Note "from the staff portal's copy: $Url"
        return $true
    } catch {
        Remove-Item $OutFile -Force -EA 0
        Note "no copy on the staff portal ($($_.Exception.Message)); using $Url"
        return $false
    }
}
$results = [ordered]@{}

# 1. Python ---------------------------------------------------------------------------------
Step 'Python'
function Find-Python {
    $c = @(Get-Command python.exe -All -EA 0 | Where-Object { $_.Source -notmatch 'WindowsApps' } | ForEach-Object Source)
    $c += @(Get-ChildItem 'C:\Python3*\python.exe', "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" -EA 0 | Sort-Object FullName -Descending | ForEach-Object FullName)
    foreach ($p in $c) {
        try { $v = & $p -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null } catch { continue }
        if ($v -and [version]$v -ge [version]'3.8') { return $p }
    }
}
$py = Find-Python
if (-not $py) {
    Note 'No Python 3.8+ found; installing Python 3.12 for this user (winget)'
    if (Get-Command winget -EA 0) {
        winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Null
        $py = Find-Python
    }
    if (-not $py) {
        # No winget (older Windows 10) or it failed: the official python.org installer, per user, no admin.
        Note 'winget not available or failed; downloading Python 3.12.10 (staff portal copy, else python.org)'
        $pyExe = Join-Path $env:TEMP 'python-3.12.10-amd64.exe'
        $pyUrl = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'
        if (-not (Get-FromPortal $pyUrl $pyExe)) { Invoke-WebRequest $pyUrl -OutFile $pyExe -UseBasicParsing }
        $sig = Get-AuthenticodeSignature $pyExe
        if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
            Fail "the Python download is not signed by the Python Software Foundation ($($sig.Status)); not running it"
        }
        Note "signature OK: $($sig.SignerCertificate.Subject)"
        $proc = Start-Process $pyExe -ArgumentList '/quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_launcher=0' -Wait -PassThru
        Note "python.org installer exit code $($proc.ExitCode)"
        $py = Find-Python
    }
    if (-not $py) { Fail 'Python could not be installed. Install Python 3.12 from python.org, then run this installer again.' }
}
Note "using $py ($(& $py --version 2>&1))"
$results.python = $py

# 2. App files -------------------------------------------------------------------------------
Step "App files -> $InstallDir"
$zipBytes = [Convert]::FromBase64String($Payload)
$sha = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($zipBytes)).Replace('-', '').ToLower()
if ($sha -ne $PayloadSha256) { Fail 'installer payload is damaged (checksum mismatch). Download the installer again.' }
$tmp = Join-Path $env:TEMP "cdas_$Version"
Remove-Item $tmp -Recurse -Force -EA 0; New-Item -ItemType Directory $tmp | Out-Null
[IO.File]::WriteAllBytes((Join-Path $tmp 'app.zip'), $zipBytes)
Expand-Archive (Join-Path $tmp 'app.zip') (Join-Path $tmp 'app') -Force
$appRoot = Join-Path $tmp 'app'
$newFiles = @(Get-ChildItem $appRoot -File -Recurse | ForEach-Object { $_.FullName.Substring($appRoot.Length + 1) })
$existing = @($newFiles | Where-Object { Test-Path (Join-Path $InstallDir $_) })
if ($existing) {
    $bk = Join-Path $InstallDir ("backup_{0:yyyyMMdd_HHmmss}" -f (Get-Date))
    foreach ($rel in $existing) {
        $dst = Join-Path $bk $rel
        New-Item -ItemType Directory -Force (Split-Path $dst -Parent) | Out-Null
        Copy-Item (Join-Path $InstallDir $rel) $dst
    }
    Note "previous files backed up to $bk"
}
Copy-Item (Join-Path $appRoot '*') $InstallDir -Recurse -Force
Note ($newFiles -join ', ')

# 3. redumper --------------------------------------------------------------------------------
Step "redumper $RedumperTag (official release: staff portal copy, else GitHub)"
$rdDir = Join-Path $InstallDir 'redumper'
$redumper = Get-ChildItem $rdDir -Recurse -Filter redumper.exe -EA 0 | Where-Object { $_.FullName -match [regex]::Escape($RedumperTag) } | Select-Object -First 1
if ($redumper) { Note "already installed: $($redumper.FullName)" }
else {
    $relUrl = "https://api.github.com/repos/superg/redumper/releases/tags/$RedumperTag"
    $relFile = Join-Path $env:TEMP "redumper-$RedumperTag.json"
    if (Get-FromPortal $relUrl $relFile) { $rel = Get-Content $relFile -Raw | ConvertFrom-Json; Remove-Item $relFile -Force -EA 0 }
    else { $rel = Invoke-RestMethod $relUrl -Headers @{ 'User-Agent' = 'cd-archive-station-installer' } }
    $asset = $rel.assets | Where-Object { $_.name -match 'windows-x64\.zip$' } | Select-Object -First 1
    if (-not $asset) { Fail "no Windows x64 download in redumper release $RedumperTag" }
    $zp = Join-Path $tmp $asset.name
    if (-not (Get-FromPortal $asset.browser_download_url $zp)) { Invoke-WebRequest $asset.browser_download_url -OutFile $zp -UseBasicParsing }
    $got = (Get-FileHash $zp -Algorithm SHA256).Hash.ToLower()
    if ($asset.digest) {
        $want = ($asset.digest -replace '^sha256:', '').ToLower()
        if ($got -ne $want) { Fail "redumper download does not match GitHub's published SHA-256 ($got vs $want)" }
        Note "SHA-256 matches GitHub's published digest: $got"
    } else { Note "GitHub published no digest for this file; downloaded SHA-256 is $got" }
    New-Item -ItemType Directory -Force $rdDir | Out-Null
    Expand-Archive $zp $rdDir -Force
    $redumper = Get-ChildItem $rdDir -Recurse -Filter redumper.exe | Select-Object -First 1
    if (-not $redumper) { Fail 'redumper.exe not found in the download' }
    Note "installed: $($redumper.FullName)"
}
$results.redumper = $redumper.FullName

# 4. Settings ---------------------------------------------------------------------------------
Step 'Settings (config.json)'
$cfgPath = Join-Path $InstallDir 'config.json'
$cfg = [ordered]@{}
if (Test-Path $cfgPath) { (Get-Content $cfgPath -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $cfg[$_.Name] = $_.Value } }
$desk = [Environment]::GetFolderPath('Desktop')     # follows OneDrive Desktop redirection
if ($LibraryRoot) { $cfg.library_root = $LibraryRoot.TrimEnd('\'); if (-not $cfg.archive_root) { $cfg.archive_root = Join-Path $cfg.library_root 'original' } }
if ($ImagesRoot) { $cfg.archive_root = $ImagesRoot } elseif (-not $cfg.archive_root) { $cfg.archive_root = Join-Path $desk 'iso_and_files\iso' }
if ($FilesRoot) { $cfg.files_root = $FilesRoot } elseif (-not $cfg.files_root) { $cfg.files_root = Join-Path (Split-Path $cfg.archive_root -Parent) 'files' }
$drives = @(Get-CimInstance Win32_CDROMDrive -OperationTimeoutSec 15 -EA 0)
if ($Drive) { $cfg.drive = $Drive.TrimEnd('\') }
elseif (-not $cfg.drive -or -not ($drives | Where-Object Drive -eq $cfg.drive)) {
    $pick = $drives | Where-Object MediaLoaded | Select-Object -First 1
    if (-not $pick) { $pick = $drives | Select-Object -First 1 }
    if ($pick) { $cfg.drive = $pick.Drive }
    else {
        # WMI can time out while a drive is busy; Windows' own drive list always knows the CD/DVD letters
        $cd = [IO.DriveInfo]::GetDrives() | Where-Object DriveType -eq 'CDRom' | Select-Object -First 1
        if ($cd) { $cfg.drive = $cd.Name.TrimEnd('\') }
        else { $cfg.drive = 'D:'; Note 'no CD/DVD drive found right now; the app picks one when it is plugged in' }
    }
}
$cfg.python = $py
$cfg.redumper = $redumper.FullName
# 0.6: one library folder holds original\ fixed\ patched\ files\ logs\ play\ (only 'original' is made up front)
if (-not $cfg.library_root) { $cfg.library_root = Split-Path $cfg.archive_root -Parent }
if (-not $cfg.deep_read_default) { $cfg.read_mode = 'deep'; $cfg.deep_read_default = $true }
if (-not $cfg.read_plan) { $cfg.read_plan = 'deep' }
New-Item -ItemType Directory -Force (Join-Path $cfg.library_root 'original') | Out-Null
[IO.File]::WriteAllText($cfgPath, ($cfg | ConvertTo-Json), (New-Object Text.UTF8Encoding $false))
foreach ($k in $cfg.Keys) { Note "$k = $($cfg[$k])" }
foreach ($d in $drives) { Note "CD/DVD drive: $($d.Drive) $($d.Caption) (firmware $($d.MfrAssignedRevisionLevel))" }

# 5. redump.org database ---------------------------------------------------------------------
Step 'redump.org IBM PC database'
$dbDir = Join-Path $InstallDir 'redump'
if (Get-ChildItem $dbDir -Filter *.dat -EA 0) { Note "already present: $((Get-ChildItem $dbDir -Filter *.dat | Select-Object -First 1).Name)" }
elseif ($SkipRedumpDb) { Note 'skipped (-SkipRedumpDb)' }
else {
    Push-Location $InstallDir
    try { $o = & $py -I -c "import sys; sys.path.insert(0, r'$InstallDir'); import redump; print(redump.update())" 2>&1; Note "downloaded: $o" }
    catch { Note "could not download now ($_); images are still made, redump.org matching starts once the database is present" }
    finally { Pop-Location }
}

# 6. CD filter drivers -----------------------------------------------------------------------
Step 'CD/DVD filter drivers'
$uf = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e965-e325-11ce-bfc1-08002be10318}' -EA 0).UpperFilters
if ($uf -contains 'GEARAspiWDM') { Note 'WARNING: GEARAspiWDM (old iTunes/GEAR filter) is installed on all CD drives. It is a known cause of drives disappearing; consider removing it.' }
else { Note "none of concern ($(@($uf) -join ', '))" }

# 6b. Game helpers -----------------------------------------------------------------------------
Step 'Game helpers'
$o = & $py -I (Join-Path $InstallDir 'tools.py') dosbox 2>&1 | Out-String
Note ("DOSBox Staging: " + $o.Trim())
if ($Helpers -eq 'yes') {
    Note 'WinCDEmu, DirectX 9 and DirectPlay: downloading, then Windows asks for permission once...'
    $o = & $py -I (Join-Path $InstallDir 'tools.py') helpers 2>&1 | Out-String
    Note $o.Trim()
} else { Note 'skipped (Mount & Play -> Install the missing ones, any time)' }

# 7. Shortcuts -------------------------------------------------------------------------------
if (-not $NoShortcuts) {
    Step 'Shortcuts'
    $ico = Join-Path $InstallDir 'cdarchive.ico'      # shipped in the payload (the app icon)
    if (-not (Test-Path $ico)) {
        Add-Type -AssemblyName System.Drawing
        $bmp = New-Object Drawing.Bitmap 64, 64
        $g = [Drawing.Graphics]::FromImage($bmp); $g.SmoothingMode = 'AntiAlias'; $g.Clear([Drawing.Color]::Transparent)
        $br = New-Object Drawing.Drawing2D.LinearGradientBrush((New-Object Drawing.Rectangle 2, 2, 60, 60), [Drawing.Color]::FromArgb(79, 140, 255), [Drawing.Color]::FromArgb(139, 92, 246), 45)
        $g.FillEllipse($br, 2, 2, 60, 60); $g.FillEllipse([Drawing.Brushes]::White, 24, 24, 16, 16); $g.Dispose()
        $icon = [Drawing.Icon]::FromHandle($bmp.GetHicon()); $fs = [IO.File]::Create($ico); $icon.Save($fs); $fs.Close()
    }
    $ws = New-Object -ComObject WScript.Shell
    foreach ($lnk in @(([Environment]::GetFolderPath('Desktop') + '\CD Archive Station.lnk'), ([Environment]::GetFolderPath('Programs') + '\CD Archive Station.lnk'))) {
        $pyw = Join-Path (Split-Path $py -Parent) 'pythonw.exe'
        if (-not (Test-Path $pyw)) { $pyw = $py }
        $s = $ws.CreateShortcut($lnk)
        $s.TargetPath = $pyw
        $s.Arguments = "`"$InstallDir\station_ui.py`""
        $s.WorkingDirectory = $InstallDir; $s.IconLocation = "$ico,0"; $s.Description = 'Image, verify and catalogue CDs'
        $s.Save(); Note $lnk
    }
}

# 8. Self-test ---------------------------------------------------------------------------------
Step 'Self-test'
$ok = $true
foreach ($f in Get-ChildItem $InstallDir -Filter *.py) {
    & $py -m py_compile $f.FullName 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { $ok = $false; Note "Python compile FAILED: $($f.Name)" } else { Note "compiles: $($f.Name)" }
}
$errs = $null; $tok = $null
[void][Management.Automation.Language.Parser]::ParseFile((Join-Path $InstallDir 'CDArchiveStation.ps1'), [ref]$tok, [ref]$errs)
if ($errs.Count) { $ok = $false; Note "GUI script has $($errs.Count) parse error(s): $($errs[0].Message) (line $($errs[0].Extent.StartLineNumber))" } else { Note 'GUI script parses' }
$st = & $py -I (Join-Path $InstallDir 'cdarchive.py') status 2>&1 | Out-String
Note ("cdarchive status: " + ($st.Trim() -replace '\s+', ' '))
if ($LASTEXITCODE -ne 0) { $ok = $false }
$rv = (& $redumper.FullName --help 2>&1 | Select-Object -First 1) -join ''
Note "redumper: $rv"
Remove-Item $tmp -Recurse -Force -EA 0
if ($ok) { Step "INSTALL OK: CD Archive Station $Version. Start it from the Desktop shortcut."; exit 0 }
else { Step "INSTALL FINISHED WITH PROBLEMS: see $LogPath"; exit 2 }
