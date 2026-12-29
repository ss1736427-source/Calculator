import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from archive_index import build_index
from data_collector import collect_offline

class ArchiveTests(unittest.TestCase):
    def test_versions_and_integrity(self):
        source={"id":"TEST","scope":"fixture"}
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);folder=root/"TEST";folder.mkdir()
            entries=[]
            for n in range(2):
                content=f"<html>revision {n}</html>".encode()
                digest=hashlib.sha256(content).hexdigest()
                (folder/(digest+".html")).write_bytes(content)
                entries.append({"sha256":digest,"format":".html","observed_at":str(n)})
            (folder/"versions.json").write_text(json.dumps({"https://example.com/tariffs":entries}))
            a=build_index([source],root)
            self.assertEqual(a["summary"],{"observations":2,"unique_originals":2,"sha256_ok":2,"non_verified_observations":0})
            self.assertFalse(a["versions"][0]["latest_for_url"]);self.assertTrue(a["versions"][1]["latest_for_url"])
            with patch("data_collector.parse_document",side_effect=lambda *a,**k:([{"status":"REVIEW","calculable":False}],[])):
                self.assertEqual(len(collect_offline(source,root)["records"]),1)
                r=collect_offline(source,root,all_versions=True)
                self.assertEqual([x["observed_at"] for x in r["records"]],["0","1"])
            (folder/(entries[0]["sha256"]+".html")).write_bytes(b"tampered")
            self.assertEqual(build_index([source],root)["summary"]["sha256_ok"],1)
