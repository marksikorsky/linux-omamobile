"""Verify fail-closed setup, isolated using a synthetic CPU tree."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import c2

class Trial(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p=Path(tmp.name)
        for name,x in (("CPU",p),("WINDOW",p/"guard")):
            mock=patch.object(c2,name,x)
            mock.start()
            self.addCleanup(mock.stop)
        (p/"cpuidle").mkdir()
        (p/"online").write_text("0-7")
        (p/"cpuidle/current_driver").write_text("psci_idle")
        (p/"cpuidle/current_governor").write_text("menu")
        c2.WINDOW.write_text("0")
        for i,(model,lat,res) in enumerate([("a520",230,2000)]*4+[("a720",340,2500)]*3+[("x4",455,3500)]):
            d=c2.state(i)
            d.mkdir(parents=True)
            (d.parent/"state0").mkdir()
            (d.parent/"state0/name").write_text("WFI")
            (d.parent/"state0/disable").write_text("0")
            for file,val in dict(name=f"cpu-{model}-sleep",desc="C2",latency=lat,residency=res,
                                 disable=1,usage=0,time=0,rejected=0).items():
                (d/file).write_text(str(val))
    def test_lease(self):
        c2.arm("67",10)
        c2.check("67")
        c2.WINDOW.write_text("0")
        with self.assertRaises(RuntimeError): c2.check("67")
        c2.close()
        c2.check()
    def test_invalid(self):
        for mask,t in [("0",10),("5678",10),("",1),("7",0),("7",136),("11",3)]:
            with self.assertRaises(RuntimeError): c2.arm(mask,t)
            c2.check()
    def test_unexpected_state(self):
        for p in [c2.state(7)/"latency",c2.state(4)/"name",c2.state(0)/"desc",
                  c2.CPU/"online",c2.CPU/"cpuidle/current_governor",c2.state(0).parent/"state0/disable"]:
            val=p.read_text()
            p.write_text("bad")
            with self.assertRaises(RuntimeError): c2.arm("67",1)
            p.write_text(val)
            c2.check()
    def test_failed_arm(self):
        original=c2.put
        def busy(p,v):
            if p==c2.WINDOW: raise IOError("guard unavailable")
            original(p,v)
        with patch.object(c2,"put",busy):
            with self.assertRaises(IOError): c2.arm("67",3)
        self.assertEqual(c2.get(c2.WINDOW),"0")
        c2.close()
        c2.check()
    def test_unexpected_activity(self):
        before=c2.counts()
        for key in before:
            for cpu in (0,2,7):
                after=c2.counts()
                after[key][cpu]=1
                with self.assertRaises(RuntimeError): c2.delta(before,after,"")
                with self.assertRaises(RuntimeError): c2.delta(after,before,"1234567")
    def test_rejects(self):
        a,b=c2.counts(),c2.counts()
        b["usage"][6]=90
        b["time"][6]=840000
        b["rejected"][6]=10
        self.assertEqual(c2.delta(a,b,"67")["rejected"][6],10)
        b["rejected"][6]=11
        with self.assertRaises(RuntimeError): c2.delta(a,b,"67")
    def test_sealed(self):
        c2.WINDOW.write_text("-1")
        c2.close()
        self.assertEqual(c2.get(c2.WINDOW),"-1")
        with self.assertRaises(RuntimeError): c2.arm("67",1)

if __name__=="__main__": unittest.main()
