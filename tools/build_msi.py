"""Build dist/CDArchiveStation-<version>.msi (per-user, no admin rights) with wixl (msitools).

The MSI copies the app into %USERPROFILE%\\cdarchive (change with INSTALLDIR=...), adds Desktop and
Start menu shortcuts. The first start from a shortcut runs setup.ps1 in a window (Python check, redumper
download, config.json, redump.org database); launch.vbs runs it again whenever Python can't be found.
Settings, the GitHub token and the archive itself are never touched by install, upgrade or uninstall.
"""
import os, re, shutil, subprocess, sys, uuid
from xml.sax.saxutils import quoteattr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = uuid.UUID("6f1c2d0e-3b7a-4c55-9a51-cd0a2c5e7a01")
UPGRADE_CODE = "{8E3B5B7C-2F7D-4C1E-9C3A-5D1A0B6E4C21}"   # never change: lets new versions replace old ones
APP_FILES = ["cdarchive.py", "nested.py", "salvage.py", "redump.py", "cooked.py", "rawgen.py", "station_ui.py", "ui_call.py",
             "cdsector.py", "scsi.py", "deepread.py", "iso9660.py", "isowrite.py", "repair.py", "patches.py", "dvdifo.py", "tools.py", "mountplay.py", "share.py", "network.py", "direct.py", "drivecard.py", "beacon.py", "winerun.py", "wineextras.py", "importer.py", "imageconv.py", "movies.py", "artwork.py", "libmove.py", "safety.py", "hostos.py", "audioverify.py", "fixity.py", "discset.py", "protscan.py", "recovery.py", "subq.py", "musicbrainz.py", "musicflac.py", "chdcopy.py", "bugreport.py", "diagnose.py", "libreport.py", "drivehist.py", "iaget.py", "books.py", "multiget.py", "dlconns.py", "dlqueue.py", "epubpdf.py", "audiolib.py", "activation.py", "vault.py", "protrecord.py", "readrecord.py", "dvdcss.py", "dvdudf.py", "udf.py", "udfstream.py",
             "CDArchiveStation.ps1", "CDArchiveStation.Tray.ps1"]
REDUMPER_TAG = "b779"


def guid(name):
    return "{" + str(uuid.uuid5(NS, name)).upper() + "}"


# The setup window: one page that asks where the app goes, where the library (ISOs and everything else)
# goes, and whether to install the game helpers. Fresh installs only; an upgrade keeps both folders.
# wixl ignores Indirect="yes", so each folder gets its own Browse dialog.
# wixl only accepts <UI> inside a <Fragment>, so it is referenced from the Product with <UIRef>.
# FoldersDlg has a fixed Sequence: wixl turned Before="ProgressDlg" into Sequence 1 (0.6.4-0.6.7), so the
# dialog ran before AppSearch and costing, the folder boxes were empty and Install failed with error 2343.
BTN = 'Width="56" Height="17"'
UI_XML = f"""    <UI Id="CDASUI">
      <TextStyle Id="WixUI_Font_Normal" FaceName="Tahoma" Size="8" />
      <TextStyle Id="WixUI_Font_Bigger" FaceName="Tahoma" Size="12" />
      <TextStyle Id="WixUI_Font_Title" FaceName="Tahoma" Size="9" Bold="yes" />
      <Property Id="DefaultUIFont" Value="WixUI_Font_Normal" />
      <Property Id="ARPNOMODIFY" Value="1" />
      <DialogRef Id="ErrorDlg" />
      <DialogRef Id="FatalError" />
      <DialogRef Id="FilesInUse" />
      <DialogRef Id="MsiRMFilesInUse" />
      <DialogRef Id="PrepareDlg" />
      <DialogRef Id="ProgressDlg" />
      <DialogRef Id="ResumeDlg" />
      <DialogRef Id="UserExit" />
      <DialogRef Id="CancelDlg" />
      <DialogRef Id="ExitDialog" />
      <Publish Dialog="ExitDialog" Control="Finish" Event="EndDialog" Value="Return" Order="999">1</Publish>
      <Dialog Id="FoldersDlg" Width="370" Height="270" Title="[ProductName] Setup">
        <Control Id="Install" Type="PushButton" X="236" Y="243" {BTN} Default="yes" Text="Install">
          <Publish Event="SetTargetPath" Value="INSTALLDIR">1</Publish>
          <Publish Event="SetTargetPath" Value="LIBRARYDIR">1</Publish>
          <Publish Event="EndDialog" Value="Return">1</Publish>
        </Control>
        <Control Id="Banner" Type="Bitmap" X="0" Y="0" Width="370" Height="44" TabSkip="no" Text="WixUI_Bmp_Banner" />
        <Control Id="Title" Type="Text" X="15" Y="6" Width="280" Height="15" Transparent="yes" NoPrefix="yes" Text="{{\\WixUI_Font_Title}}Install [ProductName] [ProductVersion]" />
        <Control Id="Desc" Type="Text" X="25" Y="23" Width="280" Height="15" Transparent="yes" NoPrefix="yes" Text="Choose where things go. You can change the library later in Settings." />
        <Control Id="BannerLine" Type="Line" X="0" Y="44" Width="370" Height="0" />
        <Control Id="AppLabel" Type="Text" X="20" Y="58" Width="330" Height="12" NoPrefix="yes" Text="Install the app in this folder:" />
        <Control Id="AppPath" Type="PathEdit" X="20" Y="72" Width="268" Height="18" Property="INSTALLDIR" />
        <Control Id="AppBrowse" Type="PushButton" X="294" Y="72" {BTN} Text="Browse...">
          <Publish Event="SpawnDialog" Value="BrowseAppDlg">1</Publish>
        </Control>
        <Control Id="LibLabel" Type="Text" X="20" Y="102" Width="330" Height="22" NoPrefix="yes" Text="Keep the library here: disc images (ISO, BIN/CUE), fixed and patched copies, logs and installed games." />
        <Control Id="LibPath" Type="PathEdit" X="20" Y="126" Width="268" Height="18" Property="LIBRARYDIR" />
        <Control Id="LibBrowse" Type="PushButton" X="294" Y="126" {BTN} Text="Browse...">
          <Publish Event="SpawnDialog" Value="BrowseLibDlg">1</Publish>
        </Control>
        <Control Id="Helpers" Type="CheckBox" X="20" Y="160" Width="330" Height="18" Property="HELPERS" CheckBoxValue="1" Text="Also install the game helpers: WinCDEmu, DirectX 9 runtime and DirectPlay" />
        <Control Id="HelpersNote" Type="Text" X="33" Y="178" Width="317" Height="40" NoPrefix="yes" Text="They let old games mount and run. They come from the official sources and are signature-checked. The first time the app starts, Windows asks for permission once." />
        <Control Id="BottomLine" Type="Line" X="0" Y="234" Width="370" Height="0" />
        <Control Id="Cancel" Type="PushButton" X="304" Y="243" {BTN} Cancel="yes" Text="Cancel">
          <Publish Event="SpawnDialog" Value="CancelDlg">1</Publish>
        </Control>
      </Dialog>
      <Dialog Id="BrowseAppDlg" Width="370" Height="270" Title="[ProductName] Setup">
        <Control Id="OK" Type="PushButton" X="236" Y="243" {BTN} Default="yes" Text="OK">
          <Publish Event="SetTargetPath" Value="INSTALLDIR">1</Publish>
          <Publish Event="EndDialog" Value="Return">1</Publish>
        </Control>
        <Control Id="Text" Type="Text" X="20" Y="14" Width="330" Height="15" NoPrefix="yes" Text="{{\\WixUI_Font_Title}}Pick a folder" />
        <Control Id="ComboLabel" Type="Text" X="20" Y="40" Width="44" Height="14" TabSkip="no" Text="Look in:" />
        <Control Id="DirectoryCombo" Type="DirectoryCombo" X="66" Y="37" Width="166" Height="80" Property="INSTALLDIR" Fixed="yes" Remote="yes" />
        <Control Id="Up" Type="PushButton" X="238" Y="37" Width="44" Height="17" ToolTip="Up one level" Text="Up">
          <Publish Event="DirectoryListUp" Value="0">1</Publish>
        </Control>
        <Control Id="NewFolder" Type="PushButton" X="286" Y="37" Width="58" Height="17" ToolTip="New folder" Text="New folder">
          <Publish Event="DirectoryListNew" Value="0">1</Publish>
        </Control>
        <Control Id="DirectoryList" Type="DirectoryList" X="20" Y="62" Width="324" Height="118" Property="INSTALLDIR" Sunken="yes" TabSkip="no" />
        <Control Id="PathLabel" Type="Text" X="20" Y="188" Width="330" Height="10" TabSkip="no" Text="Folder:" />
        <Control Id="PathEdit" Type="PathEdit" X="20" Y="200" Width="324" Height="18" Property="INSTALLDIR" />
        <Control Id="BottomLine" Type="Line" X="0" Y="234" Width="370" Height="0" />
        <Control Id="Cancel" Type="PushButton" X="304" Y="243" {BTN} Cancel="yes" Text="Cancel">
          <Publish Event="Reset" Value="0">1</Publish>
          <Publish Event="EndDialog" Value="Return">1</Publish>
        </Control>
      </Dialog>
      <Dialog Id="BrowseLibDlg" Width="370" Height="270" Title="[ProductName] Setup">
        <Control Id="OK" Type="PushButton" X="236" Y="243" {BTN} Default="yes" Text="OK">
          <Publish Event="SetTargetPath" Value="LIBRARYDIR">1</Publish>
          <Publish Event="EndDialog" Value="Return">1</Publish>
        </Control>
        <Control Id="Text" Type="Text" X="20" Y="14" Width="330" Height="15" NoPrefix="yes" Text="{{\\WixUI_Font_Title}}Pick a folder" />
        <Control Id="ComboLabel" Type="Text" X="20" Y="40" Width="44" Height="14" TabSkip="no" Text="Look in:" />
        <Control Id="DirectoryCombo" Type="DirectoryCombo" X="66" Y="37" Width="166" Height="80" Property="LIBRARYDIR" Fixed="yes" Remote="yes" />
        <Control Id="Up" Type="PushButton" X="238" Y="37" Width="44" Height="17" ToolTip="Up one level" Text="Up">
          <Publish Event="DirectoryListUp" Value="0">1</Publish>
        </Control>
        <Control Id="NewFolder" Type="PushButton" X="286" Y="37" Width="58" Height="17" ToolTip="New folder" Text="New folder">
          <Publish Event="DirectoryListNew" Value="0">1</Publish>
        </Control>
        <Control Id="DirectoryList" Type="DirectoryList" X="20" Y="62" Width="324" Height="118" Property="LIBRARYDIR" Sunken="yes" TabSkip="no" />
        <Control Id="PathLabel" Type="Text" X="20" Y="188" Width="330" Height="10" TabSkip="no" Text="Folder:" />
        <Control Id="PathEdit" Type="PathEdit" X="20" Y="200" Width="324" Height="18" Property="LIBRARYDIR" />
        <Control Id="BottomLine" Type="Line" X="0" Y="234" Width="370" Height="0" />
        <Control Id="Cancel" Type="PushButton" X="304" Y="243" {BTN} Cancel="yes" Text="Cancel">
          <Publish Event="Reset" Value="0">1</Publish>
          <Publish Event="EndDialog" Value="Return">1</Publish>
        </Control>
      </Dialog>
      <InstallUISequence>
        <Show Dialog="FoldersDlg" Sequence="1297">NOT Installed AND NOT OLDERFOUND</Show>
      </InstallUISequence>
    </UI>
    <UIRef Id="WixUI_Common" />"""


def check_ui_sequence(msi):
    """Fail the build unless the folder page comes after costing (else Install fails with error 2343).
    Needs msiinfo (apt msitools); skipped with a note where only wixl is installed."""
    if not shutil.which("msiinfo"):
        print("note: msiinfo not found, InstallUISequence not checked")
        return
    rows = subprocess.run(["msiinfo", "export", msi, "InstallUISequence"], check=True,
                          capture_output=True, text=True).stdout.splitlines()[3:]
    seq = {r.split("\t")[0]: int(r.split("\t")[2]) for r in rows if r.count("\t") == 2 and r.split("\t")[2].lstrip("-").isdigit()}
    if not seq.get("CostFinalize", 10**6) < seq.get("FoldersDlg", -1) < seq.get("ProgressDlg", -1):
        raise SystemExit(f"InstallUISequence is wrong: {seq}")
    # Each of our dialogs: the first control must sit in one closed tab loop (else error 2834 on open).
    def table(name):
        lines = subprocess.run(["msiinfo", "export", msi, name], check=True, capture_output=True,
                               text=True).stdout.splitlines()
        head = lines[0].split("\t")
        return [dict(zip(head, l.split("\t"))) for l in lines[3:]]
    nxt = {(r["Dialog_"], r["Control"]): r["Control_Next"] for r in table("Control")}
    for d in table("Dialog"):
        if d["Dialog"] not in ("FoldersDlg", "BrowseAppDlg", "BrowseLibDlg"):
            continue
        c, seen = d["Control_First"], []
        while c and c not in seen:
            seen.append(c)
            c = nxt.get((d["Dialog"], c), "")
        if c != d["Control_First"]:
            raise SystemExit(f"{d['Dialog']}: tab loop from {d['Control_First']} is broken: {seen}")


def main():
    version = open(os.path.join(ROOT, "VERSION")).read().strip()
    build = os.path.join(ROOT, "dist", "msi")
    os.makedirs(build, exist_ok=True)
    setup = open(os.path.join(ROOT, "installer", "setup.template.ps1"), encoding="utf-8").read()
    open(os.path.join(build, "setup.ps1"), "w", encoding="utf-8-sig", newline="\r\n").write(
        setup.replace("__REDUMPER_TAG__", REDUMPER_TAG))
    open(os.path.join(build, "VERSION"), "w").write(version + "\n")
    root_files = [(f, os.path.join(ROOT, "src", f)) for f in APP_FILES] + [
        ("launch.vbs", os.path.join(ROOT, "installer", "launch.vbs")),
        ("cdarchive.ico", os.path.join(ROOT, "installer", "cdarchive.ico")),
        ("setup.ps1", os.path.join(build, "setup.ps1")),
        ("VERSION", os.path.join(build, "VERSION")),
        ("LICENSE", os.path.join(ROOT, "LICENSE")),
        ("THIRD_PARTY_NOTICES.md", os.path.join(ROOT, "THIRD_PARTY_NOTICES.md"))]
    reg = r"Software\CD Archive Station"

    def files_xml(items, prefix):
        return "\n".join(f'          <File Id="{prefix}{i}" Name={quoteattr(n)} Source={quoteattr(p)} />'
                         for i, (n, p) in enumerate(items))

    wxs = f'''<?xml version="1.0" encoding="utf-8"?>
<Wix xmlns="http://schemas.microsoft.com/wix/2006/wi">
  <Product Id="*" Name="CD Archive Station" Language="1033" Version="{version}" Manufacturer="CD Archive Station"
           UpgradeCode="{UPGRADE_CODE}">
    <Package InstallerVersion="500" Compressed="yes" InstallScope="perUser"
             Description="CD Archive Station {version}" Comments="Image, verify and catalogue CDs" />
    <Media Id="1" Cabinet="app.cab" EmbedCab="yes" />
    <Property Id="ALLUSERS" Value="2" />
    <Property Id="MSIINSTALLPERUSER" Value="1" />
    <Property Id="REINSTALLMODE" Value="amus" />
    <Property Id="ARPPRODUCTICON" Value="AppIcon" />
    <Property Id="HELPERS" Value="1" />
    <Property Id="INSTALLDIR">
      <RegistrySearch Id="PrevInstallDir" Root="HKCU" Key="{reg}" Name="InstallDir" Type="raw" />
    </Property>
    <Property Id="LIBRARYDIR">
      <RegistrySearch Id="PrevLibraryDir" Root="HKCU" Key="{reg}" Name="LibraryDir" Type="raw" />
    </Property>
    <Icon Id="AppIcon" SourceFile={quoteattr(os.path.join(ROOT, "installer", "cdarchive.ico"))} />
    <Upgrade Id="{UPGRADE_CODE}">
      <UpgradeVersion Minimum="0.0.0" Maximum="{version}" IncludeMinimum="yes" IncludeMaximum="no" Property="OLDERFOUND" />
      <UpgradeVersion Minimum="{version}" IncludeMinimum="no" OnlyDetect="yes" Property="NEWERFOUND" />
    </Upgrade>
    <Directory Id="TARGETDIR" Name="SourceDir">
      <Directory Id="LocalAppDataFolder">
        <Directory Id="INSTALLDIR" Name="cdarchive">
          <Component Id="App" Guid="{guid('app')}">
            <RegistryValue Root="HKCU" Key="{reg}" Name="InstallDir" Type="string" Value="[INSTALLDIR]" KeyPath="yes" />
            <RegistryValue Root="HKCU" Key="{reg}" Name="LibraryDir" Type="string" Value="[LIBRARYDIR]" />
            <RegistryValue Root="HKCU" Key="{reg}" Name="InstallHelpers" Type="string" Value="[HELPERS]" />
{files_xml(root_files, "F")}
          </Component>
          <Directory Id="UIDIR" Name="ui">
            <Component Id="UI" Guid="{guid('ui')}">
              <RegistryValue Root="HKCU" Key="{reg}" Name="UI" Type="integer" Value="1" KeyPath="yes" />
              <File Id="UIindex" Name="index.html" Source={quoteattr(os.path.join(ROOT, "src", "ui", "index.html"))} />
              <File Id="UIactivate" Name="activate.html" Source={quoteattr(os.path.join(ROOT, "src", "ui", "activate.html"))} />
              <RemoveFolder Id="RemoveUI" On="uninstall" />
            </Component>
          </Directory>
        </Directory>
      </Directory>
      <Directory Id="PersonalFolder">
        <Directory Id="LIBRARYDIR" Name="CD Archive Library" />
      </Directory>
      <Directory Id="ProgramMenuFolder" />
      <Directory Id="DesktopFolder" />
    </Directory>
    <DirectoryRef Id="TARGETDIR">
      <Component Id="Shortcuts" Guid="{guid('shortcuts')}">
        <RegistryValue Root="HKCU" Key="{reg}" Name="Shortcuts" Type="integer" Value="1" KeyPath="yes" />
        <Shortcut Id="StartMenuLnk" Directory="ProgramMenuFolder" Name="CD Archive Station" Description="Image, verify and catalogue CDs"
                  Target="[SystemFolder]wscript.exe" Arguments="&quot;[INSTALLDIR]launch.vbs&quot;" WorkingDirectory="INSTALLDIR"
                  Icon="AppIcon" />
        <Shortcut Id="DesktopLnk" Directory="DesktopFolder" Name="CD Archive Station" Description="Image, verify and catalogue CDs"
                  Target="[SystemFolder]wscript.exe" Arguments="&quot;[INSTALLDIR]launch.vbs&quot;" WorkingDirectory="INSTALLDIR"
                  Icon="AppIcon" />
      </Component>
    </DirectoryRef>
    <Feature Id="Main" Level="1" Title="CD Archive Station">
      <ComponentRef Id="App" />
      <ComponentRef Id="UI" />
      <ComponentRef Id="Shortcuts" />
    </Feature>
    <UIRef Id="CDASUI" />
    <!-- New installs default to %USERPROFILE%\\cdarchive (an upgrade keeps INSTALLDIR from the registry, found by
         AppSearch at 50). Fixed Sequence numbers: wixl turns Before="..." into Sequence 1. -->
    <CustomAction Id="DefaultInstallDir" Property="INSTALLDIR" Value="[%USERPROFILE]\\cdarchive\\" />
    <InstallUISequence>
      <Custom Action="DefaultInstallDir" Sequence="60">NOT INSTALLDIR</Custom>
    </InstallUISequence>
    <InstallExecuteSequence>
      <Custom Action="DefaultInstallDir" Sequence="60">NOT INSTALLDIR</Custom>
      <RemoveExistingProducts After="InstallInitialize" />
    </InstallExecuteSequence>
  </Product>
  <Fragment>
{UI_XML}
  </Fragment>
</Wix>
'''
    wxs_path = os.path.join(build, "CDArchiveStation.wxs")
    open(wxs_path, "w", encoding="utf-8").write(wxs)
    out = os.path.join(ROOT, "dist", f"CDArchiveStation-{version}.msi")
    subprocess.run(["wixl", "-v", "--ext", "ui", "-o", out, wxs_path], check=True)
    check_ui_sequence(out)
    print(out, os.path.getsize(out), "bytes")


if __name__ == "__main__":
    sys.exit(main())
