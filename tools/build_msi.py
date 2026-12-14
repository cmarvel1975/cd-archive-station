"""Build dist/CDArchiveStation-<version>.msi (per-user, no admin rights) with wixl (msitools).

The MSI copies the app into %USERPROFILE%\\cdarchive (change with INSTALLDIR=...), adds Desktop and
Start menu shortcuts. The first start from a shortcut runs setup.ps1 in a window (Python check, redumper
download, config.json, redump.org database); launch.vbs runs it again whenever Python can't be found.
Settings, the GitHub token and the archive itself are never touched by install, upgrade or uninstall.
"""
import os, re, subprocess, sys, uuid
from xml.sax.saxutils import quoteattr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = uuid.UUID("6f1c2d0e-3b7a-4c55-9a51-cd0a2c5e7a01")
UPGRADE_CODE = "{8E3B5B7C-2F7D-4C1E-9C3A-5D1A0B6E4C21}"   # never change: lets new versions replace old ones
APP_FILES = ["cdarchive.py", "salvage.py", "redump.py", "cooked.py", "rawgen.py", "station_ui.py", "ui_call.py",
             "cdsector.py", "scsi.py", "deepread.py", "iso9660.py", "isowrite.py", "repair.py", "tools.py", "mountplay.py", "share.py",
             "CDArchiveStation.ps1"]
REDUMPER_TAG = "b779"


def guid(name):
    return "{" + str(uuid.uuid5(NS, name)).upper() + "}"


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
        ("VERSION", os.path.join(build, "VERSION"))]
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
    <Icon Id="AppIcon" SourceFile={quoteattr(os.path.join(ROOT, "installer", "cdarchive.ico"))} />
    <Upgrade Id="{UPGRADE_CODE}">
      <UpgradeVersion Minimum="0.0.0" Maximum="{version}" IncludeMinimum="yes" IncludeMaximum="no" Property="OLDERFOUND" />
      <UpgradeVersion Minimum="{version}" IncludeMinimum="no" OnlyDetect="yes" Property="NEWERFOUND" />
    </Upgrade>
    <Directory Id="TARGETDIR" Name="SourceDir">
      <Directory Id="ProfileFolder">
        <Directory Id="INSTALLDIR" Name="cdarchive">
          <Component Id="App" Guid="{guid('app')}">
            <RegistryValue Root="HKCU" Key="{reg}" Name="InstallDir" Type="string" Value="[INSTALLDIR]" KeyPath="yes" />
{files_xml(root_files, "F")}
          </Component>
          <Directory Id="UIDIR" Name="ui">
            <Component Id="UI" Guid="{guid('ui')}">
              <RegistryValue Root="HKCU" Key="{reg}" Name="UI" Type="integer" Value="1" KeyPath="yes" />
              <File Id="UIindex" Name="index.html" Source={quoteattr(os.path.join(ROOT, "src", "ui", "index.html"))} />
              <RemoveFolder Id="RemoveUI" On="uninstall" />
            </Component>
          </Directory>
        </Directory>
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
    <InstallExecuteSequence>
      <RemoveExistingProducts After="InstallInitialize" />
    </InstallExecuteSequence>
  </Product>
</Wix>
'''
    wxs_path = os.path.join(build, "CDArchiveStation.wxs")
    open(wxs_path, "w", encoding="utf-8").write(wxs)
    out = os.path.join(ROOT, "dist", f"CDArchiveStation-{version}.msi")
    subprocess.run(["wixl", "-v", "-o", out, wxs_path], check=True)
    print(out, os.path.getsize(out), "bytes")


if __name__ == "__main__":
    sys.exit(main())
