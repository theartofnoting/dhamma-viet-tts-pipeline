import tempfile,unittest,json
from pathlib import Path
from check_repo_hygiene import check
class T(unittest.TestCase):
 def test_data_block(self):
  with tempfile.TemporaryDirectory() as d:
   self.assertTrue(check(Path(d),["training/data/a.mp3"]))
 def test_notebook_output_block(self):
  with tempfile.TemporaryDirectory() as d:
   r=Path(d);p=r/"training/a.ipynb";p.parent.mkdir();p.write_text(json.dumps({"cells":[{"cell_type":"code","outputs":[{}],"execution_count":1}]}))
   self.assertTrue(check(r,["training/a.ipynb"]))
if __name__=="__main__":unittest.main()
