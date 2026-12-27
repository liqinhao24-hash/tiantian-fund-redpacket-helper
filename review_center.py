"""Account-independent scheduled review. Runs only in the trusted supervisor."""
from datetime import datetime, timedelta, timezone
from copy import deepcopy
import hashlib
import json
import os
import tempfile
import threading
import time

import review_signatures as signed
import review_updates as updates

BEIJING = timezone(timedelta(hours=8))
_INSTANCE = None


def slot(now):
    dt = datetime.fromtimestamp(now, BEIJING)
    start = dt.replace(hour=9,minute=0,second=0,microsecond=0)
    if start > dt:
        start -= timedelta(days=1)
    return int(start.timestamp())


def candidate(row):
    return {
        "name":row["包名"], "from":row["本机"], "version":row["发布版"],
        "previous":row["本机 SHA256"], "sha256":row["发布版 SHA256"], "manifest":row.get("清单指纹",""),
        "files":row.get("变更文件",[])[:60], "scripts":bool(row.get("涉及脚本或权限")),
        "moreFiles":max(0,len(row.get("变更文件",[]))-60),
        "moreHosts":row.get("未显示域名数",0),
        "flags":row.get("变更文件关键词（仍须人工复核）",[]),
        "hosts":row.get("新增域名线索",[]), "failed":bool(row.get("异常")),
    }


def binding(row, stamp):
    fields = [row[k] for k in ("name","from","version","previous","sha256","manifest")]
    return hashlib.sha256(json.dumps([*fields, stamp]).encode()).hexdigest()


class Center:
    def __init__(self, folder, trust):
        self.lock = threading.RLock()
        self.path = folder / "checks.json"
        self.config = trust
        self.running = False
        self.started = 0
        self.error = ""
        self.records = {}
        self.state = {"history":[], "consent":{}, "events":[]}
        self.damaged = False
        if self.path.exists() or self.path.is_symlink():
            try:
                signed.require(self.path.resolve() == self.path and self.path.stat().st_size < 4*1024*1024)
                loaded = signed.decode(self.path.read_bytes())
                signed.require(isinstance(loaded,dict) and isinstance(loaded["history"],list)
                               and isinstance(loaded["consent"],dict) and isinstance(loaded.get("events",[]),list))
                signed.require(all(type(loaded.get(k,0)) is int for k in ("last","total","checked")))
                signed.require(all(isinstance(x,str) for x in loaded.get("issues",[])))
                for row in loaded.get("candidates",[]):
                    signed.require(isinstance(row,dict) and all(k in row for k in
                        ("name","from","version","previous","sha256","manifest","files","scripts","flags","hosts","failed")))
                    binding(row,"")
                if "catalog" in loaded:
                    meta = loaded["catalog"]
                    signed.require(all(type(meta[k]) is int for k in ("issued","expires","sequence"))
                                   and isinstance(meta["stamp"],str) and "signed" in loaded)
                self.state = loaded
            except Exception:
                self.damaged = True
                self.error = "本机检查记录异常，已暂停确认。请先核查并恢复记录。"
                return
            if self.state.get("signed"):
                try:
                    self.accept(self.state["signed"])
                except Exception:
                    self.state["consent"] = {}
                    self.error = "保存的报告未通过复核，请导入新的有效报告。"

    def save(self):
        signed.require(not self.damaged)
        folder = self.path.parent
        signed.require(folder.resolve() == folder)
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w",encoding="utf8",dir=folder,delete=False) as tmp:
            json.dump(self.state,tmp,ensure_ascii=False)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name,self.path)

    def accept(self, envelope):
        meta, records = signed.read_catalog(envelope, self.config["publicKey"], int(time.time()),
                                             self.state.get("catalog"))
        self.records = records
        self.state.update(signed=envelope,catalog=meta)
        self.error = ""

    def status(self, now=None):
        with self.lock:
            now = now or int(time.time())
            s = self.state
            meta = s.get("catalog",{})
            errors = list(s.get("issues",[]))
            if s.get("feedError"):
                errors.append("在线报告获取或验签失败，暂停确认。")
            if self.error:
                errors.append(self.error)
            if meta and not meta["issued"] <= now < meta["expires"]:
                errors.append("签名报告已过期或系统时间异常。")
            last = s.get("last",0)
            if (not last and s.get("candidates")) or (last and not 0 <= now-last < 86400):
                errors.append("上次检查结果已过期，请重新检查。")
            items = []
            for row in s.get("candidates",[]):
                key = (row["name"],row["from"],row["version"])
                report = self.records.get(key)
                token = binding(row,meta.get("stamp",""))
                verdict, note = "pending","等待维护者审核，暂时保留当前版本。"
                if row["failed"]:
                    verdict, note = "block","文件或清单检查未完成，禁止更新。"
                elif report and any(report[k] != row[k] for k in ("sha256","manifest")):
                    verdict, note = "block","报告与下载文件指纹不一致，禁止更新。"
                elif report and not errors:
                    verdict, note = report["verdict"],report["note"]
                elif errors:
                    verdict, note = "hold","检查未通过或结果不可用，不能确认更新。"
                items.append(dict(row, verdict=verdict, note=note, id=token,
                                  approved=(s["consent"].get(token) if verdict=="low" else None)))
            return dict(last=last, checked=s.get("checked",0), total=s.get("total",0),
                        running=self.running, next=slot(now)+86400, issues=errors,
                        items=items, history=s["history"], catalog=meta,
                        online=bool(self.config["feed"]), demo=False)

    def scan(self):
        try:
            result = updates.inspect()
            if result["已比对"] != result["应比对"] and not result["异常"]:
                result["异常"].append("未完成全部依赖的检查。")
            items = [candidate(row) for row in result["新版"]]
            if self.config["feed"]:
                try:
                    envelope = signed.download(self.config["feed"])
                    with self.lock:
                        self.accept(envelope)
                        self.state.pop("feedError",None)
                except Exception:
                    with self.lock:
                        self.state["feedError"] = True
            with self.lock:
                if self.error.startswith("无法保存"):
                    self.error = ""
                self.state.update(checked=result["已比对"],total=result["应比对"],
                                  candidates=items,issues=result["异常"])
        except Exception:
            with self.lock:
                self.state.update(checked=0,issues=["未完成本机检查，请核对程序和网络连接。"])
        finally:
            with self.lock:
                now = int(time.time())
                self.state["last"] = now
                status = self.status(now)
                entry = dict(at=now, count=status["checked"], found=len(status["items"]),
                             issues=len(status["issues"]))
                self.state["history"] = [entry,*self.state["history"]][:30]
                valid = {item["id"] for item in status["items"] if item["verdict"]=="low"}
                self.state["consent"] = {k:v for k,v in self.state["consent"].items() if k in valid}
                try:
                    self.save()
                except Exception:
                    self.error = "无法保存检查结果，请核对本机存储权限。"
                self.running = False

    def trigger(self, daily=False):
        with self.lock:
            now = int(time.time())
            if self.damaged or self.running or (daily and slot(now) <= self.state.get("last",0) <= now):
                return
            if time.monotonic()-self.started < 30 and self.started:
                return
            self.running = True
            self.started = time.monotonic()
            threading.Thread(target=self.scan,name="package-check",daemon=True).start()

    def loop(self):
        while True:
            self.trigger(daily=True)
            time.sleep(45)

    def request(self, action, body):
        with self.lock:
            if action == "status":
                return self.status()
            signed.require(not self.damaged)
            if action == "check":
                self.trigger()
                return self.status()
            signed.require(not self.running)
            prior = deepcopy(self.state), self.records, self.error
            if action == "import":
                self.accept(body)
                self.state["consent"] = {i["id"]:i["approved"] for i in self.status()["items"]
                                         if i["approved"]}
            elif action in ("approve","revoke"):
                token = body["id"]
                item = next(i for i in self.status()["items"] if i["id"]==token)
                if action == "approve":
                    signed.require(item["verdict"] == "low" and not item["approved"])
                    try:
                        self.accept(self.state["signed"])
                        # Independently check the exact release again. No installation path.
                        fresh = updates.inspect(item["name"], details=False)
                        signed.require(not fresh["异常"] and fresh["已比对"] == 1 and len(fresh["新版"]) == 1)
                        row = candidate(fresh["新版"][0])
                        signed.require(not row["failed"] and binding(row,self.state["catalog"]["stamp"])==token
                                       and any(i["id"]==token and i["verdict"]=="low" for i in self.status()["items"]))
                    except Exception:
                        self.state["issues"] = ["确认前复查未通过，请重新检查版本、指纹和报告。"]
                        self.state["consent"] = {}
                        self.save()
                        raise ValueError("复查未通过") from None
                    self.state["consent"][token] = int(time.time())
                else:
                    signed.require(item["approved"])
                    self.state["consent"].pop(token,None)
                self.state["events"] = [dict(at=int(time.time()),action=action,id=token,
                                             name=item["name"],version=item["version"]),
                                        *self.state.get("events",[])][:50]
            else:
                raise ValueError()
            try:
                self.save()
            except Exception:
                self.state,self.records,self.error = prior
                self.error = "无法保存操作，请核对本机存储权限后重新检查。"
                raise
            return self.status()


def start(root):
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = Center(root / "reviews",signed.decode(signed.TRUST.read_bytes()))
        threading.Thread(target=_INSTANCE.loop,name="review-schedule",daemon=True).start()


def dispatch(action, body):
    signed.require(_INSTANCE is not None)
    return _INSTANCE.request(action,body)
