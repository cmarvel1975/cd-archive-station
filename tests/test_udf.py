import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import udf


def descriptor(tag, location=0, payload=b""):
    block = bytearray(udf.BLOCK_SIZE)
    struct.pack_into("<HH", block, 0, tag, 2)
    block[16:16 + len(payload)] = payload
    struct.pack_into("<H", block, 10, len(payload))
    struct.pack_into("<H", block, 8, udf._crc16(payload))
    struct.pack_into("<I", block, 12, location)
    block[4] = sum(block[i] for i in range(16) if i != 4) & 0xff
    return bytes(block)


class UDFPrimitiveTests(unittest.TestCase):
    def test_descriptor_tag_checksum_and_crc_are_validated(self):
        block = descriptor(2, 256, b"anchor")
        self.assertEqual(udf._tag(block, 256), 2)

    def test_descriptor_tag_checksum_corruption_is_rejected(self):
        block = bytearray(descriptor(2, 256, b"anchor"))
        block[4] ^= 1
        with self.assertRaisesRegex(udf.UDFError, "checksum"):
            udf._tag(bytes(block), 256)

    def test_descriptor_crc_corruption_is_rejected(self):
        block = bytearray(descriptor(2, 256, b"anchor"))
        block[16] ^= 1
        with self.assertRaisesRegex(udf.UDFError, "CRC"):
            udf._tag(bytes(block), 256)

    def test_descriptor_location_is_validated(self):
        with self.assertRaisesRegex(udf.UDFError, "location"):
            udf._tag(descriptor(2, 256), 255)

    def test_short_allocation_descriptor_maps_partition_relative_lba(self):
        volume = udf.UDFVolume(lambda lba, count: b"\\0" * (udf.BLOCK_SIZE * count))
        volume.partition_start, volume.partition_length = 261, 1000
        extent = volume._extent(struct.pack("<II", 4096, 72))
        self.assertEqual((extent.lba, extent.length), (333, 4096))

    def test_unrecorded_or_continuation_extent_is_not_guessed(self):
        volume = udf.UDFVolume(lambda lba, count: b"\\0" * (udf.BLOCK_SIZE * count))
        volume.partition_start, volume.partition_length = 261, 1000
        with self.assertRaisesRegex(udf.UDFError, "unsupported allocation"):
            volume._extent(struct.pack("<II", (1 << 30) | 2048, 72))

    def test_extent_cannot_escape_partition(self):
        volume = udf.UDFVolume(lambda lba, count: b"\\0" * (udf.BLOCK_SIZE * count))
        volume.partition_start, volume.partition_length = 261, 100
        with self.assertRaisesRegex(udf.UDFError, "outside the UDF partition"):
            volume._extent(struct.pack("<II", 4096, 99))


if __name__ == "__main__":
    unittest.main()
