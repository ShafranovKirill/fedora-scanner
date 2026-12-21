"""Private session bus only. No account data, fingerprint captures or system changes."""
import os, sys, tempfile, subprocess, time, threading
from pathlib import Path
import dbus, dbus.service, dbus.mainloop.glib
import gi
gi.require_version("FPrint","2.0")
from gi.repository import GLib, FPrint

if len(sys.argv) != 3 or sys.argv[1] != "--private":
    raise SystemExit("use service/test-bus")
addr=os.environ["DBUS_SESSION_BUS_ADDRESS"]
if not addr.startswith("unix:path=/tmp/dbus-") or os.getuid()==0:
    raise SystemExit("requires an isolated dbus-run-session")
dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
bus=dbus.SessionBus()
if "org.freedesktop.PolicyKit1" in bus.list_names():
    raise SystemExit("not a fresh test bus")
class Policy(dbus.service.Object):
    actions={"net.reactivated.fprint.device.verify"}
    @dbus.service.method("org.freedesktop.PolicyKit1.Authority",
                         in_signature="(sa{sv})sa{ss}us",out_signature="(bba{ss})")
    def CheckAuthorization(self, subject, action, attrs, flags, cancel):
        return (str(action) in self.actions,False,{})

name=dbus.service.BusName("org.freedesktop.PolicyKit1",bus=bus,do_not_queue=True)
policy=Policy(name,"/org/freedesktop/PolicyKit1/Authority")
bus=dbus.SessionBus(private=True)
loop=GLib.MainLoop()
threading.Thread(target=loop.run,daemon=True).start()
ctx=FPrint.Context()
dev=next(d for d in ctx.get_devices() if d.get_driver()=="fpc_a921")
p=FPrint.Print.new(dev)
p.set_finger(FPrint.Finger.LEFT_INDEX)
p.set_username(GLib.get_user_name())
p.set_property("fpi-type",1)
p.set_property("fpi-data",GLib.Variant("aay",[bytes([i])*40 for i in range(10)]))
with tempfile.TemporaryDirectory() as state:
    path=Path(state)/p.get_username()/p.get_driver()/p.get_device_id()
    path.mkdir(parents=True)
    (path/"2").write_bytes(bytes(p.serialize()))
    env=dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS=addr, STATE_DIRECTORY=state)
    proc=subprocess.Popen([sys.argv[2],"-t"],env=env)
    try:
        for i in range(100):
            if bus.name_has_owner("net.reactivated.Fprint"):break
            if proc.poll() is not None: raise RuntimeError("service failed")
            time.sleep(.05)
        obj=bus.get_object("net.reactivated.Fprint","/net/reactivated/Fprint/Device/0")
        api=dbus.Interface(obj,"net.reactivated.Fprint.Device")
        props=dbus.Interface(obj,"org.freedesktop.DBus.Properties")
        assert props.Get("net.reactivated.Fprint.Device", "num-enroll-stages")==31
        assert list(api.ListEnrolledFingers(""))==["left-index-finger"]
        assert tuple(api.LabStatus(""))==(True,0,0,0,0)
        for method,arg in ((api.LabPause,""),(api.LabReset,""),(api.LabStatus,"root")):
            try: method(arg)
            except dbus.DBusException as e: assert "PermissionDenied" in e.get_dbus_name(), e
            else: raise AssertionError("access unexpectedly granted")
        policy.actions.add("net.reactivated.fprint.device.enroll")
        assert not api.LabPause("")[0] and not api.LabStatus("")[0]
        assert api.LabResume("")[0] and api.LabReset("")[0]
        assert (path/"2.lab").stat().st_mode & 0o777==0o600
        assert (path/"2").read_bytes()==bytes(p.serialize())
        print("Private D-Bus: list, status, denial, pause, persistence, resume, reset, immutable base OK")
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        loop.quit()
