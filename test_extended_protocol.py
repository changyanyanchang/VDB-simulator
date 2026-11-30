"""End-to-end loopback checks for secondary lookups, alternate document layouts and direct delivery."""
import hashlib
import json
import threading
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from pathlib import Path
from urllib.parse import urlencode

from acceptance import LocalPeer
from fixtures import seed_resources
from conversion import ERROR_TYPES, VALIDATORS
from server import FIXTURE_LOGIN, LocalServer, PLATFORM_SOFTWARE, PREFIX, Simulator
from site_fixtures import SITE_RESOURCE, site_sample
from store import PACKAGE, PROJECT, RECIPIENT, SCENARIO, SCENE_BATCH, SOFTWARE, VERSION, Platform
from test_protocol import form, request


@contextmanager
def running(**settings):
    with tempfile.TemporaryDirectory() as folder, LocalServer(0) as helper, LocalServer(0) as api:
        state = Simulator(Path(folder), False, False, **settings)
        state.base = f"http://127.0.0.1:{api.server_port}{PREFIX}"
        for server, is_helper in ((helper,True),(api,False)):
            server.simulator, server.helper = state, is_helper
        threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (helper,api)]
        for t in threads: t.start()
        try:
            yield helper.server_port, api.server_port
        finally:
            helper.shutdown()
            api.shutdown()
            for t in threads: t.join()


def helper_json(port, path, body):
    status, _, payload = request(port, "POST", path, json.dumps(body), {"Content-Type":"application/json"})
    return status, json.loads(payload)


def logged(ports, software=SOFTWARE, version=VERSION):
    h,a = ports
    status, response = helper_json(h, "/getTicket", {"software":software,"softwareVersion":version})
    assert status == 200 and response["code"] == 0, response["msg"]
    p = LocalPeer(a)
    p.ticket = response["data"]["ticket"]
    return p


def upload(api, ticket, seed):
    body, mime = form([("fileContent",seed["fileName"],seed["content"])])
    status, _, raw = request(api,"POST",PREFIX+"/exchange/uploadFile",body,{"Ticket":ticket,"Content-Type":mime})
    assert status == 200 and json.loads(raw)["code"] == 0
    return json.loads(raw)["data"]


def converted(test, peer, ids, state="SUCCESS"):
    for expected in ("WAIT","PROCESS",state):
        status = peer.call("POST","/exchange/getDownloadStatus",ids)
        test.assertCountEqual([x["id"] for x in status], ids)
        test.assertEqual({x["statusCode"] for x in status},{expected})
    return status


class ExtendedProtocol(unittest.TestCase):
    def test_registered_lookups_scene_mapping_and_push_failure(self):
        s = seed_resources()[0]
        with running(failed_scene_resources=[s["resourceId"]]) as ports:
            sender=logged(ports)
            receiver=LocalPeer(ports[1]);receiver.login()
            sources=sender.call("GET","/basic/sourceList")
            self.assertIn(("sim-source",SOFTWARE,VERSION),[(s["softwareId"],s["software"],s["versionEx"]) for s in sources])
            shape=helper_json(ports[0],"/decryptTicket",{"ticket":sender.ticket})[1]["data"]
            self.assertEqual(shape,{"software":SOFTWARE,"softwareVersion":VERSION,"loginName":FIXTURE_LOGIN})
            self.assertEqual(helper_json(ports[0],"/decryptTicket",{"ticket":receiver.ticket})[1]["code"],1)
            self.assertEqual(helper_json(ports[0],"/logout",{})[0],410)
            area=sender.call("GET","/resource/pageBosByArea?size=1&bo=work")
            self.assertEqual((area["total"],area["records"][0]["id"]),(1,"sim-area"))
            projects=sender.call("GET","/projectBoRelInfo/getProjectList?projectName=Synthetic&userName=sim-user")
            self.assertEqual(projects["records"][0]["projectId"],PROJECT)
            projects=sender.call("GET","/projectBoRelInfo/getProjectList?"+urlencode({"size":3001,"userName":shape["loginName"]}))
            self.assertEqual([p["projectId"] for p in projects["records"]],[PROJECT])
            self.assertEqual(sender.call("GET","/projectBoRelInfo/getProjectList?userName=unassigned")["total"],0)
            owners="/resource/pageBosByBot?"+urlencode({"bot":"wellbore","projectId":PROJECT,"bo":"SIDE"})
            self.assertTrue(all("SIDE" in row["name"] for row in sender.call("GET",owners)["records"]))
            self.assertGreater(sender.call("GET",owners)["total"],0)
            self.assertEqual(sender.call("GET",owners.replace(PROJECT,"unknown"))["total"],0)
            for peer in (sender,receiver):
                models=peer.call("GET","/softScenarioMapping/queryDatasetMapping?"+urlencode(
                    {"scenarioId":SCENARIO,"software":SOFTWARE,"version":VERSION}))
                self.assertEqual({m["vdbDatasetCode"] for m in models},{s["typeCode"] for s in seed_resources() if s["scene"]})
                mapping=next(m for m in models if m["vdbDatasetId"]==s["typeId"])
                fields=peer.call("POST","/softScenarioMapping/queryDataItems",[mapping["id"]])
                self.assertTrue({"MD","Bottom_MD","Strata_Name"} <= {f["vdbDataitemCode"] for f in fields})
                self.assertIn(("dev_com_formation_div_strata_top_md","MD"),
                              [(f["platformDataitemCode"],f["vdbDataitemCode"]) for f in fields])
                self.assertTrue(all(f["datasetMappingId"]==mapping["id"] for f in fields))
                peer.call("POST","/softScenarioMapping/queryDataItems",{"mappingIds":[mapping["id"]]},expect_rejection=True)
            crs=sender.call("POST","/crs/getCrsListByPage?isCodeSearch=true&keyword=4326")
            self.assertEqual([x["code"] for x in crs],["4326"])
            self.assertTrue(crs[0]["wkt"].startswith("GEOGCS["))
            push={"dataSource":"sim-source","scenarioId":SCENARIO,"projectId":PROJECT,
                  "dtoList":[{"id":s["resourceId"],"typeId":s["typeId"]}]}
            self.assertTrue(receiver.call("POST","/exchangeResource/oioToSoftware",push))
            rows=receiver.call("POST","/pushDataMsg/resourceList?pushDataBachId="+SCENE_BATCH)
            self.assertEqual([(x["resourceId"],x["status"]) for x in rows],[(s["resourceId"],"FAIL")])
            self.assertTrue(rows[0]["errorDetail"])
            self.assertEqual(sender.call("POST","/exchange/getResourceList",
                {"bot":s["bot"],"types":[s["typeId"]],"current":1,"size":10})["total"],0)

    def test_deployment_selected_shapes(self):
        with running(mapping_body="object",crs_parameters="body",software="synthetic-alt",version="2.0") as ports:
            sender=logged(ports,"synthetic-alt","2.0")
            self.assertEqual(helper_json(ports[0],"/getTicket",{"software":SOFTWARE,"softwareVersion":VERSION})[1]["code"],1)
            fields=sender.call("POST","/softScenarioMapping/queryDataItems",{"mappingIds":["map-sim-strata"]})
            self.assertIn("Well_Name",{r["vdbDataitemCode"] for r in fields})
            sender.call("POST","/softScenarioMapping/queryDataItems",["map-sim-strata"],expect_rejection=True)
            data=sender.call("POST","/crs/getCrsListByPage",{"isCodeSearch":False,"keyword":"UTM","size":1})
            self.assertEqual([x["code"] for x in data],["32650"])
            sender.call("POST","/crs/getCrsListByPage?isCodeSearch=false",expect_rejection=True)

    def test_independent_professional_receiver(self):
        with running(required_metadata=True) as ports:
            sender=logged(ports);recipient=logged(ports,PLATFORM_SOFTWARE)
            start="/exchange/packageNameList?current=1&size=10"
            self.assertEqual(recipient.call("GET",start)["total"],0)
            models=sender.call("GET","/resource/modelResources?upload=true&relatedSoftwareId=sim-receiver")
            s=seed_resources()[0]
            model=next(m for m in models if m["typeId"]==s["typeId"])
            self.assertTrue(model["metaFeilds"][0]["metaDataDtos"][0]["required"])
            fid=upload(ports[1],sender.ticket,s)
            result={k:s[k] for k in ("bo","bot","typeId","resourceName")}
            result.update(resourceId="sim-directed-result",fileIds=fid)
            packet={"resourceList":[result],"receivers":[RECIPIENT]}
            sender.call("POST","/exchange/saveResourceList",packet,expect_rejection=True)
            result["metadatas"]=[{"metaCode":"reviewRef","metaDataValue":"SYN-REVIEW-01"}]
            ids=sender.call("POST","/exchange/saveResourceList",packet)
            recipient.call("POST","/exchange/getDownloadStatus",ids,expect_rejection=True)
            converted(self,sender,ids)
            unaddressed={**result,"resourceId":"sim-not-directed"}
            other=sender.call("POST","/exchange/saveResourceList",{"resourceList":[unaddressed]})
            converted(self,sender,other)
            package=recipient.call("GET",start)
            self.assertEqual(package["total"],1)
            package_id=package["records"][0]["id"]
            models=recipient.call("GET","/resource/modelResources?upload=false&packageId="+package_id)
            self.assertEqual([m["typeId"] for m in models],[s["typeId"]])
            rows=recipient.call("POST","/exchange/getResourceList",{"bot":s["bot"],"types":[s["typeId"]],
                "current":1,"size":10,"packageId":package_id})
            self.assertEqual([r["resourceId"] for r in rows["records"]],["sim-directed-result"])
            def select(rid):
                return {"typeId":s["typeId"],"bot":s["bot"],"resources":[{"resourceId":rid}]}
            recipient.call("POST","/exchange/downloadResources",select("sim-not-directed"),expect_rejection=True)
            receipt=recipient.call("POST","/exchange/downloadResources",select("sim-directed-result"))
            download_ids=[x["logId"] for x in receipt]
            sender.call("POST","/exchange/getDownloadStatus",download_ids,expect_rejection=True)
            files=converted(self,recipient,download_ids)
            self.assertEqual(recipient.call("GET","/exchange/downloadFile/"+files[0]["fileId"],raw=True),s["content"])
            recipient.call("POST","/exchange/saveResourceList",packet,expect_rejection=True)

    def test_site_profile_duplicate_rows_and_incomplete_producer(self):
        with running(profile="site-sample") as ports:
            s=site_sample();sender=logged(ports)
            query={"types":[s["typeId"]],"bot":s["bot"],"current":1,"size":1,"projectId":PROJECT}
            first=sender.call("POST","/exchange/getResourceList",query)
            second=sender.call("POST","/exchange/getResourceList",{**query,"current":2})
            self.assertEqual(first["total"],2)
            self.assertEqual(first["records"],second["records"])
            self.assertEqual([r["resourceId"] for r in first["records"]],[SITE_RESOURCE])
            single=sender.call("POST","/exchange/getResourceList",{**query,"packageId":PACKAGE})
            self.assertEqual((single["total"],single["records"][0]["bo"]),(1,""))
            self.assertEqual(request(ports[1],"POST",PREFIX+"/basic/relatedSoftwareList",headers={"Ticket":sender.ticket})[0],500)
            logs=sender.call("POST","/exchange/downloadResources",{"bot":s["bot"],"typeId":s["typeId"],
                "resources":[{"resourceId":SITE_RESOURCE}]})
            states=converted(self,sender,[logs[0]["logId"]])
            self.assertNotEqual(states[0]["fileId"],single["records"][0]["vdbFileId"])
            raw=sender.call("GET","/exchange/downloadFile/"+states[0]["fileId"],raw=True)
            self.assertEqual(hashlib.sha256(raw).hexdigest(),"976e8fe988bfd4c18e777b8a686cba761ec92836311fe2839f6e6fa75a599bcc")
            self.assertEqual(len(json.loads(raw)),8)
            self.assertTrue(all(r["Well_Name"]=="SYN-TOPS-REVIEW" and "Bottom_MD" not in r for r in json.loads(raw)))

    def test_wkt_coordinate_transform_both_directions(self):
        s=next(item for item in seed_resources() if item["typeCode"]=="VDB_1")
        with running() as ports:
            sender=logged(ports)
            scene=LocalPeer(ports[1]);scene.login()
            scene.call("POST","/exchangeResource/oioToSoftware",{"scenarioId":SCENARIO,"dataSource":"sim-source",
                       "dtoList":[{"id":s["resourceId"],"typeId":s["typeId"]}]})
            target=sender.call("POST","/crs/getCrsListByPage?isCodeSearch=true&keyword=3857")[0]["wkt"]
            logs=sender.call("POST","/exchange/downloadResources",{"resources":[{"resourceId":s["resourceId"]}],
                   "bot":s["bot"],"typeId":s["typeId"],"crs":target})
            file_id=converted(self,sender,[logs[0]["logId"]])[0]["fileId"]
            raw=sender.call("GET","/exchange/downloadFile/"+file_id,raw=True)
            transformed=json.loads(raw)[0]
            # Checked independently with PROJ using the explicit geographic source coordinates.
            self.assertAlmostEqual(transformed["X"],13026054.55664,places=3)
            self.assertAlmostEqual(transformed["Y"],3505435.41751,places=3)
            self.assertEqual(transformed["Horizontal_coordinate_system"],"EPSG:3857")
            inbound=upload(ports[1],sender.ticket,{**s,"content":raw})
            resource={k:s[k] for k in ("bot","bo","typeId","resourceName")}
            resource.update(crs=target,fileIds=inbound,resourceId="projected-result")
            receipt=sender.call("POST","/exchange/saveResourceList",{"resourceList":[resource]})
            converted(self,sender,receipt)
            listing=scene.call("GET","/exchange/getResourceListBySynergistic?current=1&size=10")
            self.assertEqual(listing["total"],1)
            received=json.loads(scene.call("GET","/exchange/downloadFile/"+listing["records"][0]["vdbFileId"],raw=True))[0]
            self.assertAlmostEqual(received["X"],501450.26340,places=3)
            self.assertAlmostEqual(received["Y"],3320410.78284,places=3)
            self.assertEqual(received["Horizontal_coordinate_system"],"EPSG:32650")
            self.assertEqual((received["Longitude"],received["Latitude"]),(117.015039,30.014668))

    def test_registered_multifile_result(self):
        seed=seed_resources()[0]
        with running(strata_members=["main.json","side.json"]) as ports:
            sender=logged(ports)
            platform=LocalPeer(ports[1]);platform.login()
            rows=json.loads(seed["content"])
            parts=[json.dumps([row],ensure_ascii=False).encode() for row in rows]
            self.assertEqual(len(parts),2)
            ids=[upload(ports[1],sender.ticket,{**seed,"fileName":name,"content":data})
                 for name,data in zip(("main.json","side.json"),parts)]
            item={k:seed[k] for k in ("bo","bot","typeId","resourceName")}
            item["resourceId"]="multi-strata"
            def submit(files,ok):
                return sender.call("POST","/exchange/saveResourceList",
                    {"resourceList":[{**item,"fileIds":",".join(files)}]},expect_rejection=not ok)
            submit(ids[:1],False)
            submit(reversed(ids),False)
            logs=submit(ids,True)
            converted(self,sender,logs)
            received=platform.call("GET","/exchange/getResourceListBySynergistic?current=1&size=10")
            self.assertEqual([r["id"] for r in received["records"]],["multi-strata","multi-strata"])
            actual=[platform.call("GET","/exchange/downloadFile/"+r["vdbFileId"],raw=True) for r in received["records"]]
            self.assertEqual(actual,parts)

    def test_multipart_string_profile_and_diagnostic(self):
        with running(multipart_numbers="string",conversion_fault="FileDownTimeout") as ports:
            sender=logged(ports)
            task="/exchange/getMultipartlargefile"
            req={"fileName":"size-plan.bin","totalSize":"4294967297","partSize":"134217728"}
            plan=sender.call("POST",task,req)
            self.assertEqual((len(plan["parts"]),plan["parts"][-1]["partNumber"]),(33,33))
            sender.call("POST",task,{**req,"totalSize":4294967297},expect_rejection=True)
            seed=next(s for s in seed_resources() if not s["scene"])
            logs=sender.call("POST","/exchange/downloadResources",{"typeId":seed["typeId"],"bot":seed["bot"],
                             "resources":[{"resourceId":seed["resourceId"]}]})
            ids=[logs[0]["logId"]]
            failed=converted(self,sender,ids,"FAIL")
            self.assertEqual(failed[0]["errorType"],"FileDownTimeout")
            self.assertEqual(failed,sender.call("POST","/exchange/getDownloadStatus",ids))
            self.assertNotIn("fileId",failed[0])

    def test_all_documented_diagnostic_codes_are_terminal(self):
        with tempfile.TemporaryDirectory() as folder:
            seed=next(s for s in seed_resources() if not s["scene"])
            for code in ERROR_TYPES:
                with self.subTest(code=code):
                    platform=Platform(folder,False,conversion_fault=code)
                    with platform.session() as db:
                        rid=platform.convert(db,{"bot":seed["bot"],"typeId":seed["typeId"],
                                             "resources":[{"resourceId":seed["resourceId"]}]})[0]["logId"]
                    for state in ("WAIT","PROCESS","FAIL","FAIL"):
                        with platform.session() as db:
                            result=platform.statuses(db,[rid])[0]
                            self.assertEqual(result["statusCode"],state)
                            if state=="FAIL": self.assertEqual(result["errorType"],code)

    def test_fixture_upgrade_preserves_issued_files_and_log(self):
        with tempfile.TemporaryDirectory() as folder:
            seed=next(s for s in seed_resources() if s["typeCode"]=="VDB_3")
            old={**seed,"content":seed["content"].replace(b"SYN-A",b"SYN-OLD")}
            old["sha256"]=hashlib.sha256(old["content"]).hexdigest()
            with patch("store.seed_resources",return_value=[old]):
                previous=Platform(folder,True)
                with previous.session() as db:
                    rid=previous.convert(db,{"bot":old["bot"],"typeId":old["typeId"],
                                         "resources":[{"resourceId":old["resourceId"]}]})[0]["logId"]
            current=Platform(folder,True)
            with current.session() as db:
                old_id=json.loads(db.execute("SELECT files FROM logs WHERE id=?",(rid,)).fetchone()[0])[0]
                new_id=json.loads(db.execute("SELECT files FROM resources WHERE id=?",(old["resourceId"],)).fetchone()[0])[0]
                self.assertNotEqual(old_id,new_id)
                for fid,expected in ((old_id,old),(new_id,seed)):
                    sha=db.execute("SELECT sha FROM files WHERE id=?",(fid,)).fetchone()[0]
                    self.assertEqual((current.blobs/sha).read_bytes(),expected["content"])

    def test_source_slice_mapping_is_executed_before_scene_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            platform=Platform(folder,False)
            seed=next(s for s in platform.seeds if s["typeCode"]=="VDB_3")
            with platform.session() as db:
                sha=db.execute("SELECT source_sha FROM scene_inputs WHERE resource=?",(seed["resourceId"],)).fetchone()[0]
                warehouse=json.loads((platform.blobs/sha).read_bytes())
                self.assertIn("dev_com_formation_div_strata_top_md",warehouse[0])
                self.assertNotIn("MD",warehouse[0])
                self.assertIn("sim_src_Well_Name",warehouse[0])
                body={"scenarioId":SCENARIO,"dataSource":"sim-source",
                      "dtoList":[{"id":seed["resourceId"],"typeId":seed["typeId"]}]}
                self.assertTrue(platform.push(db,body))
                result=db.execute("SELECT source_sha,output_sha FROM scene_files WHERE resource=?",(seed["resourceId"],)).fetchone()
                self.assertEqual(result["source_sha"],sha)
                self.assertEqual(result["output_sha"],seed["sha256"])
                self.assertEqual((platform.blobs/result["output_sha"]).read_bytes(),seed["content"])


if __name__ == "__main__":
    unittest.main()
