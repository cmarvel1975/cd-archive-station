# Optional libdvdcss runtime adapter

CD Archive Station can use a separately installed VideoLAN `libdvdcss` through
Python's standard-library `ctypes` binding. The native library is optional and
is not bundled, downloaded, or silently installed by the application.

## Runtime discovery

Set `CDARCHIVE_LIBDVDCSS` to the full path of the native library, or install it
under a platform library name:

- Windows: `libdvdcss-2.dll` (also checks `dvdcss2.dll`)
- Linux: `libdvdcss.so.2` or `libdvdcss.so`
- macOS: `libdvdcss.2.dylib` or `libdvdcss.dylib`

The adapter binds the public C API symbols `dvdcss_open`, `dvdcss_close`,
`dvdcss_seek`, `dvdcss_read`, and `dvdcss_error`. It optionally binds
`dvdcss_is_scrambled`. It uses 2048-byte logical blocks and exposes explicit
decrypted versus plain read flags.

Example:

```python
from dvdcss import LibDvdCss

with LibDvdCss() as dvd:
    dvd.open("D:")
    blocks = dvd.read_blocks(16, 1, decrypt=False)
```

## Preservation and integration boundary

The adapter is a low-level logical-block reader. It does not infer a VOB file's
physical DVD extent from a mounted filesystem path. The existing Movies pipeline
copies mounted VIDEO_TS files and records their exact byte offsets, checksums,
and unreadable ranges. Those file offsets are not DVD logical block addresses.

For that reason, this initial adapter is intentionally not substituted into
`copy_file` and does not remove the Movies pipeline's CSS refusal. Doing so
without a verified UDF extent map could decrypt the wrong sectors, corrupt the
preservation copy, or falsely claim the original files were retained. A complete
pipeline integration must first map every source file to its DVD logical block
extents (including fragmented extents), read each extent through this adapter,
and record the native library identity, device, LBA ranges, decryption flag,
and any read failures in the recovery manifest. It must preserve a separate
byte-for-byte mounted-filesystem copy whenever the operating system provides
one, and label decrypted output as a decrypted access/preservation representation,
not an untouched raw-disc image.

## Licensing

VideoLAN documents libdvdcss as GPL-licensed software. CD Archive Station does
not redistribute it. Users are responsible for obtaining and using a compatible
native build and complying with its licence and applicable law. See the
[official libdvdcss developer documentation](https://videolan.videolan.me/libdvdcss/).
