"""Review tests use synthetic packages, a temporary signing identity and no network."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
import base64
import json
import os
import shutil
import subprocess
import time

import gate
import review_center as rc
import review_signatures as sig

SAMPLE = {"包名":"TEST", "本机":"1.2.3", "发布版":"1.2.4", "本机 SHA256":"a"*64,
          "发布版 SHA256":"b"*64, "清单指纹":"c"*64, "变更文件":["SKILL.md"]}
REPORT = {"name":"TEST","from":"1.2.3","version":"1.2.4","sha256":"b"*64,"manifest":"c"*64,
          "verdict":"low","note":"仅用于离线测试"}


def inspection(**changes):
    return {"已比对":1, "应比对":1, "新版":[dict(SAMPLE,**changes)], "异常":[], "安装数":0}


def sample(seq=1, **changes):
    now = int(time.time())
    obj = dict(type="fundday-reviews/v1",sequence=seq,issued=now-100,expires=now+900,
               reports=[dict(REPORT,**changes)])
    return dict(payload=base64.b64encode(json.dumps(obj).encode()).decode(),
                signature=base64.b64encode(bytes(64)).decode())


class ReviewTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).resolve()
        self.trust = dict(publicKey="test-only",feed="")
        self.c = rc.Center(self.path,self.trust)
        for p in [patch.object(sig,"verify_node"),patch.object(rc.updates,"inspect",return_value=inspection())]:
            self.inspect = p.start()
            self.addCleanup(p.stop)
        self.c.scan()

    def item(self):
        return self.c.status()["items"][0]

    def approve(self):
        return self.c.request("approve",dict(id=self.item()["id"]))

    def test_waits_for_signed_approval_and_rechecks_exact_version(self):
        self.assertEqual(self.item()["verdict"],"pending")
        with self.assertRaises(ValueError):
            self.approve()
        self.c.request("import",sample())
        self.assertFalse(self.item()["approved"])
        self.approve()
        self.inspect.assert_called_with("TEST",details=False)
        self.assertTrue(self.item()["approved"])
        self.c = rc.Center(self.path,self.trust)
        self.assertTrue(self.item()["approved"])
        self.c.request("revoke",dict(id=self.item()["id"]))
        self.assertIsNone(self.item()["approved"])

    def test_low_never_applies_to_other_versions_or_hashes(self):
        for seq,(field,other) in enumerate([("name","OTHER"),("version","1.2.5"),("from","1.2.2"),
                                            ("manifest","d"*64),("sha256","e"*64)],1):
            self.c.request("import",sample(seq,**{field:other}))
            self.assertIn(self.item()["verdict"],("pending","block"))
            with self.assertRaises(ValueError):
                self.approve()

    def test_expired_and_equivocating_reports_are_rejected(self):
        obj=sample(4)
        meta,_=sig.read_catalog(obj,"test",int(time.time()))
        with self.assertRaises(ValueError):
            sig.read_catalog(obj,"test",meta["expires"])
        with self.assertRaises(ValueError):
            sig.read_catalog(obj,"test",meta["issued"]-1)
        self.c.request("import",obj)
        for replay in (sample(3),sample(4,note="conflict")):
            with self.assertRaises(ValueError):
                self.c.request("import",replay)
        self.c.request("import",obj)
        self.assertEqual(self.c.status()["catalog"]["sequence"],4)

    def test_block_cancels_consent_and_rollbacks_stay_blocked(self):
        old=sample()
        self.c.request("import",old)
        self.approve()
        for seq,verdict in [(2,"hold"),(3,"block")]:
            self.c.request("import",sample(seq,verdict=verdict))
            self.assertIsNone(self.item()["approved"])
            with self.assertRaises(ValueError):
                self.approve()
        self.c = rc.Center(self.path,self.trust)
        with self.assertRaises(ValueError):
            self.c.request("import",old)
        self.c.request("import",sample(4))
        self.assertIsNone(self.item()["approved"])

    def test_changed_on_recheck_suspends_approval(self):
        self.c.request("import",sample())
        self.inspect.return_value = inspection(清单指纹="e"*64)
        with self.assertRaises(ValueError):
            self.approve()
        self.assertTrue(self.c.status()["issues"])
        self.assertIsNone(self.item()["approved"])
        self.c.scan()
        self.assertEqual(self.item()["verdict"],"block")

    def test_stale_scan_error_incomplete_and_corrupt_records_fail_closed(self):
        self.c.request("import",sample())
        self.c.state["last"] -= 86400
        self.assertEqual(self.item()["verdict"],"hold")
        self.inspect.return_value["应比对"]=2
        self.c.scan()
        self.assertTrue(self.c.status()["issues"])
        self.inspect.side_effect = OSError
        self.c.scan()
        self.assertTrue(self.c.status()["issues"])
        self.c.path.write_bytes(b"{")
        self.c=rc.Center(self.path,self.trust)
        self.assertTrue(self.c.status()["issues"])
        with self.assertRaises(ValueError):
            self.c.request("import",sample())
        self.assertEqual(self.c.path.read_bytes(),b"{")

    def test_missing_feed_or_invalid_report_never_installs(self):
        self.trust["feed"]="https://example.org/signed.json"
        with patch.object(sig,"download",side_effect=OSError):
            self.c.scan()
        self.c=rc.Center(self.path,self.trust)
        self.assertTrue(self.c.status()["issues"])
        with patch.object(sig,"download",return_value=sample()):
            self.c.scan()
        self.assertFalse(self.c.status()["issues"])
        self.assertFalse(self.item()["approved"])
        for path in ["http://example.org/report.json","https://a/b?key=1","https://a/../a.json"]:
            with self.assertRaises(ValueError):
                sig.download(path)

    def test_beijing_nine_and_single_worker(self):
        nine = int(datetime(2026,1,1,9,tzinfo=rc.BEIJING).timestamp())
        self.assertEqual(rc.slot(nine-1),nine-86400)
        self.assertEqual(rc.slot(nine),nine)
        with patch.object(rc.threading,"Thread") as thread:
            self.c.trigger(daily=True)
            thread.assert_not_called()
            self.c.state["last"]-=86400
            self.c.trigger(daily=True)
            self.c.trigger()
            thread.assert_called_once()

    def test_failed_save_does_not_display_approval(self):
        self.c.request("import",sample())
        with patch.object(self.c,"save",side_effect=OSError):
            with self.assertRaises(OSError):
                self.approve()
        self.assertFalse(self.item()["approved"])
        self.assertTrue(self.c.status()["issues"])


@skipUnless(shutil.which("node"), "Node is optional for offline demo")
class SignatureTests(TestCase):
    def test_maintainer_signer_and_node_verifier(self):
        with TemporaryDirectory() as td:
            root=Path(td).resolve()
            (root/"maintainer").mkdir()
            (root/"guard").mkdir()
            tool=root/"maintainer/review-sign.cjs"
            shutil.copyfile(Path(__file__).resolve().parents[1]/"maintainer/review-sign.cjs",tool)
            env=dict(os.environ,HOME=str(root),USERPROFILE=str(root))
            env.pop("NODE_OPTIONS",None)
            def node(*args):
                subprocess.run([shutil.which("node"),*args],cwd=root,check=True,timeout=10,
                               env=env,capture_output=True)
            node("-e","if (require('node:os').homedir()!==process.cwd()) process.exit(1)")
            node(str(tool),"init","guard/review-trust.json")
            key=json.loads((root/"guard/review-trust.json").read_bytes())["publicKey"]
            (root/"input.json").write_text(json.dumps(dict(sequence=1,days=1,reports=[REPORT])))
            node(str(tool),"sign","input.json","signed.json")
            obj=json.loads((root/"signed.json").read_bytes())
            now=int(time.time())
            with (patch.object(gate,"verify_app"),patch.object(gate,"verify_vendor"),
                  patch.object(gate,"NODE",Path(shutil.which("node")))):
                _,items = sig.read_catalog(obj,key,now)
                self.assertEqual(items[("TEST","1.2.3","1.2.4")],REPORT)
                with self.assertRaises(ValueError):
                    sig.read_catalog(dict(obj,payload=sample()["payload"]),key,now)
                with self.assertRaises(ValueError):
                    sig.read_catalog(obj,"AAAA",now)
