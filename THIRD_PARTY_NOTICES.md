# Third-party programs and data

CD Archive Station's own code is under the [MIT licence](LICENSE). It contains **no code copied from GPL
projects**. The programs below are **not bundled** in the installer: the app downloads each one from its
official release the first time a feature needs it, checks it against a published SHA-256 (and, where there is
one, its code signature), and runs it as a **separate program**. Each keeps its own licence; its source code is
at the link given.

> [!NOTE]
> Running a GPL program as a separate process is "mere aggregation" under the GPL: it does not change the licence
> of CD Archive Station. If you redistribute one of these programs yourself, follow its licence (for the GPL:
> pass on the licence text and point to the source).

## Programs the app may download

| Program | Used for | Licence | Source |
|---|---|---|---|
| **redumper** | Raw/scrambled CD dumps on drives that support them | GPL-3.0 | https://github.com/superg/redumper |
| **ProtectionScan** (BinaryObjectScanner) | Naming the copy protection on a saved image | MIT | https://github.com/SabreTools/BinaryObjectScanner |
| **par2cmdline-turbo** (Windows) / **par2** (Linux package) | Recovery files that repair saved images | GPL-2.0 | https://github.com/animetosho/par2cmdline-turbo · https://github.com/Parchive/par2cmdline |
| **chdman** (from MAME's release) | Importing CHD images | GPL-2.0 (MAME as a whole) | https://github.com/mamedev/mame |
| **7-Zip** | Opening patch archives | LGPL-2.1 with the unRAR restriction | https://github.com/ip7z/7zip |
| **DOSBox Staging** | Running DOS games | GPL-2.0 | https://github.com/dosbox-staging/dosbox-staging |
| **FFmpeg** (BtbN builds) | Movie access copies | GPL-3.0 (GPL builds) | https://github.com/BtbN/FFmpeg-Builds |
| **cloudflared** | Private sharing links | Apache-2.0 | https://github.com/cloudflare/cloudflared |
| **WinCDEmu** | Mounting BIN/CUE with music in Windows | LGPL-3.0 | https://github.com/sysprogs/WinCDEmu |
| **cnc-ddraw** | Old 2D games under Wine | MIT | https://github.com/FunkyFr3sh/cnc-ddraw |
| **DXVK** | Direct3D on Vulkan under Wine | zlib | https://github.com/doitsujin/dxvk |
| **DirectX 9 runtime (June 2010)** | Old games on Windows | Microsoft redistributable licence | Microsoft Download Center (not open source) |

## Optional user-supplied runtime libraries

| Library | Used for | Licence | Source / distribution |
|---|---|---|---|
| **libdvdcss** (not bundled or downloaded) | Optional CSS decryption for separate DVD movie access-copy inputs; loaded dynamically at runtime through ctypes | GPL (libdvdcss project licence; consult the exact version's licence when obtaining it) | https://code.videolan.org/videolan/libdvdcss |

CD Archive Station's MIT release contains no libdvdcss binary. Users obtain and install the library themselves.
The MSI and PowerShell installer do not include it. Dynamically loading a GPL library does not itself establish
that every distribution arrangement is legally separate; anyone redistributing a combined application/runtime
must review the applicable GPL terms and obtain legal advice where needed.

## Online data the app reads

| Service | Used for | Terms |
|---|---|---|
| redump.org datfiles | Proving a disc image bit-exact | Published by redump.org for verification |
| AccurateRip | Proving music tracks | Read-only lookups, as EAC/dBpoweramp/whipper do |
| CUETools database (CTDB) | Proving music tracks | Database contents public domain; client code LGPL (not copied) |
| Wikipedia | Cover suggestions | CC BY-SA; images keep their own licences |

## Algorithms written from published descriptions

AccurateRip v1/v2 and CTDB checksums, CD-ROM EDC/ECC, the Q subchannel layout (MMC READ CD) and the ISO 9660
format are implemented from their published specifications and documentation, not from GPL code.
