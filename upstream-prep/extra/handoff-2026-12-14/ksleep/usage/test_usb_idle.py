from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import usb_idle as x

class Usb(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p=Path(tmp.name)
        self.udc=p/"port"
        self.udc.write_text("not attached")
        stub=patch.object(Path,"glob",return_value=[self.udc])
        stub.start()
        self.addCleanup(stub.stop)
        for key,val in [("CONTROL","on"),("STATUS","active"),("ONLINE","0")]:
            path=p/key
            path.write_text(val)
            stub=patch.object(x,key,path)
            stub.start()
            self.addCleanup(stub.stop)
    def test_online(self):
        for p,val in [(x.ONLINE,"1"),(self.udc,"configured"),(self.udc,"powered")]:
            old=p.read_text()
            p.write_text(val)
            with self.assertRaises(RuntimeError): x.switch(True)
            self.assertEqual(x.read(x.CONTROL),"on")
            p.write_text(old)
    def test_restore(self):
        x.CONTROL.write_text("auto")
        x.ONLINE.write_text("1")
        x.restore()
        self.assertEqual(x.read(x.CONTROL),"on")
    def test_wrong_status(self):
        with self.assertRaises(RuntimeError): x.check(True)
        x.CONTROL.write_text("auto")
        with self.assertRaises(RuntimeError): x.check(True)
        x.STATUS.write_text("suspended")
        x.check(True)

if __name__=="__main__": unittest.main()
