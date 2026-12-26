# Optional libdvdcss access for DVD-Video

CD Archive Station can use a separately installed, user-supplied VideoLAN
`libdvdcss` runtime to read CSS-scrambled DVD-Video VOB data from a physical
optical drive. This is optional: the application does not bundle, download, or
install the native library.

## Configure the runtime

Set `CDARCHIVE_LIBDVDCSS` to the full path of the library before starting
CD Archive Station.

Windows PowerShell example:

```powershell
$env:CDARCHIVE_LIBDVDCSS = 'C:\Path\To\libdvdcss-2.dll'
```

Linux example:

```sh
export CDARCHIVE_LIBDVDCSS=/usr/lib/x86_64-linux-gnu/libdvdcss.so.2
```

The adapter also checks standard platform library names when the variable is
not set. Use a trusted build appropriate for the operating system and process
architecture. The application does not fetch binaries or change system-wide
library settings. If the library cannot be loaded or the drive cannot be
mapped, ordinary filesystem reads continue.

## Read path and preservation limits

For a physical DVD-Video drive, the optional reader:

1. Opens the selected optical device through libdvdcss.
2. Reads UDF volume descriptors and directory metadata without decryption.
3. Validates UDF descriptor checksums, CRCs, partition bounds, file entries,
   directory references, and recorded extents before using any physical LBA.
4. Reads mapped `.VOB` extents through libdvdcss with its key/decrypt flags.
5. Streams each VOB to a temporary file in bounded chunks and atomically
   replaces the destination only after the exact declared file length is read.

Only VOB data uses the decrypted read path. The UDF metadata path uses raw
(non-decrypting) reads. Unsupported UDF layouts and failed reads are not guessed
or padded with fabricated bytes.

A file read through this path is a **decrypted access copy**, not a byte-for-byte
raw-sector image and not proof of equivalence to the physical disc. The recovery
manifest records `copy_method: libdvdcss_udf`, `decrypted: true`, the device,
and the validated LBA extents. The manifest's source-equivalence flag remains
false. Keep the physical disc as the authoritative original when exact raw
preservation is required.

If the optional runtime is unavailable, CD Archive Station does not stop solely
because MPEG scrambling is detected. It attempts the ordinary filesystem read;
unreadable sectors are reported through the existing recovery manifest and
cannot be represented as successfully recovered data. A selected title whose
VOB cannot be read completely is not encoded from an incomplete VOB.

## Supported layout

The current mapper intentionally supports the DVD-Video UDF layouts implemented
by `src/udf.py`: Type-1 partition maps, recorded short allocation descriptors,
and validated File Entry / File Identifier descriptors. Unsupported partition
maps, allocation descriptor forms, or malformed structures fail closed and
fall back to ordinary filesystem access. It does not infer LBAs from file sizes
or filenames.

## Troubleshooting

- **Library not found:** verify the environment variable path and bitness.
- **Device open fails:** close other applications using the optical drive and
  verify the drive letter or device path.
- **UDF map unsupported:** the disc layout may use a feature not implemented by
  the bounded UDF reader; filesystem fallback remains available.
- **VOB read fails:** the temporary output is removed; no short or zero-filled
  UDF stream is marked complete. Check the disc and drive, then retry.

## Licensing

VideoLAN documents libdvdcss as GPL-licensed software. CD Archive Station does
not redistribute it. Users are responsible for obtaining a compatible native
build and complying with its licence and applicable law. See the
[official libdvdcss developer documentation](https://videolan.videolan.me/libdvdcss/).
