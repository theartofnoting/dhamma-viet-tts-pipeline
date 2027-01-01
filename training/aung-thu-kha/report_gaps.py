#!/usr/bin/env python3
"""Private local gap inventory for TALK_REVIEW + SPAN_QUEUE + TASKS exports.
No model, network, sheet writes, or publication. A ledger gap is not missing source.
"""
import argparse,csv,json,re,hashlib
from collections import Counter,defaultdict
from pathlib import Path
TALK=re.compile(r"\d\.\d{3}$");SPAN=re.compile(r"P\d{3}$")
def read(path,headers):
 with path.open(encoding="utf-8-sig",newline="") as f:
  r=csv.DictReader(f)
  if not set(headers).issubset(r.fieldnames or []):raise ValueError(f"{path.name} missing columns")
  return list(r)
def group(s):
 s=s.casefold().strip()
 if s.startswith("đủ"):return "FULL_TEXT_REPORTED"
 if s.startswith("giữ riêng"):return "HOLD_SOURCE_OR_PRIVACY"
 if s.startswith(("có một phần","thiếu đoạn")):return "PARTIAL_TEXT"
 if s.startswith(("unknown / chưa tìm thấy","chưa tìm thấy")):return "SOURCE_NOT_LOCATED"
 if s.startswith(("chỉ có","có tiếng anh")):return "ONE_LANGUAGE_REPORTED"
 if s.startswith("chưa xác minh"):return "UNCLASSIFIED"
 return "STATUS_UNKNOWN"
def number(s,allow_unknown=False):
 s=(s or "").strip()
 if allow_unknown and s in ("","Chưa rõ","UNKNOWN"):return None
 if not re.fullmatch(r"\d+",s):raise ValueError("invalid numeric ledger count")
 return int(s)
def report(talks,spans,tasks):
 seen={};errors=[];out=[];byspan=defaultdict(dict);bytask=defaultdict(list);task_keys=set();counts=Counter();gate_counts=Counter()
 for i,r in enumerate(talks,2):
  tid=r["Mã bài"]
  if not TALK.fullmatch(tid or "") or tid in seen:errors.append(f"TALK row {i}: bad/duplicate ID");continue
  try:
   done=number(r["Đoạn đã rà văn bản"]);plan=number(r["Tổng đoạn (kế hoạch)"],True)
   if plan is not None and done>plan:raise ValueError("done exceeds plan")
  except ValueError as e:errors.append(f"TALK row {i}: {e}");continue
  seen[tid]=(r,done,plan)
 for i,r in enumerate(spans,2):
  tid=r["Talk"];pid=r["Span ID"]
  if tid not in seen or not SPAN.fullmatch(pid or "") or r["Span key"]!=f"{tid}:{pid}" or pid in byspan[tid]:
   errors.append(f"SPAN row {i}: bad/duplicate/orphan ID");continue
  plan=seen[tid][2]
  if plan is not None and int(pid[1:])>plan:errors.append(f"SPAN row {i}: ID outside current plan")
  byspan[tid][pid]=r
  for gate in ("Independent TTS gate","MAIN release gate"):
   value=r.get(gate) or "BLANK"
   gate_counts[f"{gate}:{value}"]+=1
 for i,r in enumerate(tasks,2):
  key=r["Task key"]
  if not key:continue
  if key in task_keys:errors.append(f"TASK row {i}: duplicate key");continue
  task_keys.add(key)
  m=re.search(r"\b\d\.\d{3}\b",r["Talk / scope"] or "")
  if m and m[0] in seen:bytask[m[0]].append((key,r["Agent status"],r.get("Next action") or ""))
 for tid,(r,done,plan) in seen.items():
  state=group(r["Bản dịch Anh–Việt"]);counts[state]+=1
  known=set(byspan[tid]);expected={f"P{i:03}" for i in range(1,plan+1)} if plan is not None else set()
  delta=done-len(known)
  # 'not tracked' means absence of a span row, never proof of missing translation.
  gaps=sorted(expected-known)
  tasks_here=bytask[tid]
  source_action={"FULL_TEXT_REPORTED":"verify independent source/audio evidence; backup if allowed","PARTIAL_TEXT":"locate existing missing segments; do not retranslate automatically","ONE_LANGUAGE_REPORTED":"locate missing language/counterpart","SOURCE_NOT_LOCATED":"recover pinned source, do not assume nonexistent","HOLD_SOURCE_OR_PRIVACY":"resolve mapping or privacy before release","UNCLASSIFIED":"inventory authorised sources","STATUS_UNKNOWN":"inspect ledger status"}[state]
  out.append({"talk_id":tid,"category":state,"planned_spans":plan if plan is not None else "",
    "reported_text_reviewed":done,"planned_minus_reported":plan-done if plan is not None else "",
    "tracked_span_rows":len(known),"reported_minus_tracked":delta,
    "not_in_span_queue_ids":";".join(gaps) if plan is not None else "UNKNOWN_PLAN",
    "main_backup_status":r["GitHub"],"audio_status":r["Rà audio / bản gốc"],
    "task_keys_states":"; ".join(f"{k}={v}" for k,v,_ in tasks_here),
    "next_action":source_action+("; reconcile per-span receipts, not missing translation inference" if delta else ""),
    "ledger_note":r["Trạng thái tiếp theo"],"release_status":"NOT_CERTIFIED_BY_LEDGER"})
 summary={"talks":len(seen),"category_counts":dict(counts),"known_plan_spans":sum(p or 0 for _,_,p in seen.values()),
  "reported_text_reviewed":sum(d for _,d,_ in seen.values()),
  "known_plan_minus_reported":sum(p-d for _,d,p in seen.values() if p is not None),
  "unknown_plan_talks":sum(p is None for _,_,p in seen.values()),
  "partial_text_planned_minus_reported":sum(int(r["planned_minus_reported"]) for r in out if r["category"]=="PARTIAL_TEXT" and r["planned_minus_reported"]!=""),
  "tracked_span_rows":sum(len(x) for x in byspan.values()),"reported_missing_from_span_queue":sum(max(r["reported_minus_tracked"],0) for r in out),
  "tracker_overcount":sum(max(-r["reported_minus_tracked"],0) for r in out),
  "gate_state_counts":dict(gate_counts),"release_certified_by_report":0,"errors":errors,
  "warning":"Counts are ledger evidence only; absent span rows are not evidence of missing source. No release certification."}
 return summary,out
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument("--talks",type=Path,required=True);p.add_argument("--spans",type=Path,required=True);p.add_argument("--tasks",type=Path,required=True);p.add_argument("--outdir",type=Path,required=True);a=p.parse_args()
 t=read(a.talks,["Mã bài","Bản dịch Anh–Việt","Đoạn đã rà văn bản","Tổng đoạn (kế hoạch)","GitHub","Rà audio / bản gốc","Trạng thái tiếp theo"]);s=read(a.spans,["Span key","Talk","Span ID","Independent TTS gate","MAIN release gate"]);q=read(a.tasks,["Task key","Talk / scope","Agent status","Next action"])
 summary,out=report(t,s,q);summary["input_sha256"]={k:hashlib.sha256(v.read_bytes()).hexdigest() for k,v in {"talks":a.talks,"spans":a.spans,"tasks":a.tasks}.items()}
 a.outdir.mkdir(parents=True,exist_ok=True)
 for name in ("gap_summary.json","talk_gap_report.csv"):
  if (a.outdir/name).exists():raise ValueError("refuse overwrite existing snapshot; use new outdir")
 (a.outdir/"gap_summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
 with (a.outdir/"talk_gap_report.csv").open("w",encoding="utf-8-sig",newline="") as f:
  w=csv.DictWriter(f,fieldnames=list(out[0]) if out else ["talk_id"]);w.writeheader();w.writerows(out)
 print(json.dumps(summary,ensure_ascii=False,indent=2));return 2 if summary["errors"] else 0
if __name__=="__main__":raise SystemExit(main())
