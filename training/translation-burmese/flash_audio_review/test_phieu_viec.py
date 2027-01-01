"""Synthetic tests for the ticket route: invented data, fake Drive, GitHub, TinyASR and Gemini."""
import contextlib
import copy
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gemini_listen as gem
import make_ticket as mk
import run_error_job as run
import run_phieu as rp
import test_error_job as base  # the module, so its test classes are not collected twice
from aon_batch_text_review import Block, sha

GS = (HERE / "AON_Phieu_Viec.gs").read_text(encoding="utf-8")
NOW = datetime(2027, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
OWNER, ROBOT = "owner@invented.invalid", "robot@invented.iam.gserviceaccount.com"
TOOLS = shutil.which("node") and shutil.which("ffmpeg")


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def ticket(n=1, lenh="CHAY", job="job-a", usd=0.0, age=0, **change):
    made = NOW - timedelta(seconds=age)
    t = {"v": 1, "phieu_id": f"9.999-20270115T{n:06d}Z", "lenh": lenh, "talk": "9.999", "tao_luc_utc": iso(made)}
    if lenh != "CHUAN_BI":
        t["job_id"] = job
    if lenh in ("CHUAN_BI", "CHAY"):
        t["scope_sha256"] = "a" * 64
    if lenh == "CHAY":
        t["max_usd"] = usd
        if usd:
            t.update(model=mk.MODEL, duyet={"luc_utc": iso(made), "loi": "invented approval"})
    t.update(change)
    return {k: v for k, v in t.items() if v is not None}


# ---------------------------------------------------------------- the .gs in node, against fake services
# The small helpers (signed, blob, iterate, reply) come from the harness of test_error_job.py.
SHARED = "\n".join(line for line in base.HARNESS.splitlines()
                   if line.startswith(("const signed", "const blob", "const iterate", "const reply")))
HARNESS = r"""
const fs = require("fs"), vm = require("vm"), crypto = require("crypto");
const [gs, path, ...calls] = process.argv.slice(2), w = JSON.parse(fs.readFileSync(path));
""" + SHARED + r"""
const OWNER = "owner@invented.invalid";
const user = e => ({ getEmail: () => e });
const kids = (id, folder) => Object.keys(w.nodes).filter(k => w.nodes[k].parent === id && w.nodes[k].folder === folder);
const make = (parent, name, text, folder) => { const id = "DRIVEID-" + (++w.seq), p = w.nodes[parent];
  w.nodes[id] = { name, parent, text, folder, owner: OWNER, editors: p.editors.slice(), viewers: [], access: "PRIVATE", trashed: false };
  w.writes.push("create " + name); return item(id); };
const item = id => { const n = w.nodes[id];
  if (!n) throw Error("No item with ID " + id);
  const named = (folder, name) => iterate(kids(id, folder).filter(k => name === undefined || w.nodes[k].name === name).map(item));
  return { getId: () => id, getName: () => n.name, isTrashed: () => n.trashed, getOwner: () => user(n.owner),
    getEditors: () => n.editors.map(user), getViewers: () => n.viewers.map(user), getSharingAccess: () => n.access,
    getBlob: () => blob(Buffer.from(n.text, "utf8")), setContent: t => { n.text = t; w.writes.push("write " + n.name); },
    setTrashed: () => { w.trashed++; }, getFiles: () => named(false), getFilesByName: x => named(false, x),
    getFoldersByName: x => named(true, x), createFolder: x => make(id, x, "", true), createFile: (x, t) => make(id, x, t, false) };
};
const ledger = () => { const k = Object.keys(w.nodes).find(i => w.nodes[i].name === "so_phieu.json");
  return k ? JSON.parse(w.nodes[k].text) : null; };
const fetch = (url, o) => {
  w.calls.push({ url, method: o.method, auth: o.headers.Authorization });
  if (url.endsWith("dispatches")) {
    const body = JSON.parse(o.payload);
    w.dispatches.push({ body, ledger: ledger() });
    const title = "AON phieu " + body.inputs.phieu + " #" + body.inputs.lan;
    if (w.github === "ok" || w.github === "lost") w.runs.unshift({ display_title: title, status: "in_progress" });
    if (w.github === "lost" || w.github === "never") throw Error("timeout DRIVEID-secret");
    return reply(w.github === "ok" ? 204 : Number(w.github), {});
  }
  return reply(w.runs_code || 200, { workflow_runs: w.runs });
};
const ctx = {
  Logger: { log: m => w.log.push(String(m)) }, MimeType: { PLAIN_TEXT: "text/plain" },
  LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock: () => {} }) },
  PropertiesService: { getScriptProperties: () => ({ getProperty: k => (k in w.props ? w.props[k] : null),
    setProperty: (k, v) => { w.props[k] = v; } }) },
  ScriptApp: { getProjectTriggers: () => w.triggers.map(name => ({ name, getHandlerFunction: () => name })),
    deleteTrigger: t => { w.triggers.splice(w.triggers.indexOf(t.name), 1); },
    newTrigger: name => ({ timeBased: () => ({ everyMinutes: () => ({ create: () => { w.triggers.push(name); } }) }) }) },
  DriveApp: { Access: { PRIVATE: "PRIVATE" }, getRootFolder: () => item("root"), getFolderById: item, getFileById: item },
  UrlFetchApp: { fetch },
  aonTextSha_: b => crypto.createHash("sha256").update(Uint8Array.from(b, x => x & 255)).digest("hex"),
};
vm.createContext(ctx);
vm.runInContext("{ const Real = Date, T = " + w.now + "; Date = class extends Real { constructor(...a) { super(...(a.length ? a : [T])); } " +
  "static now() { return T; } }; }", ctx);
vm.runInContext(fs.readFileSync(gs, "utf8"), ctx);
for (const name of calls) { try { ctx[name](); } catch (e) { w.log.push("THREW " + e.message); } }
fs.writeFileSync(path, JSON.stringify(w));
"""


@unittest.skipUnless(TOOLS, "node or ffmpeg is missing: .gs tests skipped")
class GsBase(base.Base):
    def setUp(self):
        super().setUp()
        self.world = {"seq": 0, "now": int(NOW.timestamp() * 1000), "props": {"AON_GITHUB_TOKEN": "TOKEN-invented", "OTHER": "kept"},
                      "triggers": ["aonTextWave01PollUntilDone"], "github": "ok", "runs": [], "calls": [], "dispatches": [],
                      "writes": [], "log": [], "trashed": 0,
                      "nodes": {"root": {"name": "My Drive", "parent": None, "text": "", "folder": True, "owner": OWNER,
                                         "editors": [], "viewers": [], "access": "PRIVATE", "trashed": False}}}
        (self.tmp / "gs.js").write_text(HARNESS, encoding="utf-8")
        self.gs("aonPhieuBat")
        for name in ("AON_PHIEU_VIEC", "PHIEU", "KET_QUA", "so_phieu.json", "TRANG_THAI.json"):
            for n in self.world["nodes"].values():
                if n["name"] == name:
                    n["editors"] = [ROBOT]
        self.world["writes"] = []

    def gs(self, *calls):
        path = self.tmp / "world.json"
        path.write_text(json.dumps(self.world), encoding="utf-8")
        subprocess.run(["node", str(self.tmp / "gs.js"), str(HERE / "AON_Phieu_Viec.gs"), str(path), *(calls or ["aonPhieuTheoDoi"])],
                       check=True)
        self.world = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(self.world["trashed"], 0)
        return self.world

    def node(self, name):
        found = [n for n in self.world["nodes"].values() if n["name"] == name]
        self.assertEqual(len(found), 1, name)
        return found[0]

    def add(self, parent, name, text, **change):
        self.world["seq"] += 1
        pid = next(k for k, n in self.world["nodes"].items() if n["name"] == parent)
        n = {"name": name, "parent": pid, "text": text, "folder": False, "owner": OWNER, "editors": [ROBOT], "viewers": [],
             "access": "PRIVATE", "trashed": False}
        n.update(change)
        self.world["nodes"][f"DRIVEID-{self.world['seq']}"] = n
        return n

    def drop(self, t, **change):
        text = t if isinstance(t, str) else json.dumps(t)
        self.add("PHIEU", f"t{self.world['seq']}.json", text, **change)
        return sha(text.encode("utf-8"))

    def so(self):
        return json.loads(self.node("so_phieu.json")["text"])

    def jobs(self):
        return self.so()["viec"] if any(n["name"] == "so_phieu.json" for n in self.world["nodes"].values()) else {}

    def why(self, digest):
        return self.so()["thay"][digest]["ly"]

    def finish(self, job, **result):
        """What run_phieu.py and GitHub leave behind when a run ends."""
        if result:
            self.node(f"aon_{job}.ket_qua.json")["text"] = json.dumps(result)
        self.world["runs"][0]["status"] = "completed"

    def flag(self, job):
        return json.loads(self.node(f"aon_{job}.dung.json")["text"])["dung"]

    def later(self, **delta):
        self.world["now"] += int(timedelta(**delta).total_seconds() * 1000)


class TicketRuleTests(GsBase):
    TABLE = [  # the rules that BOTH make_ticket.validate and the .gs check
        ("unknown order", dict(lenh="XOA"), "SAI_TRUONG"),
        ("extra field on stop", dict(lenh="DUNG", extra={"max_usd": 0}), "SAI_TRUONG"),
        ("stop without job", dict(lenh="DUNG", job=None), "SAI_TRUONG"),
        ("version", dict(v=2), "SAI_KIEU"),
        ("ticket id", dict(phieu_id="9.999-short"), "SAI_KIEU"),
        ("talk", dict(talk="99"), "SAI_KIEU"),
        ("time form", dict(tao_luc_utc="2027-01-15 12:00"), "SAI_KIEU"),
        ("impossible month", dict(tao_luc_utc="2027-13-01T00:00:00Z"), "SAI_KIEU"),
        ("older than 7 days", dict(age=7 * 86400 + 60), "HET_HAN"),
        ("more than a day ahead", dict(age=-86400 - 60), "TUONG_LAI"),
        ("job name", dict(job="a b"), "SAI_KIEU"),
        ("star on a run", dict(job="*"), "SAI_KIEU"),
        ("money as text", dict(max_usd="0.01"), "SAI_KIEU"),
        ("negative money", dict(max_usd=-1), "SAI_KIEU"),
        ("over the ticket cap", dict(usd=0.021), "VUOT_TRAN_PHIEU"),
        ("paid without approval", dict(usd=0.01, duyet=None), "THIEU_DUYET"),
        ("blank approval", dict(usd=0.01, duyet={"luc_utc": iso(NOW), "loi": "  "}), "THIEU_DUYET"),
    ]

    def test_one_table_against_python_and_gs(self):
        made = []
        for n, (label, change, code) in enumerate(self.TABLE, 1):
            change = dict(change)
            extra = change.pop("extra", {})
            t = ticket(n, **change)
            t.update(extra)
            self.assertEqual(mk.validate(t, NOW), code, label)
            made.append((label, self.drop(t), code))
        self.gs()
        for label, digest, code in made:
            self.assertEqual(self.why(digest), code, label)
        self.assertEqual((self.jobs(), self.world["dispatches"]), ({}, []))

    def test_good_tickets_pass_both(self):
        for n, t in enumerate((ticket(1, usd=0.02, job="a"), ticket(2, "CHUAN_BI"), ticket(3, "DUNG", job="*")), 1):
            self.assertEqual(mk.validate(t, NOW), "", n)
            self.drop(t)
        self.gs()
        self.assertEqual([x["ly"] for x in self.so()["thay"].values()], ["", "", ""])

    def test_ticket_must_be_the_owners_and_not_shared(self):
        cases = ({"owner": "else@invented.invalid"}, {"viewers": ["x@invented.invalid"]}, {"access": "ANYONE"},
                 {"editors": [ROBOT, "two@invented.iam.gserviceaccount.com"]}, {"editors": ["person@invented.invalid"]})
        made = [self.drop(ticket(n, job=f"j{n}"), **change) for n, change in enumerate(cases, 1)]
        self.gs()
        self.assertEqual([self.why(d) for d in made], ["SAI_CHU_HOAC_DANG_CHIA_SE"] * len(cases))
        self.assertEqual((self.jobs(), self.world["dispatches"]), ({}, []))

    def test_a_widely_shared_folder_means_no_write_and_no_call(self):
        self.drop(ticket(1))
        clean = copy.deepcopy(self.world)
        changes = ({"viewers": ["x@invented.invalid"]}, {"access": "ANYONE"}, {"editors": ["person@invented.invalid"]},
                   {"editors": [ROBOT, "two@invented.iam.gserviceaccount.com"]})
        for folder in ("AON_PHIEU_VIEC", "PHIEU", "KET_QUA"):
            for change in changes:
                self.world = copy.deepcopy(clean)
                self.node(folder).update(change)
                self.gs()
                self.assertEqual((self.world["writes"], self.world["calls"]), ([], []), (folder, change))
        self.world = clean
        self.gs()  # exactly one service account editor is fine
        self.assertEqual(len(self.world["dispatches"]), 1)

    def test_replayed_and_edited_tickets_never_run_again(self):
        first = ticket(1)
        self.drop(first)
        self.gs()
        self.finish("job-a", trang_thai="XONG", usd=0)
        self.gs()
        self.drop(first)
        edited = self.drop(ticket(1, usd=0.02, job="job-b"))
        again = self.drop(ticket(2, job="job-a"))
        self.gs()
        self.assertEqual((self.why(edited), self.why(again)), ("PHIEU_ID_TRUNG", "JOB_TRUNG"))
        self.assertEqual((len(self.world["dispatches"]), list(self.jobs())), (1, ["job-a"]))


class TriggerTests(GsBase):
    def test_started_is_saved_before_the_dispatch(self):
        self.drop(ticket(1))
        self.gs()
        sent = self.world["dispatches"][0]
        self.assertEqual(sent["ledger"]["viec"]["job-a"]["st"], "STARTED")
        self.assertEqual(sent["body"], {"ref": "main", "inputs": {"talk": "9.999", "phieu": ticket(1)["phieu_id"], "lan": "1"}})
        self.assertEqual(self.jobs()["job-a"]["st"], "CHAY")
        made = [self.node(n)["text"] for n in ("aon_talk_9.999.zip", "aon_job-a.zip", "aon_job-a.ket_qua.json", "aon_job-a.dung.json")]
        self.assertEqual(made, ["", "", "{}", '{"dung":false}'])

    def test_unknown_dispatch_result_is_looked_up_never_sent_twice(self):
        self.world["github"] = "lost"
        self.drop(ticket(1))
        self.gs()
        self.assertEqual(self.jobs()["job-a"]["st"], "STARTED")
        self.gs()
        self.assertEqual((self.jobs()["job-a"]["st"], len(self.world["dispatches"])), ("CHAY", 1))

    def test_dispatch_that_never_arrived_is_held_with_the_full_cap(self):
        self.world["github"] = "never"
        self.drop(ticket(1, usd=0.02))
        self.gs()
        self.gs()
        self.later(hours=1, minutes=1)
        self.gs()
        job = self.jobs()["job-a"]
        self.assertEqual((job["st"], job["ghi_chu"], job["usd"], len(self.world["dispatches"])),
                         ("HOLD", "KHONG_THAY_LUOT_CHAY", 0.02, 1))

    def test_refused_broken_and_overlong_runs(self):
        self.world["github"] = "422"
        self.drop(ticket(1))
        self.gs()
        self.assertEqual((self.jobs()["job-a"]["st"], self.jobs()["job-a"]["ghi_chu"]), ("DUNG", "GITHUB_TU_CHOI_422"))
        self.world["github"] = "ok"
        self.drop(ticket(2, job="job-b", usd=0.02))
        self.gs()
        self.finish("job-b")  # ended without a result file
        self.gs()
        job = self.jobs()["job-b"]
        self.assertEqual((job["st"], job["ghi_chu"], job["usd"]), ("DUNG", "LUOT_CHAY_BI_NGAT", 0.02))
        self.drop(ticket(3, job="job-c"))
        self.gs()
        self.later(hours=25)
        self.gs()
        self.assertEqual((self.jobs()["job-c"]["st"], self.jobs()["job-c"]["ghi_chu"]), ("HOLD", "QUA_24H"))

    def test_one_run_at_a_time(self):
        self.drop(ticket(1, job="job-a", age=60))
        self.drop(ticket(2, job="job-b"))
        self.gs()
        self.gs()
        self.assertEqual(len(self.world["dispatches"]), 1)
        self.finish("job-a", trang_thai="XONG", usd=0)
        self.gs()
        self.assertEqual([d["body"]["inputs"]["phieu"] for d in self.world["dispatches"]],
                         [ticket(1)["phieu_id"], ticket(2)["phieu_id"]])

    def test_stop_before_the_run_ticket_and_in_the_same_step(self):
        self.drop(ticket(1, "DUNG", job="early"))
        self.gs()
        late = self.drop(ticket(2, job="early"))
        self.gs()
        self.assertEqual((self.why(late), self.world["dispatches"]), ("DA_DUNG", []))
        self.drop(ticket(3, "DUNG", job="same"))
        self.drop(ticket(4, job="same"))
        self.gs()
        self.assertEqual((self.jobs()["same"]["st"], self.flag("same"), self.world["dispatches"]), ("DUNG", True, []))

    def test_stop_between_runs_and_during_a_run(self):
        self.drop(ticket(1, job="job-a", age=60))
        self.drop(ticket(2, job="job-b"))
        self.gs()
        self.drop(ticket(3, "DUNG", job="job-b"))  # waiting
        self.gs()
        self.assertEqual((self.jobs()["job-b"]["st"], self.flag("job-b"), self.flag("job-a")), ("DUNG", True, False))
        self.drop(ticket(4, "DUNG", job="*"))  # job-a is running: the flag is what stops it
        self.gs()
        self.assertEqual((self.jobs()["job-a"]["st"], self.flag("job-a")), ("CHAY", True))
        self.finish("job-a", trang_thai="DUNG", ly_do="PHIEU_DUNG", usd=0)
        self.gs()
        self.assertEqual((self.jobs()["job-a"]["st"], len(self.world["dispatches"])), ("DUNG", 1))

    def test_continue_sends_the_same_job_again_and_stop_beats_it(self):
        self.drop(ticket(1, usd=0.02))
        self.gs()
        self.finish("job-a", trang_thai="DUNG", usd=0.005)
        self.gs()
        self.drop(ticket(2, "TIEP_TUC"))
        stop = self.drop(ticket(3, "DUNG"))
        self.gs()
        self.assertEqual((self.flag("job-a"), len(self.world["dispatches"])), (True, 1))
        self.assertIn("DUNG_THANG", [x["ly"] for x in self.so()["thay"].values()])
        self.assertEqual(self.why(stop), "")
        self.drop(ticket(4, "TIEP_TUC"))
        self.gs()
        first, second = (d["body"]["inputs"] for d in self.world["dispatches"])
        self.assertEqual(second, dict(first, lan="2"))
        self.assertEqual((self.flag("job-a"), self.node("aon_job-a.ket_qua.json")["text"], self.jobs()["job-a"]["usd"]),
                         (False, "{}", 0.005))

    def test_lost_or_broken_ledger_stops_everything(self):
        self.drop(ticket(1))
        self.gs()
        self.drop(ticket(2, job="job-b"))
        clean = copy.deepcopy(self.world)
        for broken, code in ((None, "SO_PHIEU_MAT"), ("{", "SO_PHIEU_HONG"), ('{"v":1}', "SO_PHIEU_HONG")):
            self.world = copy.deepcopy(clean)
            self.world.update(writes=[], calls=[], log=[])
            if broken is None:
                self.node("so_phieu.json")["trashed"] = True
            else:
                self.node("so_phieu.json")["text"] = broken
            self.gs()
            self.assertEqual((self.world["writes"], self.world["calls"]), ([], []), code)
            self.assertIn("AON_PHIEU_" + code, self.world["log"][0])

    def test_caps_are_the_same_in_both_places(self):
        found = dict(re.findall(r"(MAX_USD_\w+): ([0-9.]+)", GS))
        self.assertEqual({k: float(v) for k, v in found.items()},
                         {"MAX_USD_PHIEU": mk.MAX_USD_PHIEU, "MAX_USD_THANG": mk.MAX_USD_THANG})
        self.assertEqual((mk.MAX_USD_PHIEU, mk.MAX_USD_THANG), (0.02, 0.30))

    def test_monthly_cap(self):
        made = [self.drop(ticket(n, job=f"j{n:02d}", usd=0.02, age=100 - n)) for n in range(1, 17)]
        self.gs()
        reasons = [self.why(d) for d in made]
        accepted = reasons.count("")
        self.assertEqual(accepted, 15)  # exactly USD 0.30
        self.assertEqual(reasons[accepted:], ["VUOT_TRAN_THANG"] * (16 - accepted))
        self.assertLessEqual(json.loads(self.node("TRANG_THAI.json")["text"])["usd_thang"], 0.30 + 1e-9)
        self.later(days=20)  # next UTC month
        fresh = self.drop(ticket(20, job="next", usd=0.02, tao_luc_utc=iso(NOW + timedelta(days=20))))
        self.gs()
        self.assertEqual(self.why(fresh), "")


class GsHygieneTests(GsBase):
    def test_no_gemini_address_or_key(self):
        for word in ("generativelanguage", "goog-api-key", "GEMINI_API_KEY", "aonTextKey_", "gemini-"):
            self.assertNotIn(word, GS)
        self.assertEqual(re.findall(r"https://[a-z.]+", GS), ["https://api.github.com"])

    def test_foreign_files_triggers_and_properties_are_untouched(self):
        self.add("My Drive", "mine.txt", "keep")
        self.add("AON_PHIEU_VIEC", "ghi_chu.txt", "keep too")
        self.add("KET_QUA", "cu.zip", "old")
        self.gs("aonPhieuBat", "aonPhieuBat")
        self.assertEqual(self.world["triggers"], ["aonTextWave01PollUntilDone", "aonPhieuTheoDoi"])
        self.drop(ticket(1))
        self.gs("aonPhieuTheoDoi", "aonPhieuTat")
        self.assertEqual(self.world["triggers"], ["aonTextWave01PollUntilDone"])
        self.assertEqual([self.node(n)["text"] for n in ("mine.txt", "ghi_chu.txt", "cu.zip")], ["keep", "keep too", "old"])
        self.assertEqual(self.world["props"]["OTHER"], "kept")
        self.assertEqual(set(self.world["props"]), {"OTHER", "AON_GITHUB_TOKEN", "AON_PHIEU_FOLDER"})

    def test_idle_step_writes_only_the_hourly_heartbeat(self):
        self.gs()
        self.assertEqual(self.world["writes"], [])
        self.later(minutes=59)
        self.gs()
        self.assertEqual(self.world["writes"], [])
        self.later(minutes=2)
        self.gs()
        self.assertEqual((self.world["writes"], self.world["calls"]), (["write TRANG_THAI.json"], []))

    def test_no_transcript_or_drive_id_in_logs_and_status(self):
        self.world["github"] = "lost"
        self.drop(ticket(1, usd=0.01, duyet={"luc_utc": iso(NOW), "loi": "SECRET-APPROVAL"}))
        self.drop('{"broken SECRET-WORDS')
        self.gs()
        self.finish("job-a", trang_thai="XONG", usd=0.001, dem={"con_mo": 2}, khong_ro=["P003"])
        self.gs()
        shown = "\n".join(self.world["log"]) + self.node("TRANG_THAI.json")["text"]
        for secret in ("DRIVEID", "SECRET", "TOKEN", "@"):
            self.assertNotIn(secret, shown)
        status = json.loads(self.node("TRANG_THAI.json")["text"])
        self.assertEqual((status["viec"][0]["trang_thai"], status["viec"][0]["doan_khong_ro"], status["tu_choi_gan_day"][0]["ly"]),
                         ("XONG", ["P003"], "JSON_HONG"))

    def test_missing_token_changes_nothing_and_sends_nothing(self):
        del self.world["props"]["AON_GITHUB_TOKEN"]
        self.drop(ticket(1))
        self.gs()
        self.assertEqual(self.world["calls"], [])
        self.assertIn("AON_PHIEU_THIEU_GITHUB_TOKEN", self.world["log"][-1])

    def test_no_name_clash_with_the_other_scripts(self):
        names = lambda text: set(re.findall(r"^(?:function|var|const|let) +(\w+)", text, re.M))
        others = [p for p in HERE.parents[2].rglob("*.gs") if p.name != "AON_Phieu_Viec.gs"]
        self.assertTrue(others)
        for path in others:
            self.assertEqual(names(GS) & names(path.read_text(encoding="utf-8")), set(), path.name)


# ---------------------------------------------------------------- Python: run_phieu.py and make_ticket.py
class NamedDrive(base.FakeDrive):
    """The scope and pinned files of test_error_job.FakeDrive, plus the files the .gs creates, found by name."""

    def __init__(self, job, t):
        super().__init__(job)
        self.files.pop("result")
        self.log = []
        self.names = {"9.999_scope.json": ["scope"]}
        self.refuse, self.unreadable = "", ""
        self.ticket = t
        jid = t.get("job_id", t["phieu_id"])
        t["scope_sha256"] = sha(self.files["scope"])
        self.put(f"aon_{t['phieu_id']}.phieu.json", json.dumps({"nhan_luc_utc": iso(NOW), "phieu": json.dumps(t)}).encode())
        for name, data in ((f"aon_talk_9.999.zip", b""), (f"aon_{jid}.zip", b""), (f"aon_{jid}.ket_qua.json", b"{}"),
                           (f"aon_{jid}.dung.json", b'{"dung":false}')):
            self.put(name, data)

    def put(self, name, data):
        """Drive ids have no dots: the id is the name with underscores."""
        ident = name.replace(".", "_")
        self.names[name] = [ident]
        self.files[ident] = data

    def __call__(self, method, url, body=None, content_type="application/zip"):
        self.log.append((method, url))
        if "?q=" in url:
            query = run.urllib.parse.unquote_plus(url)
            found = next((ids for name, ids in self.names.items() if f"name = '{name}'" in query), [])
            return json.dumps({"files": [{"id": i} for i in found]}).encode()
        ident = url.split("/")[-1].split("?")[0]
        if method == "PATCH":
            if ident == self.refuse.replace(".", "_"):
                raise OSError("Drive said no")
            self.files[ident] = body
            return b"{}"
        if ident == self.unreadable.replace(".", "_"):
            raise OSError("Drive said no")
        return self.files[ident]

    def result(self, jid="job-a"):
        return json.loads(self.files[f"aon_{jid}.ket_qua.json".replace(".", "_")])

    def receipts(self):
        data = self.files["aon_talk_9_999_zip"]
        if not data:
            return []
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return sorted((json.loads(z.read(n)) for n in z.namelist()), key=lambda r: r["called_utc"])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg is missing")
class RunBase(base.Base):
    def drive(self, n=1, usd=0.02, job="job-a", **change):
        return NamedDrive(self.job, ticket(n, job=job, usd=usd, **change))

    def go(self, drive, gemini=None, key="key", out=None):
        gemini = gemini or base.FakeGemini(heard=base.SPAN3[0])
        self.count = getattr(self, "count", 0) + 1
        rp.run_phieu(drive.ticket["phieu_id"], out or self.tmp / f"go{self.count}", drive, lambda: base.FakeASR(), key, gemini)
        return gemini


class PaidAndFreeTests(RunBase):
    def test_free_ticket_calls_nothing_and_reports_what_is_left(self):
        drive = self.drive(usd=0.0)
        g = self.go(drive)
        r = drive.result()
        self.assertEqual((g.bodies, r["trang_thai"], r["usd"], drive.files["aon_talk_9_999_zip"]), ([], "XONG", 0.0, b""))
        self.assertEqual((r["dem"]["con_mo"], r["dem"]["nghe_duoc"], r["dem"]["cho_nguoi"], r["dem"]["da_nghe"]), (2, 2, 2, 0))
        self.assertTrue(0 < r["dem"]["usd_nghe"] <= 0.02)
        self.assertIn("bang_viec.csv", zipfile.ZipFile(io.BytesIO(drive.files["aon_job-a_zip"])).namelist())

    def test_prepare_ticket_is_free_too(self):
        t = ticket(1, "CHUAN_BI")
        drive = NamedDrive(self.job, t)
        g = self.go(drive)
        self.assertEqual((g.bodies, drive.result(t["phieu_id"])["trang_thai"]), ([], "XONG"))

    def test_paid_ticket_receipt_is_on_drive_before_each_call(self):
        drive, seen, fake = self.drive(), [], base.FakeGemini(heard=base.SPAN3[0])

        def gemini(model, body, key):
            seen.append([r["state"] for r in drive.receipts()])
            self.assertEqual(body["generationConfig"]["maxOutputTokens"], 1024)
            return fake(model, body, key)

        self.go(drive, gemini)
        self.assertEqual(seen, [["STARTED"], ["COMPLETE", "STARTED"]])
        r = drive.result()
        self.assertEqual((r["trang_thai"], r["dem"]["da_nghe"], r["dem"]["cho_nguoi"]), ("XONG", 2, 0))
        self.assertAlmostEqual(r["usd"], 2 * (1000 * 0.25 + 100 * 0.75) / 1e6)
        with zipfile.ZipFile(io.BytesIO(drive.files["aon_job-a_zip"])) as z:
            self.assertAlmostEqual(json.loads(z.read("tom_tat.json"))["spent_usd"], r["usd"])

    def test_paid_ticket_without_a_gemini_key_sends_and_reserves_nothing(self):
        drive = self.drive()
        with self.assertRaisesRegex(Block, "THIEU_GEMINI_API_KEY"):
            self.go(drive, key=None)
        self.assertEqual((drive.receipts(), drive.result()["trang_thai"]), ([], "LOI"))

    def test_drive_refuses_the_receipt_so_nothing_is_sent(self):
        drive = self.drive()
        drive.refuse = "aon_talk_9.999.zip"
        g = base.FakeGemini()
        with self.assertRaisesRegex(Block, "KHONG_LUU_DUOC_BIEN_NHAN"):
            self.go(drive, g, out=self.tmp / "refused")
        self.assertEqual((g.bodies, drive.result()), ([], {}))  # no result: the job can be resumed
        self.assertEqual(list((self.tmp / "refused/talk/receipts").glob("*.json")), [])

    def test_stop_flag_is_read_before_every_call(self):
        drive, fake = self.drive(), base.FakeGemini()

        def gemini(*args):
            drive.files["aon_job-a_dung_json"] = b'{"dung":true}'
            return fake(*args)

        self.go(drive, gemini)
        self.assertEqual((len(fake.bodies), drive.result()["trang_thai"], drive.result()["ly_do"]), (1, "DUNG", "PHIEU_DUNG"))

    def test_unreadable_stop_flag_means_stop(self):
        for n, flag in enumerate((b"x", b"[]", b"{}", b'{"dung":"false"}', b'{"dung":true}')):
            drive = self.drive()
            drive.files["aon_job-a_dung_json"] = flag
            g = self.go(drive)
            self.assertEqual((g.bodies, drive.result()["trang_thai"]), ([], "DUNG"), flag)
        drive = self.drive()
        drive.unreadable = "aon_job-a.dung.json"
        g = base.FakeGemini()
        with self.assertRaises(OSError):
            self.go(drive, g)
        self.assertEqual((g.bodies, drive.result()), ([], {}))

    def test_a_killed_run_never_pays_twice_even_from_another_job(self):
        drive = self.drive()

        def killed(*args):
            raise KeyboardInterrupt  # the runner dies in the middle of the first call

        with self.assertRaises(KeyboardInterrupt):
            self.go(drive, killed)
        self.assertEqual([r["state"] for r in drive.receipts()], ["STARTED"])
        g = self.go(drive)
        self.assertEqual((len(g.bodies), len(drive.receipts())), (1, 2))
        self.assertEqual(len(self.go(drive).bodies), 0)
        other = self.drive(2, job="job-b")
        other.files["aon_talk_9_999_zip"] = drive.files["aon_talk_9_999_zip"]
        g = self.go(other)
        self.assertEqual((g.bodies, other.result("job-b")["usd"], len(other.receipts())), ([], 0, 2))

    def test_truncated_answer_is_held_and_not_resent(self):
        drive, fake = self.drive(), base.FakeGemini()

        def cut_off(*args):
            response, tier = fake(*args)
            response["candidates"][0]["finishReason"] = "MAX_TOKENS"
            return response, tier

        self.go(drive, cut_off)
        self.assertEqual(drive.receipts()[0]["state"], "HOLD")
        sent = len(fake.bodies)
        self.assertEqual(self.go(drive).bodies, [])
        self.assertEqual(len(drive.receipts()), sent)

    def test_no_reply_holds_the_job(self):
        drive = self.drive()
        g = self.go(drive, base.FakeGemini(fail=True))
        self.assertEqual((len(g.bodies), drive.result()["trang_thai"], drive.result()["ly_do"]), (1, "HOLD", "MAY_CHU"))

    def test_changed_scope_or_ticket_is_refused_for_good(self):
        drive = self.drive()
        drive.files["scope"] += b" "
        with self.assertRaisesRegex(Block, "SAI_SCOPE"):
            self.go(drive)
        self.assertEqual((drive.result()["trang_thai"], drive.result()["ly_do"]), ("LOI", "SAI_SCOPE"))
        drive = self.drive(2, model="gemini-3.8-flash")
        with self.assertRaisesRegex(Block, "SAI_MODEL"):
            self.go(drive)
        with self.assertRaisesRegex(Block, "SAI_MA_PHIEU"):
            rp.run_phieu("../x", self.tmp / "bad", drive)

    def test_public_log_has_counts_only(self):
        drive = self.drive()
        out, err = io.StringIO(), io.StringIO()
        fake = base.FakeGemini(heard=base.SPAN3[0])
        real = rp.run_phieu
        inject = lambda phieu, folder, call, engine, key: real(phieu, folder, call, lambda: base.FakeASR(), "key", fake)
        with mock.patch.object(run, "drive_session", return_value=(drive, False)), mock.patch.object(rp, "run_phieu", inject), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            args = ["--phieu", drive.ticket["phieu_id"], "--out", str(self.tmp / "log"), "--engine", str(self.tmp)]
            self.assertEqual((rp.main(args), rp.main(args)), (0, 2))
        printed = out.getvalue() + err.getvalue()
        for secret in ("SECRET", "P001", "P003", str(self.tmp), base.SPAN3[0], "drive_id"):
            self.assertNotIn(secret, printed)

    def test_at_most_ten_clips_per_talk_across_jobs(self):
        job = rp.router.load_job(self.job)
        chosen = [({"id": f"E{n:016d}"}, (1.0 + n, 7.0 + n)) for n in range(14)]
        named = self.drive()
        drive = rp.Drive(named)
        drive.job = "job-a"
        drive.ticket = named.ticket
        g = base.FakeGemini()
        state = rp.hear(drive, drive.ticket, job, chosen, job["audio"], self.tmp / "a", "key", g)
        self.assertEqual((len(g.bodies), state[0]), (10, "XONG"))
        more = [({"id": f"F{n:016d}"}, (40.0 + n, 46.0 + n)) for n in range(3)]
        state = rp.hear(drive, drive.ticket, job, more, job["audio"], self.tmp / "b", "key", g)
        self.assertEqual((len(g.bodies), state[1], state[2]), (10, "HET_HAN_MUC", 0))

    def test_clip_is_at_most_20_seconds_and_default_output_is_unchanged(self):
        a, b = rp.cut({"span": "P001", "a": 0, "b": 30}, {"P001": (0, 100)}, None, [])
        self.assertLessEqual(b - a, 20.0)
        self.assertEqual(gem.request_body("E", b"x")["generationConfig"]["maxOutputTokens"], 2048)
        self.assertAlmostEqual(gem.worst_usd(gem.MODEL, 10) - gem.worst_usd(gem.MODEL, 10, 1024), 1024 * 0.75 / 1e6)

    def test_meaning_changing_errors_first_and_the_rest_to_the_person(self):
        results = [{"id": str(n), "status": s} for n, s in enumerate(("LECH", "LECH", "KHOP", "CHUA_DINH_VI", "KHONG_RA_CHU"))]
        results[1]["worst"] = {"span": "P001", "a": 5, "b": 15}
        rows = [{"severity": s} for s in ("LOW", "CAO", "HIGH", "Vừa", "odd")]
        got = rp.choose(results, rows, {"P001": (0, 30)}, None, [])
        self.assertEqual([x["id"] for x, _ in got], ["1", "3", "0", "4"])
        self.assertEqual([c for _, c in got], [(5.0, 15.0), None, None, None])


class HeldAudioTests(RunBase):
    AUDIO = b"invented audio bytes"

    def row(self, a, b, anchors=100, method="NEO_CHU", span="P001"):
        return {"span": span, "startSec": a, "endSec": b, "method": method, "anchors": anchors}

    def moc(self, *rows, talk="9.999", audio=AUDIO):
        return json.dumps({"talk_id": talk, "audio_sha256": sha(audio), "segments": list(rows)}).encode()

    def spans(self, complete=True, audio=AUDIO, limits=(0, 100), **rows):
        return json.dumps({"complete": complete, "talk": "9.999", "source_audio_sha256_joined": sha(audio),
                           "range": list(limits), "spans": rows}).encode()

    def candidate(self, a, b, anchors=100, method="TINYASR_CANDIDATE"):
        return {"startSec": a, "endSec": b, "method": method, "anchor_count": anchors}

    def test_clip_stays_inside_one_measured_span_away_from_its_ends(self):
        spans = {"P001": (0.0, 30.0), "P003": (60.0, 90.0)}
        clip = lambda a, b, span="P001", ranges=None, held=(): rp.cut({"span": span, "a": a, "b": b}, spans, ranges, list(held))
        self.assertEqual(clip(0, 16), (1.0, 16.0))
        self.assertEqual(clip(20, 70), (20.0, 29.0))  # never across the gap to the next span
        self.assertEqual(clip(55, 70, "P003"), (61.0, 70.0))
        for none in (clip(28, 40), clip(40, 55), clip(5, 20, "P002"), clip(2, 6)):
            self.assertIsNone(none)
        self.assertEqual(clip(2, 18, ranges=[[0, 12], [14, 30]]), (2.0, 12.0))
        self.assertEqual(clip(2, 18, held=[(20, 25)]), (2.0, 15.0))
        self.assertEqual(clip(12, 28, held=[(2, 10)]), (15.0, 28.0))
        self.assertIsNone(clip(8, 16, held=[(10, 11)]))

    def test_only_measured_spans_count_in_both_formats(self):
        rows = [self.row(0, 30), self.row(30, 40, 49, span="P002"), self.row(40, 91, 50, span="P003"),
                self.row(91, 99, 100, "NOI_SUY", "P004"), self.row(None, None, 0, "CHUA_DINH_VI", "P005")]
        self.assertEqual(rp.read_table(self.moc(*rows), "9.999", self.AUDIO, set()),
                         ({"P001": (0, 30)}, ["P002", "P003", "P004", "P005"]))
        got = rp.read_table(self.spans(P001=self.candidate(0, 50, 50), P002=self.candidate(50, 60, 100, "GUESS")),
                            "9.999", self.AUDIO, set())
        self.assertEqual(got, ({"P001": (0, 50)}, ["P002"]))
        top = json.loads(self.spans())
        top["P007"] = self.candidate(5, 20)
        self.assertEqual(rp.read_table(json.dumps(top).encode(), "9.999", self.AUDIO, set())[0], {"P007": (5, 20)})

    def test_bad_tables_are_refused(self):
        good = self.row(0, 30)
        cases = {"BANG_CO_DOAN_GIU": self.moc(good), "BANG_KHAC_BAI": self.moc(good, talk="9.998"),
                 "SAI_AUDIO_CUA_BANG": self.moc(good, audio=b"other"),
                 "BANG_CHUA_XONG": self.spans(complete=False, P001=self.candidate(0, 30)),
                 "BANG_CHONG_LAN": self.moc(good, self.row(29, 60, span="P003")), "BANG_SAI": b"{"}
        for code, data in cases.items():
            held = {"P001"} if code == "BANG_CO_DOAN_GIU" else set()
            with self.assertRaisesRegex(Block, code):
                rp.read_table(data, "9.999", self.AUDIO, held)
        for data, code in ((self.moc(self.row(50, 80), self.row(10, 40, span="P003")), "BANG_CHONG_LAN"),
                           (self.moc(self.row(30, 10)), "BANG_SAI"),
                           (self.spans(limits=(0, 20), P001=self.candidate(0, 30)), "BANG_SAI")):
            with self.assertRaisesRegex(Block, code):
                rp.read_table(data, "9.999", self.AUDIO, set())

    def test_paid_job_with_a_held_span_in_the_table_sends_nothing(self):
        drive = self.drive(doan_giu=[{"id": "P001"}])
        g = base.FakeGemini()
        with self.assertRaisesRegex(Block, "BANG_CO_DOAN_GIU"):
            self.go(drive, g)
        self.assertEqual((g.bodies, drive.result()["trang_thai"]), ([], "LOI"))

    def test_held_seconds_in_the_ticket_are_cut_away(self):
        drive = self.drive(doan_giu=[{"id": "P002", "khoang": [40, 70]}])
        self.go(drive)
        self.assertEqual([(r["clip_start_sec"], r["clip_end_sec"]) for r in drive.receipts()], [(2.0, 19.0), (75.0, 89.0)])

    def prefixed(self, **change):
        """A table timed on the first 70 s of the audio only; P003 was only estimated there."""
        audio = (self.job / "talk.wav").read_bytes()
        prefix = audio[:44 + 70 * 32000]
        table = self.spans(audio=prefix, limits=(0, 70), P001=self.candidate(0, 30),
                           P003=self.candidate(60, 70, 100, "GUESS"))
        moc = dict({"id": "TABLE", "sha256": sha(table), "audio_bytes": len(prefix)}, **change)
        drive = self.drive(moc=moc)
        drive.files["TABLE"] = table
        return drive

    def test_estimated_spans_and_everything_past_the_timed_bytes_are_never_sent(self):
        drive = self.prefixed()
        g = self.go(drive, out=self.tmp / "prefix")
        self.assertEqual(len(g.bodies), 1)
        self.assertLessEqual(drive.receipts()[0]["clip_end_sec"], 29.0)
        self.assertEqual((self.tmp / "prefix/timed.wav").stat().st_size, 44 + 70 * 32000)
        self.assertEqual((drive.result()["khong_ro"], drive.result()["dem"]["cho_nguoi"]), (["P003"], 1))

    def test_wrong_table_pin_or_audio_length_is_refused(self):
        for change in ({"sha256": "0" * 64}, {"audio_bytes": 10 ** 9}):
            drive = self.prefixed(**change)
            g = base.FakeGemini()
            with self.assertRaisesRegex(Block, "SAI_BANG_GIO"):
                self.go(drive, g)
            self.assertEqual(g.bodies, [])


class MakeTicketTests(base.Base):
    def make(self, *args):
        self.count = getattr(self, "count", 0) + 1
        out = self.tmp / f"t{self.count}.json"
        quiet = io.StringIO()
        with contextlib.redirect_stderr(quiet):
            code = mk.main([*args, "--out", str(out)])
        return code, json.loads(out.read_text(encoding="utf-8")) if out.is_file() else None

    def test_the_four_tickets(self):
        scope = str(self.job / "scope.json")
        for args in (["chuan-bi", "--scope", scope], ["chay", "--scope", scope, "--job-id", "a"],
                     ["chay", "--scope", scope, "--job-id", "a", "--max-usd", "0.02", "--loi", "yes", "--held", "P002=40:55"],
                     ["dung", "--talk", "9.999", "--job-id", "*"], ["tiep-tuc", "--talk", "9.999", "--job-id", "a"]):
            code, t = self.make(*args)
            self.assertEqual((code, mk.validate(t)), (0, ""), args)

    def test_refusals(self):
        scope = str(self.job / "scope.json")
        paid = ["chay", "--scope", scope, "--job-id", "a", "--max-usd"]
        for args in ([*paid, "0.02"], [*paid, "0.03", "--loi", "y"], [*paid, "0", "--held", "P2"]):
            self.assertEqual(self.make(*args), (2, None), args)
        zero = base.make_job(self.tmp / "zero", max_usd=0) / "scope.json"
        self.assertEqual(self.make("chay", "--scope", str(zero), "--job-id", "a", "--max-usd", "0.01", "--loi", "y"), (2, None))

    def test_table_needs_the_audio_it_was_timed_on(self):
        audio = self.job / "talk.wav"
        part = self.tmp / "part.wav"
        part.write_bytes(audio.read_bytes()[:1000])
        table = self.tmp / "table.json"
        table.write_text(json.dumps({"source_audio_sha256_joined": sha(part.read_bytes())}))
        args = ["chay", "--scope", str(self.job / "scope.json"), "--job-id", "a", "--moc", str(table), "--moc-id", "ID1"]
        self.assertEqual(self.make(*args, "--audio", str(audio))[0], 2)
        code, t = self.make(*args, "--audio", str(audio), "--joined", str(part))
        self.assertEqual((code, t["moc"]["audio_bytes"]), (0, 1000))


class WorkflowTests(unittest.TestCase):
    TEXT = (HERE.parents[2] / ".github/workflows/aon-error-job.yml").read_text(encoding="utf-8")

    def test_run_name_is_the_title_the_gs_looks_for(self):
        self.assertIn("run-name: \"${{ inputs.phieu && format('AON phieu {0} #{1}', inputs.phieu, inputs.lan) || 'AON error job' }}\"",
                      self.TEXT)
        self.assertIn('"AON phieu " + job.phieu + " #" + job.lan', GS)

    def test_ticket_route(self):
        self.assertIn('exec python training/translation-burmese/flash_audio_review/run_phieu.py --phieu "$PHIEU" '
                      '--out "$RUNNER_TEMP/phieu" --engine "$RUNNER_TEMP/tinyasr"', self.TEXT)
        self.assertIn("inputs.phieu && secrets.GEMINI_API_KEY", self.TEXT)
        for name in ("AON_Phieu_Viec.gs", "run_phieu.py", "make_ticket.py", "test_phieu_viec.py"):
            self.assertIn(f"flash_audio_review/{name}'", self.TEXT)
        self.assertIn("-p test_phieu_viec.py", self.TEXT)

    @unittest.skipUnless(shutil.which("bash") and shutil.which("awk"), "bash or awk is missing")
    def test_ticket_inputs_are_checked(self):
        block = self.TEXT.split("- name: Check the inputs")[1].split("        run: |\n")[1].split("      - uses:")[0]
        script = "\n".join(line[10:] for line in block.splitlines())

        def code(phieu="", lan="1"):
            env = dict(os.environ, TALK="9.999", MAX_USD="0", MAX_CALLS="0", PHIEU=phieu, LAN=lan)
            return subprocess.run(["bash", "-c", script], env=env, capture_output=True).returncode

        self.assertEqual((code(), code("9.999-20270101T000000Z", "2")), (0, 0))
        for bad in ({"phieu": "x"}, {"phieu": "9.999-20270101T000000Z; id"}, {"lan": "x"}, {"lan": "1000"}):
            self.assertNotEqual(code(**bad), 0, bad)


if __name__ == "__main__":
    unittest.main()
