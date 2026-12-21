"""Simulate fprintd responses. Tests never change authentication settings."""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch, call
import login


class Replacement(unittest.TestCase):
    def run_series(self, calibrate, scans, snapshots=()):
        with patch.object(login, "fingers", return_value={"right-thumb"}), \
                patch.object(login, "device_property", return_value=31), \
                patch.object(login, "scan", side_effect=scans) as scan, \
                patch.object(login, "call", side_effect=snapshots), \
                patch.object(login, "emit") as output:
            result = login.series("reader", calibrate)
            return result, [c.args[0] for c in output.call_args_list], scan.call_count

    def test_calibration_persisted_progress(self):
        scans = ["verify-no-match", "verify-match", "verify-match"]
        snapshots = [(True,29,60,29,1), (True,29,61,29,1), (True,30,62,30,2)]
        self.assertEqual(self.run_series(True, scans, snapshots),
                         ("calibrated", ["progress 29 30","miss","similar","progress 30 30"], 3))
        self.assertEqual(login.capacity(11), 3)

    def test_paused_calibration(self):
        self.assertEqual(self.run_series(True, [], [(False,3,7,3,1)]), ("learning-off", [], 0))

    def test_debug_series(self):
        self.assertEqual(self.run_series(False, ["verify-match", "verify-no-match", "cancelled"]),
                         ("stopped", ["hit", "miss"], 3))
        self.assertEqual(self.run_series(False, ["verify-disconnected"]), ("system-error", [], 1))

    def setUp(self):
        state = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(login, "STATE", Path(state)))

    def simulate(self, results, lists, adding=False):
        with patch.object(login,"fingers",side_effect=lists), patch.object(
            login,"scan",side_effect=results), patch.object(login,"call") as command:
            answer = login.replace("device", adding=adding)
            return answer, command.call_args_list

    def test_abort(self):
        for status in ("enroll-duplicate","enroll-failed","enroll-disconnected"):
            result, commands = self.simulate([status],[{"right-middle-finger"}] * 2)
            self.assertFalse(commands)
            self.assertNotEqual(result,"replaced")

    def test_rollback(self):
        old = {"right-middle-finger"}
        for result in ("verify-no-match", "cancelled", login.GLib.Error("error")):
            answer, commands = self.simulate(["enroll-completed", result],
                                            [old, old | {"right-thumb"}, old, old])
            self.assertIn(answer, ("unverified", "cancelled"))
            self.assertEqual(commands, [call("device", "DeleteEnrolledFinger", "right-thumb")])

    def test_add(self):
        self.assertEqual(self.simulate(["enroll-completed", "verify-match"],
                                       [set(), {"right-thumb"}], True), ("added", []))
        self.assertEqual(self.simulate([], [{"left-thumb"}], True), ("changed", []))
        self.assertEqual(self.simulate([], [set()]), ("changed", []))

    def test_delete(self):
        for slots in (set(), {"right-thumb", "left-thumb"}):
            with patch.object(login, "fingers", return_value=slots), patch.object(login, "call") as command:
                self.assertEqual(login.delete_one("device"), "changed")
                command.assert_not_called()
        with patch.object(login, "fingers", side_effect=[{"left-thumb"}, set()]), patch.object(login, "call") as command:
            self.assertEqual(login.delete_one("device"), "deleted")
            command.assert_called_once_with("device", "DeleteEnrolledFinger", "left-thumb")

    def test_changed_during_verification(self):
        self.assertEqual(self.simulate(["enroll-completed","verify-match"],
                         [{"left-thumb"},{"left-index-finger","right-thumb"}]*2),("changed",[]))

    def test_interrupted(self):
        old, new = "left-thumb", "right-thumb"
        with self.assertRaises(login.GLib.Error):
            self.simulate(["enroll-completed", "verify-match"], [{old}, login.GLib.Error("lost")])
        self.assertEqual(login.pending_pair({old, new}), [old, new])
        with patch.object(login, "fingers", side_effect=[{old,new}, {old,new}, {new}]), \
                patch.object(login, "scan", return_value="verify-match") as scan, \
                patch.object(login, "call") as command:
            self.assertEqual(login.recover("device", True), "recovered")
            scan.assert_called_once_with("device", "Verify", new)
            command.assert_called_once_with("device", "DeleteEnrolledFinger", old)
        self.assertIsNone(login.load("replacement"))

    def test_keep_old(self):
        old, new = "left-thumb", "right-thumb"
        login.save("replacement", [old, new])
        with patch.object(login, "fingers", side_effect=[{old,new}, {old,new}, {old}]), \
                patch.object(login, "scan", return_value="verify-match") as scan, \
                patch.object(login, "call") as command:
            self.assertEqual(login.recover("device", False), "recovered")
            scan.assert_called_once_with("device", "Verify", old)
            command.assert_called_once_with("device", "DeleteEnrolledFinger", new)

    def test_recovery_refuses_ambiguous_or_unverified(self):
        pair = ["left-thumb", "right-thumb"]
        login.save("replacement", pair)
        for result in ("verify-no-match", "cancelled", "verify-match"):
            with patch.object(login, "fingers", side_effect=[set(pair), set()]), \
                    patch.object(login, "scan", return_value=result), patch.object(login, "call") as command:
                self.assertNotEqual(login.recover("dev", True), "recovered")
                command.assert_not_called()
        self.assertIsNone(login.pending_pair({"right-index-finger", "left-thumb"}))

    def test_statistics(self):
        with patch.object(login, "scan", side_effect=["verify-match","cancelled","verify-no-match"]), \
                patch.object(login.time, "monotonic", side_effect=[0,1,1,5,5,7]):
            for _ in range(3):
                login.check("dev")
        self.assertEqual(login.metrics(), [1, 2, 3000])
        self.assertEqual((login.STATE / "checks").stat().st_mode & 0o777, 0o600)
        login.save("checks", [-1, 0, "broken"])
        self.assertEqual(login.metrics(), [0, 0, 0])

    def test_unrelated_pair(self):
        pair = {"left-thumb", "right-thumb"}
        with patch.object(login, "fingers", return_value=pair), patch.object(login, "call") as command, \
                patch.object(login, "scan") as scan:
            for entry in (None, {}, ["left-thumb"], ["left-thumb", "right-index-finger"]):
                login.save("replacement", entry)
                self.assertEqual(login.recover("device", True), "changed")
            scan.assert_not_called()
            command.assert_not_called()

    def test_failed_marker_write_prevents_enrollment(self):
        with patch.object(login, "fingers", return_value={"left-thumb"}), \
                patch.object(login, "save", side_effect=OSError), patch.object(login, "scan") as scan:
            with self.assertRaises(OSError):
                login.replace("device")
            scan.assert_not_called()

    def test_one_slot(self):
        old = {"right-middle-finger"}
        self.assertEqual(self.simulate(["enroll-completed","verify-match"],
                         [old,old|{"right-thumb"},{"right-thumb"}]),
                         ("replaced",[call("device","DeleteEnrolledFinger","right-middle-finger")]))

    def test_full(self):
        self.assertEqual(self.simulate([], [set(login.SLOTS)]), ("full",[]))

    def test_disabled(self):
        with patch.object(login.subprocess,"check_output",return_value="local with-mdns4"):
            self.assertFalse(login.enabled())

    def test_missing_property_after_disconnect(self):
        with patch.object(login, "proxy") as proxy, patch.object(login, "call", return_value=("/dev",)):
            proxy.return_value.get_cached_property.return_value = None
            with self.assertRaises(ValueError):
                login.device()


if __name__ == "__main__":
    unittest.main()
