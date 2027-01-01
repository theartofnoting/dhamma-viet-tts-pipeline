import unittest
from report_gaps import report
def talk(tid="1.001",status="Đủ Anh–Việt",done="2",plan="2"):
 return {"Mã bài":tid,"Bản dịch Anh–Việt":status,"Đoạn đã rà văn bản":done,"Tổng đoạn (kế hoạch)":plan,"GitHub":"Đã lưu main","Rà audio / bản gốc":"HOLD","Trạng thái tiếp theo":""}
def span(t="1.001",p="P001",g="HOLD"):return {"Talk":t,"Span ID":p,"Span key":t+":"+p,"Independent TTS gate":g,"MAIN release gate":g}
class T(unittest.TestCase):
 def test_tracker_gap_not_translation(self):
  s,r=report([talk()],[span()],[])
  self.assertEqual(s["reported_missing_from_span_queue"],1)
  self.assertEqual(s["known_plan_minus_reported"],0)
  self.assertEqual(r[0]["release_status"],"NOT_CERTIFIED_BY_LEDGER")
 def test_partial_source_gap(self):
  s,r=report([talk(status="Có một phần",done="1",plan="3")],[span()],[])
  self.assertEqual(s["partial_text_planned_minus_reported"],2)
  self.assertEqual(r[0]["not_in_span_queue_ids"],"P002;P003")
 def test_duplicate_and_orphan(self):
  s,r=report([talk()],[span(),span(),span("1.002")],[])
  self.assertEqual(len(s["errors"]),2)
 def test_unknown_plan(self):
  s,r=report([talk(status="Chưa xác minh",done="0",plan="Chưa rõ")],[],[])
  self.assertEqual(s["unknown_plan_talks"],1)
  self.assertEqual(r[0]["not_in_span_queue_ids"],"UNKNOWN_PLAN")
 def test_gate_not_autopass(self):
  s,r=report([talk(done="1",plan="1")],[span(g="PASS")],[])
  self.assertEqual(s["release_certified_by_report"],0)
 def test_missing_source_not_one_language(self):
  s,_=report([talk(status="UNKNOWN / CHƯA TÌM THẤY (chỉ có MP3)",done="0",plan="1")],[],[])
  self.assertEqual(s["category_counts"],{"SOURCE_NOT_LOCATED":1})
if __name__=="__main__":unittest.main()
