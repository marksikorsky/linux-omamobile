"""Model the input-free part of the MIF service with a virtual sysfs."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import adaptive as a

class TouchDiscovery(unittest.TestCase):
    def test_irq_can_move_between_boots(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)
            with patch.object(a,"INPUT_ROOT",p), patch.object(a,"IRQ_ROOT",p):
                for d in ("input8","59","60"): (p/d).mkdir()
                (p/"input8/name").write_text("Synaptics TouchComm Touchscreen\n")
                (p/"60/actions").write_text("dwc3\n")
                self.assertIsNone(a.discover_touch())
                (p/"59/actions").write_text("spi0.0\n")
                self.assertIsNone(a.discover_touch())
                (p/"59/per_cpu_count").write_text("17")
                self.assertEqual(a.discover_touch(),p/"59/per_cpu_count")
                (p/"60/actions").write_text("spi0.0")
                with self.assertRaises(RuntimeError): a.discover_touch()
                (p/"60/actions").write_text("dwc3, spi0.0")
                with self.assertRaises(RuntimeError): a.discover_touch()
                (p/"59/actions").write_text("dwc3")
                (p/"60/actions").write_text("spi0.0")
                (p/"60/per_cpu_count").write_text("1")
                self.assertEqual(a.discover_touch(),p/"60/per_cpu_count")

    def test_missing_or_unexpected_device_cannot_load_module(self):
        with TemporaryDirectory() as tmp, patch.object(a,"TOUCH",None), \
                patch.object(a.subprocess,"run") as cmd:
            p=Path(tmp)
            with patch.object(a,"INPUT_ROOT",p), patch.object(a,"IRQ_ROOT",p):
                (p/"59").mkdir()
                (p/"59/actions").write_text("spi0.0")
                (p/"59/per_cpu_count").write_text("0")
                with self.assertRaisesRegex(RuntimeError,"missing touchscreen IRQ"): a.load()
                (p/"input2").mkdir()
                (p/"input2/name").write_text("Other device")
                with self.assertRaisesRegex(RuntimeError,"unexpected touchscreen"): a.load()
                cmd.assert_not_called()

class Adaptive(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p=p=Path(tmp.name)
        for key,path in dict(DRM=p/"dpms",TOUCH=p/"irq",GPU=p/"gpu",CAM=[p/"w",p/"t"],
                             LEASE=p/"lease",PARAM=p,FREQ=p/"freq").items():
            stub=patch.object(a,key,path)
            stub.start()
            self.addCleanup(stub.stop)
        self.t=0.
        stub=patch.object(a.time,"monotonic",lambda:self.t)
        stub.start()
        self.addCleanup(stub.stop)
        for d in a.CAM+[a.GPU]: d.write_text("suspended")
        a.TOUCH.write_text("1")
        a.DRM.write_text("On")
        a.LEASE.write_text("0")
        (p/"errors").write_text("0")
        self.status=dict(flips=1,refresh_hz=60,trigger_masked=0,panel_asleep=0)
        self.policy=a.Still()
    def step(self,dt=0,**changes):
        self.t+=dt
        self.policy.step(dict(self.status,**changes))
        return a.read(a.LEASE)
    def test_debounce(self):
        self.assertEqual(self.step(),"0")
        self.assertEqual(self.step(.5),"0")
        self.assertEqual(self.step(.5),"3")
        self.assertEqual(self.step(.2,flips=2),"0")
        self.assertEqual(self.step(.5,flips=2),"0")
        self.assertEqual(self.step(.3,flips=2),"3")
    def test_trigger_cancel(self):
        for k,v in (("trigger_masked",1),("panel_asleep",1),("refresh_hz",120)):
            self.step()
            self.assertEqual(self.step(1),"3")
            self.assertEqual(self.step(**{k:v}),"0")
    def test_camera_gpu_touch_dpms(self):
        for p in [*a.CAM,a.GPU,a.TOUCH,a.DRM]:
            old=a.read(p)
            self.step()
            self.assertEqual(self.step(1),"3")
            p.write_text("2" if p==a.TOUCH else "Off" if p==a.DRM else "active")
            self.assertEqual(self.step(),"0")
            p.write_text(old)
    def test_firmware(self):
        self.step()
        (self.p/"errors").write_text("1")
        with self.assertRaises(RuntimeError): self.step(1)
    def test_busy(self):
        self.step()
        with patch.object(Path,"write_text",side_effect=BlockingIOError(a.errno.EBUSY,"busy")):
            self.assertEqual(self.step(1),"0")
        self.assertEqual(self.step(1),"0")
    def test_no_owner(self):
        with patch.object(a,"ARM",self.p/"owner"),patch.object(a.subprocess,"run") as cmd:
            a.ARM.write_text("other")
            a.unload()
            cmd.assert_not_called()

    def test_light_load_and_high_frequency(self):
        self.policy=a.Adaptive()
        a.GPU.write_text("active")
        a.FREQ.write_text("150000000")
        (self.p/"runtime_suspended_time").write_text("27")
        self.step()
        self.step(.3)
        self.assertFalse((self.p/"light").exists())
        self.step(.2)
        self.assertEqual(a.read(self.p/"light"),"2")
        a.LEASE.write_text("1")
        a.FREQ.write_text("302000000")
        self.assertEqual(self.step(.5),"0")
        self.assertFalse(self.policy.light)
        a.GPU.write_text("suspended")
        self.step(.5)
        self.assertEqual(self.step(.8),"3")

    def test_light_excludes_recent_sleep_or_active_camera(self):
        self.policy=a.Adaptive()
        a.GPU.write_text("active")
        a.FREQ.write_text("150000000")
        for n in range(4):
            (self.p/"runtime_suspended_time").write_text(str(n))
            self.step(.75)
        a.CAM[1].write_text("active")
        self.step(.75)
        self.assertFalse((self.p/"light").exists())

    def test_renewal_after_input_needs_quiet_interval(self):
        self.policy=a.Adaptive()
        a.GPU.write_text("active")
        a.FREQ.write_text("150000000")
        (self.p/"runtime_suspended_time").write_text("1")
        self.step()
        self.step(.55)
        self.assertTrue(self.policy.light)
        # A zero lease after an application means the input handler raised MIF.
        self.step(.55)
        self.assertFalse(self.policy.light)
        self.step(.2)
        self.assertFalse(self.policy.light)
        self.step(.3)
        self.assertTrue(self.policy.light)

    def test_other_build_no_load(self):
        import adaptive_service as service
        from types import SimpleNamespace
        fake=SimpleNamespace(release="7.3.0-rc6-omamobile-komodo+",version="#11 SMP PREEMPT")
        with patch.object(a.os,"uname",return_value=fake),patch.object(a,"load") as module,patch("builtins.print"):
            service.main()
            module.assert_not_called()

if __name__=="__main__": unittest.main()
