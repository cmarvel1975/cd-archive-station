"""Print the CHANGELOG.md section for one version, as text for its GitHub Release."""
import os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
version = sys.argv[1].lstrip("v")
text = open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()
m = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.S | re.M)
body = m.group(1).strip() if m else f"CD Archive Station {version}"
print(body + "\n\n### Install or update\n"
      f"Download **`CDArchiveStation-{version}.msi`** and double-click it (no administrator rights needed).\n\n"
      f"If the MSI can't be used, run the fallback installer instead:\n\n"
      "```powershell\n"
      f"powershell -ExecutionPolicy Bypass -File .\\Install-CDArchiveStation-{version}.ps1\n"
      "```\n\n"
      f"**Linux:** Ubuntu/Debian `sudo apt install ./cd-archive-station_{version}_all.deb`, "
      f"Fedora `sudo dnf install ./cd-archive-station-{version}-1.noarch.rpm`.\n\nAlready installed? **Settings → Updates → Check for updates** in the app does this for you.")
