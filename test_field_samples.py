import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from a02_samples import UNCONFIRMED_STANDARD
from check_fixtures import verify_matrix
from conversion import ConversionFailure, STANDARD, validate_json_file
from field_samples import build_samples, decode_segy_fields, write_local_inputs, write_reports
from fixtures import fixture_manifest, group_resources
from group_expectations import FIELDS, GROUPS
from local_field_samples import local_field_samples


class FieldCoverageTests(unittest.TestCase):
    def test_known_local_project_types(self):
        from local_field_samples import validate_local_fields
        data=local_field_samples()
        for key,value in (("22",None),("23",True),("23",0.001),("86","MD"),("89",123),
                          ("90",False),("97",[float("inf")]),("150"," "),("153",[]),
                          ("161",[]),("162","层"),("163",1),("165",False)):
            with self.subTest(field=key), self.assertRaisesRegex(ValueError,key):
                validate_local_fields({**data,key:value})
        validate_local_fields({**data,"23":-0.01,"97":[None,-999,0],"162":[],"165":"001"})

    def test_local_evidence_rules(self):
        from local_field_samples import EVIDENCE_TYPES, validate_local_evidence
        values=local_field_samples()
        for category in EVIDENCE_TYPES:
            example={**values,"170":category,"171":"测"*64,"172":"岩"*1000,"173":"𠀀"*128}
            validate_local_evidence(example)
            if category!="测井相":
                del example["173"]
                validate_local_evidence(example)
        for key in ("167","168","169","170","172","173"):
            example=dict(values)
            del example[key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                validate_local_evidence(example)
        for key,value in (("167",123),("168",True),("169","155"),("168",140.501),
                          ("169",float("inf")),("170","未登记类别"),("171","井"*65),
                          ("172","岩"*1001),("172"," "),("173","𠀀"*129),("173","  ")):
            with self.subTest(field=key), self.assertRaises(ValueError):
                validate_local_evidence({**values,key:value})

    @classmethod
    def setUpClass(cls):
        cls.resources = group_resources()
        cls.local = local_field_samples()

    def test_178_source_rows_include_native_pending_binary_and_protocol_values(self):
        samples = build_samples(self.resources, self.local)
        by_row = {s["row"]: s for s in samples}
        self.assertEqual(list(by_row), list(range(4, 182)))
        self.assertEqual(len({s["groupRow"] for s in samples}), 25)
        self.assertEqual({n for n, s in by_row.items() if s["carrier"] == "project-local"},
                         set(map(int, self.local)))
        for n in [35, 41, 86, 87, 88, 89, 90, 97, 150, 153, 161, 166]:
            self.assertEqual(by_row[n]["carrier"], "project-local")
        self.assertEqual(by_row[27]["modelKeys"], ["MD"])
        self.assertEqual(by_row[66]["value"][0], {"Rock_Density": 2.36, "Grain_Density": 2.65})
        self.assertEqual(len(by_row[134]["value"]), 4)
        self.assertEqual(by_row[137]["value"][0], {"Inline": "001"})
        self.assertEqual(by_row[142]["value"][0], {"Z": 600.25})
        self.assertEqual(set(by_row[178]["value"]), {"packageId", "pushDataBachId"})
        self.assertNotEqual(by_row[178]["value"]["packageId"], by_row[178]["value"]["pushDataBachId"])
        self.assertEqual(by_row[178]["carrier"], "metadata-example")
        self.assertTrue(all(s["value"] is not None for s in samples))
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            counts = write_reports(folder, samples, self.resources)
            self.assertEqual(sum(counts.values()), sum(len(s) for s in STANDARD.values()))
            self.assertEqual(counts["candidate-only"], 3)
            self.assertEqual(json.loads((folder / "field-samples.json").read_text(encoding="utf-8")), samples)
            pending = json.loads((folder / "pending-fields-and-directions.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual({f["row"] for f in pending["projectFields"]}, {31, 48, 86, 137, 138, 142, 181})
            self.assertEqual({s["field"] for s in pending["untypedStandardKeys"]}, {"Survey_Name", "Inline", "Crossline"})

    def test_all_typed_standard_fields_accept_values_and_reject_wrong_wire_type(self):
        count = 0
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "candidate.json"
            verify_matrix(path)
            for r in self.resources:
                code = r["typeCode"]
                if code not in STANDARD:
                    continue
                path.write_bytes(r["content"])
                validate_json_file(path, code=code)
                rows = json.loads(r["content"])
                for key, (kind, _places, _required) in STANDARD[code].items():
                    with self.subTest(code=code, field=key):
                        if key in UNCONFIRMED_STANDARD.get(code, {}):
                            self.assertTrue(all(key not in row for row in rows))
                            continue
                        record = next(row for row in rows if row.get(key) is not None)
                        count += 1
                        invalid = dict(record)
                        invalid[key] = 117 if (kind.lower() in ("string", "date") or not kind) else "not a number"
                        path.write_text(json.dumps([invalid], ensure_ascii=False), encoding="utf-8")
                        with self.assertRaises(ConversionFailure) as rejected:
                            validate_json_file(path, code=code)
                        self.assertEqual(rejected.exception.code, "SoftDataFormatError")
        self.assertEqual(count, 337)

    def test_las_and_segy_source_values_are_read_from_actual_bytes(self):
        rows = {s["row"]: s["value"] for s in build_samples(self.resources, self.local)}
        self.assertEqual(rows[93], "GR")
        self.assertEqual(rows[94], "API")
        self.assertEqual(rows[95], {"axis": "DEPT", "unit": "FT", "samples": [-1.0, 0.0, 1.0]})
        self.assertEqual(rows[96], {"null": -999.25, "raw": [-999.25, -999, 45.5], "values": [None, -999, 45.5]})
        self.assertEqual(rows[151], {"inlineRange": [10, 11], "crosslineRange": [20, 21], "traceCount": 4})
        self.assertEqual(rows[152]["binaryIntervalUs"], 2000)
        self.assertEqual(rows[152]["traceIntervalUs"], [2000] * 4)
        self.assertEqual(rows[152]["delayMs"], [0] * 4)
        self.assertEqual(rows[154], [[-n, 0, n + .25, n + .5] for n in range(1, 5)])
        segy = next(r for r in self.resources if r["typeCode"] == "VDB_2067")
        with self.assertRaisesRegex(ValueError, "Partial trace"):
            decode_segy_fields(segy["content"][:-1], segy["fileName"])

    def test_local_cases_have_actual_map_members_and_cannot_leak_into_wire(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            write_local_inputs(root)
            local = json.loads((root / "local-field-samples.json").read_text(encoding="utf-8"))
            self.assertEqual(local, fixture_manifest()["localFieldSamples"])
            for member, digest in local["166"].items():
                self.assertEqual(hashlib.sha256((root / member).read_bytes()).hexdigest(), digest)
            self.assertEqual((root / "local-synthetic-facies.wld").read_text().splitlines(),
                             ["25.0", "0.0", "0.0", "-25.0", "501450.0", "3320410.0"])
            self.assertEqual(bytes((root / "local-synthetic-facies.ppm").read_bytes()).split()[:4],
                             [b"P3", b"2", b"1", b"255"])
            missing = dict(local)
            del missing["86"]
            with self.assertRaisesRegex(ValueError, "86"):
                build_samples(self.resources, missing)
            missing_wire = copy.deepcopy(self.resources)
            layer = next(r for r in missing_wire if r["typeCode"] == "VDB_3")
            data = json.loads(layer["content"])
            del data[0]["MD"]
            layer["content"] = json.dumps(data).encode()
            with self.assertRaisesRegex(ValueError, "27"):
                build_samples(missing_wire, local)
            blocked = {g["sourceRow"] for g in GROUPS if g["kind"] != "dataset" or g["download"] == "待确认"}
            self.assertEqual(blocked, {22, 162, 167, 174})
            self.assertEqual({f["group"] for f in FIELDS if str(f["row"]) in local} & blocked, {22, 162, 167})


if __name__ == "__main__":
    unittest.main()
