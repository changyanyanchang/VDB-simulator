"""Check registered binary files through the same validators used by platform conversions."""
import struct
import tempfile
import unittest
from pathlib import Path

from conversion import ConversionFailure, VALIDATORS
from fixtures import group_resources


class RegisteredBinaryFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resources = {r["typeCode"]: r["content"] for r in group_resources()}

    def validate(self, code, payload):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "transfer"
            path.write_bytes(payload)
            VALIDATORS[code](path)
            self.assertEqual(path.read_bytes(), payload)

    def test_las_units_null_and_wrapped_rows_keep_original_bytes(self):
        source = self.resources["VDB_5"]
        self.validate("VDB_5", source)
        wrapped = source.replace(b"WRAP. NO", b"WRAP. YES").replace(b"0.0 -999\r\n", b"0.0\r\n-999\r\n")
        self.assertNotEqual(source, wrapped)
        self.validate("VDB_5", wrapped)
        # A file may rely on confirmed workstation well binding; a missing NULL declaration
        # does not authorize treating an arbitrary finite negative value as a null sample.
        without_optional = b"\r\n".join(s for s in source.split(b"\r\n")
                                        if not s.startswith((b"WELL.", b"NULL.", b"WRAP.")))
        self.validate("VDB_5", without_optional)

    def test_las_rejects_missing_wrong_contradictory_and_incomplete_values(self):
        source = self.resources["VDB_5"]
        for original, substitute in (
            (b"VERS. 2.0", b"MISS. 2.0"),
            (b"VERS. 2.0", b"VERS. 1.2\r\nVERS. 2.0"),
            (b"WRAP. NO", b"WRAP. other"),
            (b"WRAP. NO", b"WRAP. YES\r\nWRAP. NO"),
            (b"NULL. -999.25", b"NULL. NaN"),
            (b"NULL. -999.25", b"NULL. -999.25\r\nNULL. -999"),
            (b"WELL. SYN-01", b"WELL. SYN-01\r\nWELL. SYN-02"),
            (b"DEPT.FT", b"GR2.API"),
            (b"1.0 45.5", b"1.0"),
            (b"1.0 45.5", b"1.0 45.5 1"),
            (b"1.0 45.5", b"1.0 1e1000"),
            (b"1.0 45.5", b"1.0 null"),
        ):
            with self.subTest(substitute=substitute):
                self.assertIn(original, source)
                with self.assertRaises(ConversionFailure):
                    self.validate("VDB_5", source.replace(original,substitute))
        with self.assertRaises(ConversionFailure):
            self.validate("VDB_5", source.replace(b"WRAP. NO",b"WRAP. YES").replace(b"1.0 45.5",b"1.0"))

    def test_segy_trace_header_format_count_and_truncated_binary(self):
        source = self.resources["VDB_2067"]
        self.validate("VDB_2067", source)
        for label, content in (("partial-header", source[:3500]),("missing-traces",source[:3600]),
                               ("missing-last-byte", source[:-1])):
            with self.subTest(label=label), self.assertRaises(ConversionFailure):
                self.validate("VDB_2067", content)
        for offset, value in ((3224, 255), (3504, 1), (3714, 65535)):
            altered = bytearray(source)
            struct.pack_into(">H", altered, offset, value)
            with self.subTest(offset=offset), self.assertRaises(ConversionFailure):
                self.validate("VDB_2067", altered)
