import tempfile,unittest,json,hashlib,wave
from pathlib import Path
from check_repo_hygiene import check,PUBLIC_REVIEW_CLIPS
class T(unittest.TestCase):
 def test_data_block(self):
  with tempfile.TemporaryDirectory() as d:
   self.assertTrue(check(Path(d),["training/data/a.mp3"]))
 def test_notebook_output_block(self):
  with tempfile.TemporaryDirectory() as d:
   r=Path(d);p=r/"training/a.ipynb";p.parent.mkdir();p.write_text(json.dumps({"cells":[{"cell_type":"code","outputs":[{}],"execution_count":1}]}))
   self.assertTrue(check(r,["training/a.ipynb"]))
 def test_only_exact_owner_approved_fixtures(self):
  root=Path(__file__).resolve().parents[2]
  for name,(sha,size) in PUBLIC_REVIEW_CLIPS.items():
   p=root/name
   self.assertEqual(p.stat().st_size,size)
   self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),sha)
   with wave.open(str(p),"rb") as w:
    self.assertEqual((w.getnchannels(),w.getframerate(),w.getsampwidth(),w.getnframes()),(1,16000,2,128000))
   self.assertEqual(check(root,[name]),[])
  self.assertEqual(len(PUBLIC_REVIEW_CLIPS),2)
 def test_fixture_mutation_and_other_wav_block(self):
  with tempfile.TemporaryDirectory() as d:
   r=Path(d);name=next(iter(PUBLIC_REVIEW_CLIPS));p=r/name;p.parent.mkdir(parents=True);p.write_bytes(b"x"*PUBLIC_REVIEW_CLIPS[name][1])
   self.assertTrue(check(r,[name]))
   self.assertTrue(check(r,["training/asr-burmese/review-clips/other.wav"]))
if __name__=="__main__":unittest.main()
