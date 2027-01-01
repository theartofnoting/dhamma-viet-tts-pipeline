import hashlib,tempfile,zipfile,unittest
from pathlib import Path
from extract_task_packet import packet
from aon_workflow import digest
class T(unittest.TestCase):
 def test_exact_and_scope(self):
  with tempfile.TemporaryDirectory() as td:
   root=Path(td);arc=root/"input.zip";entries=[]
   with zipfile.ZipFile(arc,"w") as z:
    for lang in ("MY","EN","VI"):
     b=lang.encode();name=lang+".txt";z.writestr(name,b);entries.append({"span":"P001","lang":lang,"path":name,"sha256":hashlib.sha256(b).hexdigest()})
   spec={"archive_sha256":digest(arc),"task_key":"TEST","scope":["P001"],"members":entries}
   self.assertEqual(packet(arc,spec,root/"out.txt")["members"],3)
   spec["members"][0]["span"]="P002"
   with self.assertRaises(ValueError):packet(arc,spec,root/"other.txt")
if __name__=="__main__":unittest.main()
