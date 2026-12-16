import tempfile, unittest
from pathlib import Path
from architect_engine import Store, BuildAgent, AgencyManager, slug
class Tests(unittest.TestCase):
 def setUp(self): self.tmp=tempfile.TemporaryDirectory(); self.s=Store(Path(self.tmp.name)/"test.db")
 def tearDown(self): self.tmp.cleanup()
 def test_project_isolation(self):
  a=self.s.create_project("A","idea"); b=self.s.create_project("B","idea"); self.s.task(a,"Research","task","note")
  self.assertEqual(len(self.s.rows("tasks",a)),1); self.assertEqual(len(self.s.rows("tasks",b)),0)
 def test_approval(self):
  p=self.s.create_project("A","idea"); aid=self.s.approval(p,"publish","external")
  self.s.decide(aid,"approved"); self.assertEqual(self.s.rows("approvals",p)[0]["status"],"approved")
  with self.assertRaises(ValueError): self.s.decide(aid,"approved")
 def test_html_escape(self):
  p=self.s.create_project("X","idea"); f=BuildAgent(self.s).run(p,"<script>","<img>",{"x":"<script>alert(1)</script>"})
  data=f.read_text(); self.assertNotIn("<script>",data); self.assertIn("&lt;script&gt;",data)
 def test_offline_workflow(self):
  model=type("Offline",(),{"available":lambda self:False,"ask":lambda *a:None})()
  p=AgencyManager(self.s,model).create("Demo","Bird feeder")
  self.assertEqual(p["status"],"active"); self.assertEqual(len(self.s.rows("tasks",p["id"])),5)
  self.assertEqual(len(self.s.rows("artifacts",p["id"])),1); self.assertEqual(self.s.rows("approvals",p["id"])[0]["status"],"pending")
 def test_slug(self): self.assertEqual(slug("Bird Feeders!"),"bird-feeders")
if __name__=="__main__": unittest.main()
