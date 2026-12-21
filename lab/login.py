"""Use the Fedora authentication stack. No access to its template files."""
from pathlib import Path
import json
import os
import select
import tempfile
import time
import subprocess
import sys
from gi.repository import Gio, GLib

SERVICE = "net.reactivated.Fprint"
TARGET = 30
ROOT = "/net/reactivated/Fprint"
STATE = Path(GLib.get_user_state_dir()) / "fedora-scanner"
SLOTS = [f"{hand}-{finger}" for hand in ("right","left")
         for finger in ("thumb","index-finger","middle-finger","ring-finger","little-finger")]


def proxy(path, interface):
    return Gio.DBusProxy.new_for_bus_sync(Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE,
        None, SERVICE, path, SERVICE + "." + interface, None)


def call(obj, method, arg=None):
    args = GLib.Variant("(s)", (arg,)) if arg is not None else None
    return obj.call_sync(method, args, Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
                         90000, None).unpack()


def device_property(dev, name):
    value = dev.get_cached_property(name)
    if value is None:
        raise ValueError(f"Missing device property: {name}")
    return value.unpack()


def device():
    path, = call(proxy(ROOT + "/Manager", "Manager"), "GetDefaultDevice")
    dev = proxy(path, "Device")
    if "A921" not in device_property(dev, "name"):
        raise ValueError("Unexpected device")
    return dev


def fingers(dev):
    try:
        return set(call(dev, "ListEnrolledFingers", "")[0])
    except GLib.Error as exc:
        if Gio.DBusError.get_remote_error(exc) == SERVICE + ".Error.NoEnrolledPrints":
            return set()
        raise


def enabled():
    opts = subprocess.check_output(["/usr/bin/authselect", "current", "--raw"],
                                   timeout=5, text=True).split()
    if "with-fingerprint" not in opts:
        return False
    for name in ("fingerprint-auth", "system-auth"):
        if not any("pam_fprintd.so" in line.split() for line in
                   Path("/etc/pam.d", name).read_text().splitlines() if line.startswith("auth")):
            raise ValueError("Unexpected PAM configuration")
    return True


def save(name, values):
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=STATE, mode="w", delete=False) as out:
        try:
            json.dump(values, out)
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name, STATE / name)
        finally:
            Path(out.name).unlink(missing_ok=True)


def load(name):
    try:
        with (STATE / name).open() as src:
            return json.loads(src.read(512))
    except (OSError, ValueError, RecursionError):
        return None


def pending_pair(slots):
    pair = load("replacement")
    if (len(slots) == 2 and isinstance(pair, list) and len(pair) == 2
            and all(s in SLOTS for s in pair) and set(pair) == slots):
        return pair
    return None


def recover(dev, keep_new):
    pair = pending_pair(fingers(dev))
    if not pair:
        return "changed"
    keep, remove = reversed(pair) if keep_new else pair
    result = scan(dev, "Verify", keep)
    if result != "verify-match":
        return "cancelled" if result == "cancelled" else "not-recovered"
    if pending_pair(fingers(dev)) != pair:
        return "changed"
    call(dev, "DeleteEnrolledFinger", remove)
    if fingers(dev) != {keep}:
        return "changed"
    (STATE / "replacement").unlink(missing_ok=True)
    return "recovered"


def metrics():
    values = load("checks")
    if (isinstance(values, list) and len(values) == 3 and
            all(type(n) is int and 0 <= n < 2**63 for n in values)
            and values[0] <= values[1]):
        return values
    return [0, 0, 0]


def check(dev):
    start = time.monotonic()
    result = scan(dev, "Verify", "any")
    elapsed = round((time.monotonic() - start) * 1000)
    if result not in ("verify-match", "verify-no-match"):
        return "cancelled" if result == "cancelled" else "system-error"
    hits, total, ms = metrics()
    match = result == "verify-match"
    try:
        save("checks", [hits + int(match), total + 1, ms + elapsed])
    except OSError:
        emit("stats-error")
    return "system-match" if match else "system-miss"


def status():
    dev = device()
    slots = fingers(dev)
    count = len(slots)
    model = "recovery" if count == 2 and pending_pair(slots) else None
    if count == 1:
        try:
            model = call(dev, "LabStatus", "")
        except GLib.Error as exc:
            if not (Gio.DBusError.get_remote_error(exc) or "").endswith("UnknownMethod"):
                model = "unavailable"
    return enabled(), count, device_property(dev, "num-enroll-stages"), model


def capacity(stages):
    # A921 reports one extra stage for duplicate detection. Legacy Lab has 10+1.
    return TARGET if stages == TARGET + 1 else 3


def series(dev, calibrate):
    slots = fingers(dev)
    if len(slots) != 1:
        return "changed"
    slot = next(iter(slots))
    if calibrate:
        limit = capacity(device_property(dev, "num-enroll-stages"))
        active, samples, _, updates, _ = call(dev, "LabStatus", "")
        if not active:
            return "learning-off"
        emit(f"progress {samples} {limit}")
    while True:
        result = scan(dev, "Verify", slot)
        if result == "cancelled":
            return "stopped"
        if result not in ("verify-match", "verify-no-match"):
            return "system-error"
        if result == "verify-no-match":
            emit("miss")
        elif not calibrate:
            emit("hit")
        else:
            active, count, _, revision, _ = call(dev, "LabStatus", "")
            if not active:
                return "learning-off"
            if revision != updates:
                emit(f"progress {count} {limit}")
                if count >= limit:
                    return "calibrated"
            else:
                emit("similar")
            updates = revision
        # Give the user time to lift the finger. Closing stdin stops between scans.
        if "--interactive" in sys.argv and select.select([0], [], [], 0.65)[0]:
            return "stopped"


def emit(event):
    print(event, flush=True)


def scan(dev, operation, slot):
    loop = GLib.MainLoop()
    outcome = None
    count = 0

    def event(_, sender, name, args):
        nonlocal outcome, count
        if name != operation + "Status":
            return
        status_code, finished = args.unpack()
        if finished:
            outcome = status_code
            loop.quit()
        elif status_code == "enroll-stage-passed":
            count += 1
            emit(f"stage {count}")
        else:
            emit("retry")

    def cancel(*_):
        nonlocal outcome
        if outcome is None:
            outcome = "cancelled"
            loop.quit()
        return GLib.SOURCE_CONTINUE

    hook = dev.connect("g-signal", event)
    try:
        if operation == "Enroll":
            stages = device_property(dev, "num-enroll-stages")
            emit(f"total {max(1, stages - 1)}")
        call(dev, operation + "Start", slot)
        emit("check-touch" if operation == "Verify" else "touch")
        try:
            timer = GLib.timeout_add_seconds(90, cancel)
            watch = None
            if "--interactive" in sys.argv:
                watch = GLib.io_add_watch(0, GLib.PRIORITY_DEFAULT, GLib.IO_HUP | GLib.IO_IN, cancel)
            try:
                loop.run()
            finally:
                GLib.source_remove(timer)
                if watch:
                    GLib.source_remove(watch)
        finally:
            call(dev, operation + "Stop")
    finally:
        dev.disconnect(hook)
    return outcome


def delete_one(dev):
    old = fingers(dev)
    if len(old) != 1:
        return "changed"
    call(dev, "DeleteEnrolledFinger", next(iter(old)))
    return "deleted" if not fingers(dev) else "changed"


def replace(dev, adding=False):
    old = fingers(dev)
    slot = next((name for name in SLOTS if name not in old), None)
    if not slot:
        return "full"
    if len(old) != (0 if adding else 1):
        return "changed"
    if not adding:
        save("replacement", [next(iter(old)), slot])
    result = enroll(dev, old, slot)
    if not adding and (result in ("replaced", "unverified", "duplicate") or fingers(dev) == old):
        (STATE / "replacement").unlink(missing_ok=True)
    return result


def enroll(dev, old, slot):
    result = scan(dev, "Enroll", slot)
    if result == "cancelled":
        return result
    if result != "enroll-completed":
        return "duplicate" if result == "enroll-duplicate" else "enroll-error"
    try:
        verified = scan(dev, "Verify", slot)
    except GLib.Error:
        verified = "verify-error"
    if fingers(dev) != old | {slot}:
        return "changed"
    if verified != "verify-match":
        call(dev, "DeleteEnrolledFinger", slot)
        if fingers(dev) != old:
            return "changed"
        return "cancelled" if verified == "cancelled" else "unverified"
    if not old:
        return "added"
    call(dev, "DeleteEnrolledFinger", next(iter(old)))
    return "replaced" if fingers(dev) == {slot} else "changed"


if __name__ == "__main__":
    try:
        reader = device()
        commands = {"pause":"LabPause", "resume":"LabResume", "reset":"LabReset"}
        if sys.argv[1] in commands:
            call(reader,commands[sys.argv[1]],"")
            emit(sys.argv[1])
            sys.exit(0)
        call(reader, "Claim", "")
        try:
            if sys.argv[1] in ("replace", "add"):
                result = replace(reader, adding=sys.argv[1] == "add")
            elif sys.argv[1] in ("keep-old", "keep-new"):
                result = recover(reader, sys.argv[1] == "keep-new")
            elif sys.argv[1] == "delete":
                result = delete_one(reader)
            elif sys.argv[1] == "check":
                result = check(reader)
            elif sys.argv[1] in ("calibrate", "test"):
                result = series(reader, sys.argv[1] == "calibrate")
            else:
                raise ValueError()
        finally:
            call(reader, "Release")
        emit(result)
    except GLib.Error as exc:
        remote = Gio.DBusError.get_remote_error(exc) or ""
        emit("denied" if remote.endswith("PermissionDenied") else "system-error")
    except Exception:
        emit("system-error")
