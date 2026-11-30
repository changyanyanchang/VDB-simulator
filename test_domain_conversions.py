"""Observe the documented conversions in the bytes delivered by the platform."""
import hashlib
import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from acceptance import LocalPeer
from conversion import ConversionFailure, validate_json_file
from coordinate_models import SYNTHETIC_SURVEY_ORIGINS, index_survey_origins
from fixtures import fixture_manifest, group_resources
from scene_mapping import make_source_slice
from store import PROJECT, RECIPIENT, SCENARIO, SCENE_BATCH, Platform
from test_extended_protocol import converted, logged, running, upload


class DocumentedConversions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seeds = {r["typeCode"]: r for r in group_resources()}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def normalize(self, code, row, origins=None):
        source = self.root / "raw.json"
        source.write_text(json.dumps([row], ensure_ascii=False), encoding="utf-8")
        output = StringIO()
        validate_json_file(source, code=code, output=output, survey_origins=origins)
        return json.loads(output.getvalue())[0]

    def valid(self, code):
        return json.loads(self.seeds[code]["content"])[0]

    def test_name_cases_are_row_local_and_do_not_coerce_wrong_types(self):
        source = self.valid("VDB_1")
        for missing, kept in (("Well_Name", "Wellbore_Name"), ("Wellbore_Name", "Well_Name")):
            for variant in ("absent", None, "", " \t"):
                row = dict(source)
                del row[missing]
                if variant != "absent":
                    row[missing] = variant
                self.assertEqual(self.normalize("VDB_1", row)[missing], source[kept])
            for invalid in (23, False, ["name"], {}):
                with self.assertRaises(ConversionFailure) as exc:
                    self.normalize("VDB_1", {**source, missing: invalid})
                self.assertEqual(exc.exception.code, "SoftDataFormatError")
        self.assertEqual(self.normalize("VDB_1", source), source)
        with self.assertRaises(ConversionFailure) as exc:
            self.normalize("VDB_1", {**source, "Well_Name": None, "Wellbore_Name": " "})
        self.assertEqual(exc.exception.code, "ItemValueNUllError")

    def test_wire_download_and_scene_reopen_preserve_source_and_fill_per_record(self):
        seed = dict(self.seeds["VDB_1"])
        standard = self.valid("VDB_1")
        a, b = dict(standard), dict(standard)
        del a["Well_Name"]
        del b["Wellbore_Name"]
        rows = [a, b, standard]
        seed["content"] = json.dumps(rows, ensure_ascii=False).encode()
        seed["sha256"] = hashlib.sha256(seed["content"]).hexdigest()
        expected = [{**a, "Well_Name": a["Wellbore_Name"]}, {**b, "Wellbore_Name": b["Well_Name"]}, standard]
        download_only = dict(seed, resourceId="unmodified-wellhead-file", scene=False)
        with patch("store.seed_resources", return_value=[seed, download_only]):
            with running() as ports:
                sender = logged(ports)
                # This source has never been processed by a scene. Exercise the
                # independent §4.9 file converter, not just the §4.23 result.
                query = {"types":[seed["typeId"]], "bot":seed["bot"], "current":1, "size":10}
                original_resource = sender.call("POST", "/exchange/getResourceList", query)["records"][0]
                self.assertEqual(original_resource["resourceId"], download_only["resourceId"])
                raw_selector = {"bot":seed["bot"], "typeId":seed["typeId"],
                                "resources":[{"resourceId":download_only["resourceId"]}]}
                logs = sender.call("POST", "/exchange/downloadResources", raw_selector)
                independent_id = converted(self, sender, [logs[0]["logId"]])[0]["fileId"]
                self.assertNotEqual(original_resource["vdbFileId"], independent_id)
                self.assertEqual(json.loads(sender.call("GET", "/exchange/downloadFile/" + independent_id, raw=True)), expected)
                scene = LocalPeer(ports[1]); scene.login()
                push = {"scenarioId": SCENARIO, "dataSource": "sim-source", "projectId": PROJECT,
                        "dtoList": [{"id": seed["resourceId"], "typeId": seed["typeId"]}]}
                self.assertTrue(scene.call("POST", "/exchangeResource/oioToSoftware", push))
                receipt = scene.call("POST", "/pushDataMsg/resourceList?pushDataBachId=" + SCENE_BATCH)
                self.assertEqual(receipt[0]["status"], "SUCCESS")
                selection = {"bot": seed["bot"], "typeId": seed["typeId"], "resources": [{"resourceId": seed["resourceId"]}]}
                logs = sender.call("POST", "/exchange/downloadResources", selection)
                file_id = converted(self, sender, [logs[0]["logId"]])[0]["fileId"]
                self.assertEqual(json.loads(sender.call("GET", "/exchange/downloadFile/" + file_id, raw=True)), expected)
            state = self.root / "persistent"
            platform = Platform(state, True)
            with platform.session() as db:
                job = platform.convert(db, raw_selector)[0]["logId"]
            for _ in range(3):
                with platform.session() as db:
                    final = platform.statuses(db, [job])[0]
            self.assertEqual(final["statusCode"], "SUCCESS")
            reopened = Platform(state, False)
            with reopened.session() as db:
                source = db.execute("SELECT f.sha FROM files f JOIN conversion_inputs c ON c.file_id=f.id "
                                    "WHERE c.log_id=? AND c.ordinal=0", (job,)).fetchone()
                self.assertEqual((reopened.blobs/source[0]).read_bytes(), seed["content"])
                result = db.execute("SELECT sha FROM files WHERE id=?", (final["fileId"],)).fetchone()
                self.assertEqual(json.loads((reopened.blobs/result[0]).read_bytes()), expected)
                audit = db.execute("SELECT source_sha,output_sha FROM scene_files").fetchone()
                self.assertEqual((reopened.blobs / audit["source_sha"]).read_bytes(), make_source_slice(seed))
                self.assertEqual(json.loads((reopened.blobs / audit["output_sha"]).read_bytes()), expected)
                visible = db.execute("SELECT files FROM resources WHERE id=? AND visible=1", (seed["resourceId"],)).fetchone()
                digest = db.execute("SELECT sha FROM files WHERE id=?", (json.loads(visible[0])[0],)).fetchone()[0]
                self.assertEqual(digest, audit["output_sha"])

    def test_uploaded_original_and_independently_downloaded_converted_file(self):
        seed = self.seeds["VDB_1"]
        original = self.valid("VDB_1")
        del original["Well_Name"]
        payload = json.dumps([original], ensure_ascii=False).encode()
        with running() as ports:
            sender = logged(ports)
            receiver = LocalPeer(ports[1]); receiver.login()
            source_id = upload(ports[1], sender.ticket, {**seed, "content": payload})
            resource = {k: seed[k] for k in ("typeId", "bot", "bo", "resourceName")}
            resource.update(fileIds=source_id, resourceId="result-aliased-well")
            ids = sender.call("POST", "/exchange/saveResourceList",
                              {"resourceList": [resource], "receivers": [RECIPIENT]})
            published_id = converted(self, sender, ids)[0]["fileId"]
            self.assertNotEqual(source_id, published_id)
            self.assertEqual(sender.call("GET", "/exchange/downloadFile/" + source_id, raw=True), payload)
            packages = receiver.call("GET", "/exchange/searchAllPackageList?current=1&size=2")
            resources = receiver.call("GET", "/exchange/getResourceListBySynergistic?current=1&size=5&packageId=" +
                                      packages["records"][0]["id"])
            self.assertEqual(resources["records"][0]["vdbFileId"], published_id)
            result = receiver.call("GET", "/exchange/downloadFile/" + published_id, raw=True)
            self.assertEqual(json.loads(result), [{**original, "Well_Name": original["Wellbore_Name"]}])

    def test_depth_formulas_derive_only_from_paired_axes_and_check_supplied_values(self):
        complete = self.valid("VDB_3")
        source = dict(complete)
        source["Top_MD"] = source.pop("MD")
        source["Measure_Thickness"] = None
        del source["Vertical_Thickness"]
        self.assertEqual(self.normalize("VDB_3", source), complete)
        for field in ("Measure_Thickness", "Vertical_Thickness"):
            with self.assertRaises(ConversionFailure) as exc:
                self.normalize("VDB_3", {**complete, field: -300})
            self.assertEqual(exc.exception.code, "TransRecordsError")
        del source["Top_MD"], source["TOP_TVD"], source["Measure_Thickness"]
        limited = self.normalize("VDB_3", source)
        self.assertNotIn("MD", limited)
        self.assertNotIn("Measure_Thickness", limited)
        self.assertNotIn("Vertical_Thickness", limited)
        del source["TVDSS"]
        with self.assertRaises(ConversionFailure) as exc:
            self.normalize("VDB_3", source)
        self.assertEqual(exc.exception.code, "ItemValueNUllError")
        for level in ("界", "系", "统", "组", "段", "亚段"):
            self.assertEqual(self.normalize("VDB_3", {**complete, "STRATA_LEVEL": level})["STRATA_LEVEL"], level)
        with self.assertRaises(ConversionFailure):
            self.normalize("VDB_3", {**complete, "STRATA_LEVEL": "unknown"})

    def test_only_explicit_projected_wellhead_registration_derives_survey_xy(self):
        origins = index_survey_origins(SYNTHETIC_SURVEY_ORIGINS)["32650"]
        source = self.valid("VDB_4")
        partial = {k: v for k, v in source.items() if k not in ("Coord_X", "Coord_Y")}
        self.assertEqual(self.normalize("VDB_4", partial, origins), source)
        self.assertEqual(self.normalize("VDB_4", partial), partial)
        without_evidence = dict(SYNTHETIC_SURVEY_ORIGINS[0])
        del without_evidence["offsetReferenceEvidence"]
        self.assertEqual(index_survey_origins([without_evidence]), {})
        registrations = fixture_manifest()["groups"]
        fields = {"offsetReference", "offsetReferenceEvidence"}
        self.assertEqual([g["typeCode"] for g in registrations if fields & g.keys()], ["VDB_4"])
        survey = next(g for g in registrations if g["typeCode"] == "VDB_4")
        self.assertEqual({k:survey[k] for k in fields}, {k:SYNTHETIC_SURVEY_ORIGINS[0][k] for k in fields})
        self.assertTrue(all(fields.isdisjoint(row) for row in survey["rows"]))
        other = {**partial, "Wellbore_Name": "ANOTHER"}
        self.assertEqual(self.normalize("VDB_4", other, origins), other)
        with self.assertRaises(ConversionFailure) as exc:
            self.normalize("VDB_4", {**source, "Coord_X": 0}, origins)
        self.assertEqual(exc.exception.code, "TransRecordsError")
        with self.assertRaises(ValueError):
            index_survey_origins([{**SYNTHETIC_SURVEY_ORIGINS[0], "crs": "EPSG:4326"}])
        duplicate = SYNTHETIC_SURVEY_ORIGINS * 2
        with self.assertRaises(ValueError):
            index_survey_origins(duplicate)

    def test_survey_and_thickness_conversions_reach_the_receiver(self):
        with running() as ports:
            sender = logged(ports)
            model = next(m for m in sender.call("GET", "/resource/modelResources?upload=true") if m["typeCode"] == "VDB_4")
            self.assertFalse({"offsetReference", "offsetReferenceEvidence"} & model.keys())
            receiver = LocalPeer(ports[1])
            receiver.login()
            packet, expected = [], {}
            for code, derived in (("VDB_3", ("Measure_Thickness", "Vertical_Thickness")),
                                  ("VDB_4", ("Coord_X", "Coord_Y"))):
                seed = self.seeds[code]
                complete = self.valid(code)
                source = {k:v for k,v in complete.items() if k not in derived}
                if code == "VDB_3":
                    source["Top_MD"] = source.pop("MD")
                raw = json.dumps([source], ensure_ascii=False).encode()
                file_id = upload(ports[1], sender.ticket, {**seed, "content":raw})
                record = {k:seed[k] for k in ("typeId", "bot", "bo", "crs", "resourceName")}
                record.update(resourceId="derived-" + code, fileIds=file_id)
                packet.append(record)
                expected[record["resourceId"]] = [complete]
            ids = sender.call("POST", "/exchange/saveResourceList", {"resourceList":packet})
            converted(self, sender, ids)
            packages = receiver.call("GET", "/exchange/searchAllPackageList?current=1&size=2")
            received = receiver.call("GET", "/exchange/getResourceListBySynergistic?current=1&size=5&packageId=" +
                                     packages["records"][0]["id"])["records"]
            self.assertEqual({r["id"] for r in received}, set(expected))
            for record in received:
                payload = receiver.call("GET", "/exchange/downloadFile/" + record["vdbFileId"], raw=True)
                self.assertEqual(json.loads(payload), expected[record["id"]])

    def test_unknown_depth_horizon_types_fault_groups_and_finite_numbers(self):
        for name in ("Inline", "Crossline", "Survey_Name"):
            with self.assertRaises(ConversionFailure) as exc:
                self.normalize("VDB_314", dict(self.valid("VDB_314"), **{name: "guess"}))
            self.assertEqual(exc.exception.code, "DataModelMappingMissError")
        for code in ("VDB_301", "VDB_303", "VDB_308"):
            self.assertEqual(self.normalize(code, {**self.valid(code), "Index": 1})["Index"], 1)
            for value in (0, -1, False, 1.5):
                with self.assertRaises(ConversionFailure):
                    self.normalize(code, {**self.valid(code), "Index": value})
        with self.assertRaises(ConversionFailure):
            self.normalize("VDB_1", {**self.valid("VDB_1"), "X": 10**310})


if __name__ == "__main__":
    unittest.main()
