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


class UDFDirectoryHardeningTests(unittest.TestCase):
    @staticmethod
    def fid_record(padding=b"\x00\x00", characteristics=0x0a, icb_loc=7,
                   part_ref=0, name=b"", icb_len=udf.BLOCK_SIZE):
        record = bytearray(38 + len(name) + len(padding))
        struct.pack_into("<HH", record, 0, 257, 2)
        struct.pack_into("<H", record, 16, 1)
        record[18] = characteristics
        record[19] = len(name)
        struct.pack_into("<I", record, 20, icb_len)
        struct.pack_into("<I", record, 24, icb_loc)
        struct.pack_into("<H", record, 28, part_ref)
        struct.pack_into("<H", record, 36, 0)
        record[38:38 + len(name)] = name
        record[38 + len(name):] = padding
        struct.pack_into("<H", record, 10, len(record) - 18)
        struct.pack_into("<H", record, 8, udf._crc16(record[16:16 + len(record) - 18]))
        record[4] = sum(record[i] for i in range(16) if i != 4) & 0xff
        return bytes(record)

    @staticmethod
    def volume_with_directory(data):
        volume = udf.UDFVolume(lambda lba, count: b"\x00" * (udf.BLOCK_SIZE * count))
        volume.partition_start = 10
        volume.partition_length = 100
        volume.partition_number = 0
        volume._file_entry = lambda relative: (4, len(data), ())
        volume._read_file = lambda entry: data
        return volume

    def test_directory_rejects_nonzero_truncated_fid_header(self):
        volume = self.volume_with_directory(b"\x01" * 20)
        with self.assertRaisesRegex(udf.UDFError, "truncated File Identifier Descriptor header"):
            volume._directory(0)

    def test_directory_rejects_nonzero_fid_alignment_padding(self):
        volume = self.volume_with_directory(self.fid_record(b"\x01\x00"))
        with self.assertRaisesRegex(udf.UDFError, "non-zero alignment padding"):
            volume._directory(0)

    def test_directory_accepts_zero_fid_alignment_padding(self):
        volume = self.volume_with_directory(self.fid_record())
        self.assertEqual(volume._directory(0), [])

    def test_directory_records_parent_icb(self):
        volume = self.volume_with_directory(self.fid_record(icb_loc=11))
        self.assertEqual(volume._directory(0), [])
        self.assertEqual(volume._directory_parent_icb, 11)

    def test_directory_requires_parent_fid(self):
        volume = self.volume_with_directory(b"")
        with self.assertRaisesRegex(udf.UDFError, "missing its required parent FID"):
            volume._directory(0)

    def test_parent_fid_must_identify_a_directory(self):
        volume = self.volume_with_directory(self.fid_record(characteristics=0x08))
        with self.assertRaisesRegex(udf.UDFError, "invalid parent directory FID"):
            volume._directory(0)

    def test_directory_parent_fid_must_be_first(self):
        child = self.fid_record(characteristics=0x02, name=bytes((8, 120)), padding=b"")
        volume = self.volume_with_directory(child + self.fid_record())
        with self.assertRaisesRegex(udf.UDFError, "parent FID must be first"):
            volume._directory(0)

    def test_directory_rejects_unsupported_fid_file_version(self):
        record = bytearray(self.fid_record())
        struct.pack_into("<H", record, 16, 2)
        struct.pack_into("<H", record, 8, udf._crc16(record[16:16 + len(record) - 18]))
        record[4] = sum(record[i] for i in range(16) if i != 4) & 0xff
        volume = self.volume_with_directory(bytes(record))
        with self.assertRaisesRegex(udf.UDFError, "File Identifier Descriptor version"):
            volume._directory(0)

    def test_directory_fid_icb_extent_must_fit_partition(self):
        volume = self.volume_with_directory(self.fid_record(icb_loc=109))
        with self.assertRaisesRegex(udf.UDFError, "outside the UDF partition"):
            volume._directory(0)

    def test_directory_rejects_multi_block_fid_icb_extent(self):
        volume = self.volume_with_directory(
            self.fid_record(icb_len=2 * udf.BLOCK_SIZE))
        with self.assertRaisesRegex(udf.UDFError, "FID ICB extent"):
            volume._directory(0)

    def test_directory_rejects_parent_fid_with_a_name(self):
        volume = self.volume_with_directory(
            self.fid_record(name=bytes((8, 120)), padding=b""))
        with self.assertRaisesRegex(udf.UDFError, "invalid parent directory FID"):
            volume._directory(0)

    def test_directory_rejects_parent_fid_marked_deleted(self):
        volume = self.volume_with_directory(
            self.fid_record(characteristics=0x0c))
        with self.assertRaisesRegex(udf.UDFError, "invalid parent directory FID"):
            volume._directory(0)

    def test_directory_rejects_multiple_parent_fids(self):
        record = self.fid_record()
        volume = self.volume_with_directory(record + record)
        with self.assertRaisesRegex(udf.UDFError, "multiple parent FIDs"):
            volume._directory(0)

    def test_directory_parent_fid_must_match_parent_path(self):
        volume = self.volume_with_directory(self.fid_record(icb_loc=7))
        with self.assertRaisesRegex(udf.UDFError, "actual parent"):
            volume._walk(7, "child", parent_icb=9)

    def test_root_parent_fid_must_reference_root(self):
        volume = self.volume_with_directory(self.fid_record(icb_loc=8))
        with self.assertRaisesRegex(udf.UDFError, "actual parent"):
            volume._walk(7, "")

    def test_fid_crc_may_include_its_alignment_padding(self):
        record = bytearray(self.fid_record())
        struct.pack_into("<H", record, 10, len(record) - 16)
        struct.pack_into("<H", record, 8, udf._crc16(record[16:]))
        record[4] = sum(record[i] for i in range(16) if i != 4) & 0xff
        volume = self.volume_with_directory(bytes(record))
        self.assertEqual(volume._directory(0), [])

    def test_fid_crc_length_cannot_consume_following_directory_records(self):
        record = bytearray(self.fid_record())
        struct.pack_into("<H", record, 10, 128)
        record[4] = sum(record[i] for i in range(16) if i != 4) & 0xff
        volume = self.volume_with_directory(bytes(record) + b"\x00" * 256)
        with self.assertRaisesRegex(udf.UDFError, "CRC length exceeds block"):
            volume._directory(0)

    def test_directory_size_is_bounded_before_reading(self):
        volume = self.volume_with_directory(b"")
        volume._file_entry = lambda relative: (4, udf.MAX_DIRECTORY_BYTES + 1, ())
        volume._read_file = lambda entry: self.fail("oversized directory must not be read")
        with self.assertRaisesRegex(udf.UDFError, "configured size limit"):
            volume._directory(0)

    def test_partition_extent_cannot_cross_partition_end(self):
        volume = udf.UDFVolume(lambda lba, count: b"\x00" * (udf.BLOCK_SIZE * count))
        volume.partition_start, volume.partition_length = 10, 100
        with self.assertRaisesRegex(udf.UDFError, "outside the UDF partition"):
            volume._partition_lba(99, 2)

    def test_directory_cycle_is_rejected(self):
        volume = udf.UDFVolume(lambda lba, count: b"\x00" * (udf.BLOCK_SIZE * count))
        volume._directory = lambda icb: [("child", 2 if icb == 1 else 1, True)]
        volume._file_entry = lambda icb: (4, 0, ())
        with self.assertRaisesRegex(udf.UDFError, "cyclic or multiply referenced"):
            volume._walk(1, "")

    def test_regular_file_icb_can_be_referenced_by_multiple_names(self):
        volume = udf.UDFVolume(lambda lba, count: bytes(udf.BLOCK_SIZE * count))
        volume._directory = lambda icb: [("first.bin", 2, False), ("alias.bin", 2, False)]
        volume._file_entry = lambda icb: (5, 3, (udf.Extent(50, 3),))
        volume._walk(1, "")
        files = volume.files
        self.assertEqual(set(files), {"first.bin", "alias.bin"})
        self.assertEqual(files["first.bin"].extents, files["alias.bin"].extents)

    def test_unsupported_icb_file_type_is_rejected(self):
        volume = udf.UDFVolume(lambda lba, count: bytes(udf.BLOCK_SIZE * count))
        volume._directory = lambda icb: [("device", 2, False)]
        volume._file_entry = lambda icb: (6, 0, ())
        with self.assertRaisesRegex(udf.UDFError, "unsupported UDF file type 6"):
            volume._walk(1, "")

    def test_directory_icb_cannot_be_referenced_by_multiple_names(self):
        volume = udf.UDFVolume(lambda lba, count: bytes(udf.BLOCK_SIZE * count))
        volume._directory = lambda icb: (
            [("first", 2, True), ("alias", 2, True)] if icb == 1 else [])
        volume._file_entry = lambda icb: (4, 0, ())
        with self.assertRaisesRegex(udf.UDFError, "cyclic or multiply referenced"):
            volume._walk(1, "")

    def test_directory_depth_limit_is_enforced(self):
        volume = udf.UDFVolume(lambda lba, count: b"\x00" * (udf.BLOCK_SIZE * count))
        volume._directory = lambda icb: []
        with self.assertRaisesRegex(udf.UDFError, "nesting limit"):
            volume._walk(1, "", udf.MAX_DIRECTORY_DEPTH + 1)


class UDFAllocationDescriptorTests(unittest.TestCase):
    @staticmethod
    def extended_attribute_space(attributes=b"", implementation=0xffffffff,
                                  application=0xffffffff, tag_id=262):
        ea = bytearray(24 + len(attributes))
        struct.pack_into("<HH", ea, 0, tag_id, 2)
        struct.pack_into("<II", ea, 16, implementation, application)
        ea[24:] = attributes
        struct.pack_into("<H", ea, 10, 8)
        struct.pack_into("<H", ea, 8, udf._crc16(ea[16:24]))
        ea[4] = sum(ea[i] for i in range(16) if i != 4) & 0xff
        return bytes(ea)

    @staticmethod
    def volume_with_entry(info_length=2048, ads=((2048, 10),), ea_length=0,
                          ad_length=None, flags=0, ea_data=None):
        if ea_data is not None:
            ea_length = len(ea_data)
        block = bytearray(udf.BLOCK_SIZE)
        struct.pack_into("<HH", block, 0, 261, 2)
        struct.pack_into("<H", block, 20, 4)
        block[27] = 5
        struct.pack_into("<H", block, 34, flags)
        struct.pack_into("<Q", block, 56, info_length)
        struct.pack_into("<I", block, 168, ea_length)
        if ea_data is not None:
            block[176:176 + ea_length] = ea_data
        encoded_ads = b"".join(struct.pack("<II", length, location) for length, location in ads)
        if ad_length is None:
            ad_length = len(encoded_ads)
        struct.pack_into("<I", block, 172, ad_length)
        start = 176 + ea_length
        if start + len(encoded_ads) <= len(block):
            block[start:start + len(encoded_ads)] = encoded_ads
        struct.pack_into("<H", block, 10, udf.BLOCK_SIZE - 16)
        struct.pack_into("<H", block, 8, udf._crc16(block[16:]))
        struct.pack_into("<I", block, 12, 1)
        block[4] = sum(block[i] for i in range(16) if i != 4) & 0xff
        volume = udf.UDFVolume(lambda lba, count: bytes(udf.BLOCK_SIZE * count))
        volume.partition_start = 100
        volume.partition_length = 100
        volume._blocks = lambda lba, count=1: bytes(block)
        return volume

    def test_valid_extended_attribute_header_and_attribute_are_accepted(self):
        attr = struct.pack("<IB3sI", 1, 0, bytes(3), 12)
        ea = self.extended_attribute_space(attr, implementation=24)
        volume = self.volume_with_entry(ea_data=ea)
        self.assertEqual(volume._file_entry(1)[1], 2048)

    def test_extended_attribute_space_length_must_be_four_byte_aligned(self):
        volume = self.volume_with_entry(ea_length=25)
        with self.assertRaisesRegex(udf.UDFError, "space length"):
            volume._file_entry(1)

    def test_extended_attribute_header_tag_is_validated(self):
        ea = self.extended_attribute_space(tag_id=261)
        volume = self.volume_with_entry(ea_data=ea)
        with self.assertRaisesRegex(udf.UDFError, "header descriptor"):
            volume._file_entry(1)

    def test_extended_attribute_length_must_cover_attribute(self):
        attr = struct.pack("<IB3sI", 1, 0, bytes(3), 16)
        volume = self.volume_with_entry(ea_data=self.extended_attribute_space(attr))
        with self.assertRaisesRegex(udf.UDFError, "invalid extended attribute length"):
            volume._file_entry(1)

    def test_extended_attribute_reserved_bytes_must_be_zero(self):
        attr = struct.pack("<IB3sI", 1, 0, bytes((1, 0, 0)), 12)
        volume = self.volume_with_entry(ea_data=self.extended_attribute_space(attr))
        with self.assertRaisesRegex(udf.UDFError, "reserved bytes"):
            volume._file_entry(1)

    def test_udf_102_end_of_space_location_marks_missing_application_attributes(self):
        first = struct.pack("<IB3sI", 2048, 1, bytes(3), 52) + bytes(40)
        second = struct.pack("<IB3sI", 2048, 1, bytes(3), 56) + bytes(44)
        # Match the physical DVD: EA space 132 bytes, implementation EA at 24,
        # and the UDF 1.02 no-application-EA end marker at byte offset 131.
        ea = self.extended_attribute_space(first + second, implementation=24, application=131)
        self.assertEqual(len(ea), 132)
        volume = self.volume_with_entry(ea_data=ea)
        self.assertEqual(volume._file_entry(1)[1], 2048)

    def test_extended_attribute_location_must_point_to_attribute_start(self):
        attr = struct.pack("<IB3sI", 1, 0, bytes(3), 12)
        ea = self.extended_attribute_space(attr, implementation=25)
        volume = self.volume_with_entry(ea_data=ea)
        with self.assertRaisesRegex(udf.UDFError, "does not identify"):
            volume._file_entry(1)

    def test_extended_attribute_locations_must_be_ordered(self):
        first = struct.pack("<IB3sI", 1, 0, bytes(3), 12)
        second = struct.pack("<IB3sI", 2, 0, bytes(3), 12)
        ea = self.extended_attribute_space(first + second, implementation=36, application=24)
        volume = self.volume_with_entry(ea_data=ea)
        with self.assertRaisesRegex(udf.UDFError, "out of order"):
            volume._file_entry(1)

    def test_file_entry_maps_and_clips_discontiguous_extents(self):
        volume = self.volume_with_entry(info_length=3072, ads=((2048, 10), (2048, 20)))
        file_type, size, extents = volume._file_entry(1)
        self.assertEqual((file_type, size), (5, 3072))
        self.assertEqual([(e.lba, e.length) for e in extents], [(110, 2048), (120, 1024)])

    def test_extended_attribute_length_cannot_escape_file_entry(self):
        volume = self.volume_with_entry(ea_length=udf.BLOCK_SIZE)
        with self.assertRaisesRegex(udf.UDFError, "extended attributes exceed"):
            volume._file_entry(1)

    def test_allocation_descriptors_cannot_overlap_extended_attributes(self):
        volume = self.volume_with_entry(ea_length=1800, ad_length=80)
        with self.assertRaisesRegex(udf.UDFError, "allocation descriptors exceed"):
            volume._file_entry(1)

    def test_partial_short_allocation_descriptor_is_rejected(self):
        volume = self.volume_with_entry(ad_length=7)
        with self.assertRaisesRegex(udf.UDFError, "partial entry"):
            volume._file_entry(1)

    def test_empty_allocation_descriptor_is_rejected(self):
        volume = self.volume_with_entry(ads=((0, 10),))
        with self.assertRaisesRegex(udf.UDFError, "empty extent"):
            volume._file_entry(1)

    def test_allocation_descriptors_must_cover_information_length(self):
        volume = self.volume_with_entry(info_length=4096, ads=((2048, 10),))
        with self.assertRaisesRegex(udf.UDFError, "do not cover"):
            volume._file_entry(1)

    def test_allocation_descriptor_extent_must_fit_partition(self):
        volume = self.volume_with_entry(ads=((4096, 99),))
        with self.assertRaisesRegex(udf.UDFError, "outside the UDF partition"):
            volume._file_entry(1)

    def test_unsupported_allocation_descriptor_format_is_rejected(self):
        volume = self.volume_with_entry(flags=1)
        with self.assertRaisesRegex(udf.UDFError, "unsupported allocation descriptor format"):
            volume._file_entry(1)


    def test_unsupported_icb_strategy_type_is_rejected(self):
        volume = self.volume_with_entry()
        block = bytearray(volume._blocks(101))
        struct.pack_into("<H", block, 20, 7)
        struct.pack_into("<H", block, 8, udf._crc16(block[16:16 + struct.unpack_from("<H", block, 10)[0]]))
        block[4] = sum(block[i] for i in range(16) if i != 4) & 0xff
        volume._blocks = lambda lba, count=1: bytes(block)
        with self.assertRaisesRegex(udf.UDFError, "unsupported UDF ICB strategy type"):
            volume._file_entry(1)


    def test_supported_worm_icb_strategy_type_is_accepted(self):
        volume = self.volume_with_entry()
        block = bytearray(volume._blocks(101))
        struct.pack_into("<H", block, 20, 4096)
        struct.pack_into("<H", block, 8, udf._crc16(block[16:16 + struct.unpack_from("<H", block, 10)[0]]))
        block[4] = sum(block[i] for i in range(16) if i != 4) & 0xff
        volume._blocks = lambda lba, count=1: bytes(block)
        self.assertEqual(volume._file_entry(1)[0], 5)


class UDFDescriptorSequenceTests(unittest.TestCase):
    @staticmethod
    def build_volume(sequence, device_blocks=600, partition_start=400, partition_length=100, root_length=udf.BLOCK_SIZE, root_type=0):
        blocks = {}
        ap = bytearray(8)
        struct.pack_into("<II", ap, 0, len(sequence) * udf.BLOCK_SIZE, 300)
        blocks[256] = descriptor(2, 256, bytes(ap))
        for i, tag in enumerate(sequence):
            payload = bytearray(500)
            if tag == 5:
                struct.pack_into("<H", payload, 6, 0)
                struct.pack_into("<I", payload, 172, partition_start)
                struct.pack_into("<I", payload, 176, partition_length)
            elif tag == 6:
                struct.pack_into("<I", payload, 196, udf.BLOCK_SIZE)
                struct.pack_into("<I", payload, 232, udf.BLOCK_SIZE)
                struct.pack_into("<I", payload, 236, 0)
                struct.pack_into("<I", payload, 248, 6)
                struct.pack_into("<I", payload, 252, 1)
                payload[424:430] = bytes((1, 6, 1, 0, 0, 0))
            blocks[300 + i] = descriptor(tag, 300 + i, bytes(payload))
        fp = bytearray(400)
        struct.pack_into("<IIH", fp, 384, root_length | (root_type << 30), 1, 0)
        blocks[partition_start] = descriptor(256, 0, bytes(fp))
        ep = bytearray(udf.BLOCK_SIZE - 16)
        struct.pack_into("<H", ep, 4, 4)
        ep[11] = 4
        struct.pack_into("<Q", ep, 40, udf.BLOCK_SIZE)
        struct.pack_into("<I", ep, 156, 8)
        struct.pack_into("<II", ep, 160, udf.BLOCK_SIZE, 2)
        blocks[partition_start + 1] = descriptor(261, 1, bytes(ep))
        blocks[partition_start + 2] = UDFDirectoryHardeningTests.fid_record(
            icb_loc=1).ljust(udf.BLOCK_SIZE, b"\x00")
        def reader(lba, count):
            return b"".join(blocks.get(n, b"\x00" * udf.BLOCK_SIZE) for n in range(lba, lba + count))
        return udf.UDFVolume(reader, device_blocks=device_blocks)

    def test_valid_descriptor_sequence_maps_empty_volume(self):
        self.assertEqual(self.build_volume([1, 5, 6, 8]).scan(), {})

    def test_sequence_requires_terminating_descriptor(self):
        with self.assertRaisesRegex(udf.UDFError, "no terminating descriptor"):
            self.build_volume([1, 5, 6]).scan()

    def test_sequence_rejects_duplicate_logical_volume_descriptor(self):
        with self.assertRaisesRegex(udf.UDFError, "duplicate logical volume"):
            self.build_volume([1, 5, 6, 6, 8]).scan()

    def test_sequence_rejects_duplicate_primary_volume_descriptor(self):
        with self.assertRaisesRegex(udf.UDFError, "duplicate primary volume"):
            self.build_volume([1, 1, 5, 6, 8]).scan()

    def test_sequence_rejects_duplicate_partition_descriptor(self):
        with self.assertRaisesRegex(udf.UDFError, "duplicate partition descriptor"):
            self.build_volume([1, 5, 5, 6, 8]).scan()

    def test_sequence_requires_primary_volume_descriptor(self):
        with self.assertRaisesRegex(udf.UDFError, "primary volume"):
            self.build_volume([5, 6, 8]).scan()

    def test_descriptor_sequence_must_fit_device(self):
        with self.assertRaisesRegex(udf.UDFError, "sequence is outside the device"):
            self.build_volume([1, 5, 6, 8], device_blocks=302).scan()

    def test_root_icb_extent_must_fit_partition(self):
        with self.assertRaisesRegex(udf.UDFError, "outside the UDF partition"):
            self.build_volume([1, 5, 6, 8], partition_length=2, root_length=3 * udf.BLOCK_SIZE).scan()

    def test_root_icb_rejects_non_recorded_extent_type(self):
        with self.assertRaisesRegex(udf.UDFError, "root directory ICB extent is unsupported"):
            self.build_volume([1, 5, 6, 8], root_type=1).scan()

    def test_root_icb_rejects_multi_block_extent_unsupported_by_reader(self):
        with self.assertRaisesRegex(udf.UDFError, "root directory ICB extent"):
            self.build_volume([1, 5, 6, 8], root_length=2 * udf.BLOCK_SIZE).scan()

    def test_partition_extent_must_fit_device(self):
        with self.assertRaisesRegex(udf.UDFError, "partition is outside the device"):
            self.build_volume([1, 5, 6, 8], partition_start=550).scan()




class UDFFileReadPathTests(unittest.TestCase):
    def test_reads_discontiguous_extents_in_order_and_clips_padding(self):
        blocks = {10: b"A" * udf.BLOCK_SIZE, 20: b"B" * udf.BLOCK_SIZE}
        calls = []
        def reader(lba, count):
            calls.append((lba, count))
            return b"".join(blocks[n] for n in range(lba, lba + count))
        volume = udf.UDFVolume(reader, device_blocks=100)
        entry = (5, 2500, (udf.Extent(10, 2048), udf.Extent(20, 452)))
        data = volume._read_file(entry)
        self.assertEqual(len(data), 2500)
        self.assertEqual(data[:2048], b"A" * 2048)
        self.assertEqual(data[2048:], b"B" * 452)
        self.assertEqual(calls, [(10, 1), (20, 1)])

    def test_short_raw_device_read_is_rejected(self):
        volume = udf.UDFVolume(lambda lba, count: b"short", device_blocks=100)
        with self.assertRaisesRegex(udf.UDFError, "short raw-device read"):
            volume._read_file((5, 100, (udf.Extent(10, 100),)))

    def test_overlong_raw_device_read_is_rejected(self):
        volume = udf.UDFVolume(lambda lba, count: bytes(udf.BLOCK_SIZE * count + 1), device_blocks=100)
        with self.assertRaisesRegex(udf.UDFError, "short raw-device read"):
            volume._blocks(10)

    def test_read_rejects_extent_past_device_end(self):
        volume = udf.UDFVolume(lambda lba, count: bytes(udf.BLOCK_SIZE * count), device_blocks=10)
        with self.assertRaisesRegex(udf.UDFError, "outside the device"):
            volume._read_file((5, 2048, (udf.Extent(10, 2048),)))

    def test_read_rejects_extent_sequence_shorter_than_information_length(self):
        volume = udf.UDFVolume(lambda lba, count: bytes(udf.BLOCK_SIZE * count), device_blocks=100)
        with self.assertRaisesRegex(udf.UDFError, "ended before information length"):
            volume._read_file((5, 2048, (udf.Extent(10, 1024),)))

    def test_reader_exception_is_not_silently_converted_to_empty_data(self):
        def reader(lba, count):
            raise OSError("device disconnected")
        volume = udf.UDFVolume(reader, device_blocks=100)
        with self.assertRaisesRegex(OSError, "device disconnected"):
            volume._read_file((5, 2048, (udf.Extent(10, 2048),)))


if __name__ == "__main__":
    unittest.main()


class UDFPathCollisionTests(unittest.TestCase):
    def make_volume(self, names):
        volume = udf.UDFVolume(lambda lba, count: bytes(udf.BLOCK_SIZE * count))
        def directory(_icb):
            volume._directory_parent_icb = 1
            return [(name, 10 + i, False) for i, name in enumerate(names)]
        volume._directory = directory
        volume._file_entry = lambda _icb: (5, 0, ())
        return volume

    def test_duplicate_udf_paths_are_rejected(self):
        volume = self.make_volume(("VIDEO_TS", "VIDEO_TS"))
        with self.assertRaisesRegex(udf.UDFError, "duplicate or case-colliding"):
            volume._walk(1, "")

    def test_case_colliding_udf_paths_are_rejected(self):
        volume = self.make_volume(("VIDEO_TS", "video_ts"))
        with self.assertRaisesRegex(udf.UDFError, "duplicate or case-colliding"):
            volume._walk(1, "")
