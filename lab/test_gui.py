"""Exercise the Adwaita window without changing the authentication service."""
import time
import subprocess
import sys
import unittest
from unittest.mock import patch
import gui


class SimpleWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = gui.Adw.Application(application_id="io.github.fedora_scanner.Test")
        cls.app.register()

    def setUp(self):
        self.live = True
        self.cancel_change = False
        self.writes = []
        self.enterContext(patch.object(gui, "read_status", self.read))
        self.enterContext(patch.object(gui, "change_login", self.write))
        self.window = gui.Window(self.app)
        self.addCleanup(self.dispose_window)
        self.wait()

    def dispose_window(self):
        if not self.window.closed:
            self.window.close_request()
        self.window.destroy()

    def read(self):
        return self.live, "Вход включён" if self.live else "Вход выключен", 1, (True, 2, 6, 2, 1797878014)

    def write(self, desired):
        self.writes.append(desired)
        if self.cancel_change:
            return 126
        self.live = desired
        return 0

    def wait(self):
        ctx = gui.GLib.MainContext.default()
        deadline = time.monotonic() + 2
        while self.window.value is None or self.window.pending:
            self.assertLess(time.monotonic(), deadline)
            ctx.iteration(False)
            time.sleep(.005)

    def test_same_window(self):
        w = self.window
        w.present()
        windows = set(gui.Gtk.Window.list_toplevels())
        self.assertEqual(w.stack.get_visible_child_name(), "login")
        for page in ("settings", "login", "settings"):
            w.stack.set_visible_child_name(page)
            self.assertEqual(w.stack.get_visible_child_name(), page)
            self.assertIs(w.settings.get_root(), w)
            self.assertEqual(self.app.get_windows(), [w])
            self.assertEqual(set(gui.Gtk.Window.list_toplevels()), windows)
            self.assertIsNone(w.get_visible_dialog())
        self.assertEqual(self.writes, [])

    def test_settings(self):
        w = self.window
        s = w.settings
        with patch.object(w, "request") as request:
            w.apply(w.query, None, 0, False, "Нет отпечатка", 0, None)
            self.assertTrue(w.primary.get_visible() and s.enroll.get_visible())
            self.assertFalse(s.learn.get_sensitive())
            self.assertFalse(s.record.get_visible() or s.delete.get_visible())
            w.apply(w.query, None, 0, *self.read())
            self.assertFalse(s.enroll.get_visible())
            self.assertTrue(s.record.get_visible() and s.delete.get_visible())
            self.assertTrue(s.learn.get_active())
            self.assertIn("2 из 3", s.reset.get_subtitle())
            self.assertIn("6", s.stats.get_label())
            request.assert_not_called()
            s.learn.set_active(False)
            request.assert_called_once_with("pause")

    def test_calibration_suggestion(self):
        w = self.window
        for enabled, count, visible in [(True,3,True), (False,3,False), (True,30,False)]:
            w.apply(w.query, None, 0, True, "Вход включён", 1, (enabled,count,1,1,0), 30)
            self.assertEqual(w.suggestion.get_visible(), visible)
            self.assertEqual(w.settings.calibrate.get_sensitive(), enabled)
        with patch.object(w, "request") as request:
            w.settings.calibrate.emit("clicked")
            request.assert_called_with("calibrate")
            w.settings.test.emit("clicked")
            request.assert_called_with("test")

    def test_session_reset(self):
        w = self.window
        w.present()
        w.command = "test"
        w.open_series("test")
        for event in ("hit","miss","retry","hit"):
            w.hint(event)
        self.assertIn("2 из 3", w.counter.get_label())
        w.reset_series()
        self.assertEqual(w.counter.get_label(), "0 из 0")
        dialog, w.progress = w.progress, None
        dialog.force_close()

    def test_recovery_page(self):
        w = self.window
        w.apply(w.query, None, 0, True, "Вход включён", 2, "recovery")
        w.primary.emit("clicked")
        self.assertEqual(w.stack.get_visible_child_name(), "settings")
        self.assertTrue(w.settings.keep_old.get_visible())
        self.assertTrue(w.settings.keep_new.get_visible())
        self.assertFalse(w.settings.delete.get_visible())

    def test_resume(self):
        w = self.window
        with patch.object(w, "schedule") as schedule:
            for sleeping in (True, False):
                w.on_sleep(None,None,None,None,None,gui.GLib.Variant("(b)", (sleeping,)))
            schedule.assert_called_once()
        w.apply(w.query, None, 0, True, "Сканер недоступен")
        self.assertNotEqual(w.refresh_id, 0)
        self.assertEqual(w.resume_retries, 1)
        w.update()
        self.assertEqual(w.refresh_id, 0)

    def test_cold_start_retries_are_bounded(self):
        w = self.window
        w.resume_retries = 2
        with patch.object(w, "schedule") as schedule:
            for _ in range(4):
                w.apply(w.query, None, 0, True, "Сканер недоступен")
            self.assertEqual(schedule.call_count, 2)
            self.assertEqual(w.primary.get_label(), "Повторить")
            w.apply(w.query, None, 0, *self.read())
            self.assertEqual(w.primary.get_label(), "Проверить отпечаток")
            self.assertEqual(self.writes, [])

    def test_diagnostics(self):
        w = self.window
        w.settings.diagnostic.set_expanded(True)
        self.assertFalse(w.settings.manage.get_visible())
        self.assertTrue(w.settings.refresh.get_visible())
        w.settings.diagnostic.set_expanded(False)
        self.assertTrue(w.settings.manage.get_visible())
        with patch.object(gui, "diagnostic_command", side_effect=["active", "2.0", "OK"]), \
                patch.object(gui.login, "metrics", return_value=[3,4,5000]):
            w.report(w.query, gui.diagnostics())
        rows = w.settings.rows
        self.assertIn("совместимость", rows[2].get_label())
        self.assertIn("75%", rows[4].get_label())
        self.assertIn("1.25", rows[5].get_label())

    def test_primary_action(self):
        w = self.window
        with patch.object(w, "request") as request:
            w.primary.emit("clicked")
            request.assert_called_once_with("check")
            request.reset_mock()
            w.apply(w.query, None, 0, False, "Нет отпечатка", 0)
            w.primary.emit("clicked")
            request.assert_called_once_with("add")
            request.reset_mock()
            w.apply(w.query, None, 0, True, "Вход включён", 2)
            self.assertFalse(w.primary.get_visible())
            self.assertFalse(any(row.get_visible() for row in (
                w.settings.record, w.settings.enroll, w.settings.delete)))
            self.assertIn("GNOME", w.detail.get_label())
            request.assert_not_called()

    def test_unavailable_learning_does_not_hide_enrollment(self):
        w = self.window
        w.apply(w.query, None, 0, True, "Вход включён", 1, "unavailable")
        self.assertTrue(w.settings.record.get_visible())
        self.assertFalse(w.settings.learn.get_sensitive())
        self.assertFalse(w.settings.reset.get_visible())
        self.assertFalse(w.settings.stats.get_visible())

    def test_bad_cache_date(self):
        w = self.window
        w.apply(w.query, None, 0, True, "Вход включён", 1, (True, 1, 1, 1, 2**64 - 1))
        self.assertTrue(w.settings.reset.get_sensitive())
        self.assertTrue(w.toggle.get_sensitive())

    def test_confirmations(self):
        w = self.window
        w.present()
        w.stack.set_visible_child_name("settings")
        with patch.object(w, "start") as start:
            for name in ("replace", "delete", "reset", "keep-new", "keep-old"):
                w.request(name)
                dialog = w.get_visible_dialog()
                self.assertEqual(dialog.get_default_response(), "cancel")
                self.assertEqual(dialog.get_close_response(), "cancel")
                dialog.force_close()
            start.assert_not_called()

    def test_scan_dialog(self):
        w = self.window
        w.present()
        w.stack.set_visible_child_name("settings")
        fake = subprocess.Popen([sys.executable, "-c", "print('system-match')"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        with patch.object(gui.subprocess, "Popen", return_value=fake):
            w.start("check")
            self.assertTrue(w.spinner.get_spinning())
            self.assertFalse(w.settings.get_sensitive())
            self.assertFalse(w.primary.get_sensitive())
            self.assertTrue(w.close_request())
            w.hint("total 10")
            w.hint("stage 3")
            self.assertIn("3 из 10", w.progress.get_heading())
            w.hint("check-touch")
            self.assertEqual(w.progress.get_heading(), "Проверка отпечатка")
            self.wait()
            self.assertIsNone(w.progress)
            self.assertFalse(w.spinner.get_spinning())
            self.assertTrue(w.settings.get_sensitive())
            self.assertTrue(w.primary.get_sensitive())
            self.assertEqual(w.stack.get_visible_child_name(), "settings")

    def test_denied_learning_change(self):
        w = self.window
        w.stack.set_visible_child_name("settings")
        fake = subprocess.Popen([sys.executable, "-c", "print('denied')"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        with patch.object(gui.subprocess, "Popen", return_value=fake) as run:
            w.settings.learn.set_active(False)
            self.assertTrue(w.pending)
            self.assertFalse(w.settings.get_sensitive())
            self.wait()
            run.assert_called_once()
            self.assertIn("pause", run.call_args.args[0])
            self.assertTrue(w.settings.learn.get_active())
            self.assertTrue(w.settings.get_sensitive())

    def test_scheduled_refresh_does_not_override_action(self):
        w = self.window
        w.schedule()
        self.assertNotEqual(w.refresh_id, 0)
        w.update(False)
        self.assertEqual(w.refresh_id, 0)
        self.wait()
        self.assertFalse(w.toggle.get_active())
        self.assertEqual(self.writes, [False])

    def test_round_trip(self):
        w = self.window
        self.assertEqual(self.writes, [])
        for target in [False, True]:
            w.toggle.set_active(target)
            self.wait()
            self.assertEqual(w.toggle.get_active(), target)
            self.assertEqual(w.toggle.get_state(), target)
            self.assertEqual(w.status.get_label(), self.read()[1])
        self.assertEqual(self.writes, [False, True])

    def test_cancel(self):
        self.cancel_change = True
        w = self.window
        w.toggle.set_active(False)
        self.wait()
        self.assertEqual(self.writes, [False])
        self.assertTrue(w.toggle.get_active())
        self.assertTrue(w.toggle.get_state())
        self.assertTrue(w.toggle.get_sensitive())

    def test_stale_and_unavailable(self):
        w = self.window
        w.apply(w.query - 1, None, 0, False, "Выключено")
        self.assertTrue(w.toggle.get_active())
        w.apply(w.query, None, 0, None, "Статус недоступен")
        self.assertFalse(w.toggle.get_sensitive())
        self.assertFalse(w.login_row.get_visible())
        self.assertEqual(w.primary.get_label(), "Повторить")
        w.primary.emit("clicked")
        self.wait()
        self.assertTrue(w.toggle.get_sensitive())
        self.assertTrue(w.login_row.get_visible())
        self.assertEqual(self.writes, [])


if __name__ == "__main__":
    unittest.main()
