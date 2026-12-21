"""Fingerprint login and settings through the system service. No USB or template access."""
from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys
import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk
import login


TITLE = "Fedora Scanner"
PROMPT_UUID = "scanner-prompt@fedora-scanner.local"
CSS = """
.scanner-symbol {
  border-radius: 999px;
  color: var(--window-fg-color);
  background: alpha(currentColor, 0.065);
}
.scanner-symbol.ready {
  color: var(--accent-color);
  background: alpha(var(--accent-bg-color), 0.12);
}
.scanner-symbol.problem {
  color: var(--warning-color);
  background: alpha(currentColor, 0.10);
}
"""


def change_login(value):
    action = "enable-feature" if value else "disable-feature"
    return subprocess.run(
        ["/usr/bin/pkexec", "/usr/bin/authselect", action, "with-fingerprint", "-b"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        check=False,
    ).returncode


def read_status():
    try:
        enabled, count, stages, model = login.status()
    except GLib.Error:
        return login.enabled(), "Сканер недоступен", None, None
    status = "Нет отпечатка" if count == 0 else "Вход включён" if enabled else "Вход выключен"
    return enabled, status, count, model, login.capacity(stages)


def diagnostic_command(*args):
    try:
        return subprocess.check_output(args, timeout=3, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def diagnostics():
    usb = "Не обнаружен"
    for path in Path("/sys/bus/usb/devices").glob("*/idVendor"):
        try:
            if (path.read_text().strip() == "10a5" and
                    path.with_name("idProduct").read_text().strip() == "a921"):
                usb = "Подключён"
                break
        except OSError:
            usb = "Нет данных"
    service = diagnostic_command("systemctl", "show", "fprintd.service",
                                 "-p", "ActiveState", "--value")
    state = {"active": "Работает", "inactive": "Неактивна", "failed": "Ошибка"}.get(
        service, service or "Нет данных")
    version = diagnostic_command("rpm", "-q", "--qf", "%{VERSION}", "fprintd")
    if version and version != "1.94.5":
        version += " · проверьте совместимость с Lab"
    profile = diagnostic_command("authselect", "check")
    return usb, state, version or "Нет данных", "Исправен" if profile is not None else "Проверьте authselect"


RESULTS = {
    "calibrated": "Калибровка завершена",
    "stopped": "Сканирование остановлено",
    "learning-off": "Сначала включите дообучение",
    "added": "Отпечаток добавлен", "replaced": "Отпечаток заменён",
    "deleted": "Отпечаток удалён", "system-match": "Отпечаток распознан",
    "system-miss": "Отпечаток не распознан", "pause": "Дообучение выключено",
    "resume": "Дообучение включено", "reset": "Данные дообучения сброшены",
    "duplicate": "Этот палец уже записан", "cancelled": "Операция отменена",
    "unverified": "Проверка не пройдена. Новый отпечаток удалён",
    "changed": "Список отпечатков изменился. Проверьте записи в GNOME",
    "denied": "Нет разрешения на изменение", "enroll-error": "Запись не удалась",
    "full": "Все места заняты. Проверьте отпечатки в GNOME",
    "not-recovered": "Проверка не пройдена. Обе записи сохранены",
    "recovered": "Оставлен проверенный отпечаток",
}


class Settings(Adw.PreferencesPage):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.syncing = False
        self.manage = Adw.PreferencesGroup()
        self.tools = Gtk.Box(spacing=10, homogeneous=True, margin_top=14)
        self.calibrate = Gtk.Button(label="Калибровка", css_classes=["suggested-action"])
        self.test = Gtk.Button(label="Тест сканера")
        for button, command in ((self.calibrate, "calibrate"), (self.test, "test")):
            button.connect("clicked", lambda _, cmd=command: owner.request(cmd))
            self.tools.append(button)
        self.manage.add(self.tools)
        smart = Adw.PreferencesGroup()
        details = Adw.PreferencesGroup()
        for group in (self.manage, smart, details):
            self.add(group)

        def action(group, title, command, icon):
            row = Adw.ActionRow(title=title, activatable=True)
            row.add_prefix(Gtk.Image(icon_name=icon))
            row.connect("activated", lambda *_: owner.request(command))
            group.add(row)
            return row

        self.record = action(self.manage, "Заменить отпечаток", "replace", "view-refresh-symbolic")
        self.enroll = action(self.manage, "Добавить отпечаток", "add", "list-add-symbolic")
        self.delete = action(self.manage, "Удалить отпечаток", "delete", "user-trash-symbolic")
        self.delete.add_css_class("error")
        self.keep_old = action(self.manage, "Оставить прежний палец", "keep-old", "edit-undo-symbolic")
        self.keep_new = action(self.manage, "Оставить новый палец", "keep-new", "object-select-symbolic")
        self.learn = Adw.SwitchRow(title="Дообучение")
        self.learn.add_prefix(Gtk.Image(icon_name="starred-symbolic"))
        self.learn.connect("notify::active", self.toggle_learning)
        smart.add(self.learn)
        self.reset = action(smart, "Сбросить дообучение", "reset", "edit-undo-symbolic")
        self.stats = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER,
                               css_classes=["caption"])
        self.diagnostic = Adw.ExpanderRow(title="Диагностика")
        self.diagnostic.add_prefix(Gtk.Image(icon_name="dialog-information-symbolic"))
        self.diagnostic.connect("notify::expanded", self.expand_diagnostics, smart)
        details.add(self.diagnostic)
        self.rows = []
        for title in ("USB · FPC A921", "Служба fprintd", "Версия fprintd", "Профиль входа",
                      "Совпадения", "Среднее время с ожиданием"):
            row = Adw.ActionRow(title=title)
            label = Gtk.Label(label="…", wrap=True, max_width_chars=16,
                              xalign=1, css_classes=["dim-label"])
            row.add_suffix(label)
            self.rows.append(label)
            self.diagnostic.add_row(row)
        self.refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Обновить",
                                  valign=Gtk.Align.CENTER, css_classes=["flat"], visible=False)
        self.refresh.connect("clicked", lambda *_: owner.update())
        self.diagnostic.add_suffix(self.refresh)
        self.prompt = Adw.ActionRow(title="Compact prompt", subtitle="GNOME Shell · Polkit")
        self.test_prompt = Gtk.Button(label="Test prompt", valign=Gtk.Align.CENTER)
        self.test_prompt.connect("clicked", self.show_prompt)
        self.prompt.add_suffix(self.test_prompt)
        self.diagnostic.add_row(self.prompt)
        self.setup_prompt_switch()
        self.stats.set_margin_top(12)
        details.add(self.stats)
        self.render(None, None)

    def setup_prompt_switch(self):
        extension = Path(GLib.get_user_data_dir()) / "gnome-shell/extensions" / PROMPT_UUID
        schemas = Gio.SettingsSchemaSource.get_default()
        if not (extension / "extension.js").is_file() or not schemas.lookup("org.gnome.shell", True):
            return
        shell = Gio.Settings.new("org.gnome.shell")
        toggle = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.prompt.add_suffix(toggle)

        syncing = False

        def sync(*_):
            nonlocal syncing
            enabled = PROMPT_UUID in shell.get_strv("enabled-extensions")
            disabled = PROMPT_UUID in shell.get_strv("disabled-extensions")
            syncing = True
            toggle.set_active(enabled and not disabled)
            syncing = False
            toggle.set_sensitive(not shell.get_boolean("disable-user-extensions"))

        def change(switch, *_):
            if syncing:
                return
            desired = switch.get_active()
            for key, include in (("disabled-extensions", not desired), ("enabled-extensions", desired)):
                items = [item for item in shell.get_strv(key) if item != PROMPT_UUID]
                if include:
                    items.append(PROMPT_UUID)
                shell.set_strv(key, items)
            sync()

        sync()
        shell.connect("changed", sync)
        toggle.connect("notify::active", change)

    def show_prompt(self, button):
        try:
            # Identify the calling process by PID, start time and UID, even if
            # the process name (field 2) contains spaces or parentheses.
            started = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
            proc = Gio.Subprocess.new(
                ["/usr/bin/pkcheck", "--action-id", "org.freedesktop.policykit.exec",
                 "--process", f"{os.getpid()},{started},{os.getuid()}", "--allow-user-interaction"],
                Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE)
        except (GLib.Error, OSError, IndexError):
            self.owner.notify_result("denied")
            return
        button.set_sensitive(False)

        def finished(process, result):
            process.wait_finish(result)
            button.set_sensitive(True)
            if not self.owner.closed and not process.get_successful():
                self.owner.overlay.add_toast(Adw.Toast(title="Authorization cancelled or unavailable"))

        proc.wait_async(None, finished)

    def expand_diagnostics(self, row, _, smart):
        expanded = row.get_expanded()
        self.refresh.set_visible(expanded)
        self.manage.set_visible(not expanded)
        smart.set_visible(not expanded)
        self.stats.set_visible(not expanded and self.learn.get_sensitive())
        self.scroll_to_top()
        if expanded:
            self.owner.schedule()

    def show_diagnostics(self, report):
        hits, total, ms = login.metrics()
        rate = f"{hits} из {total} · {hits / total:.0%}" if total else "Пока нет"
        duration = f"{ms / total / 1000:.2f} с" if total else "—"
        for row, value in zip(self.rows, (*report, rate, duration)):
            row.set_label(value)

    def toggle_learning(self, row, *_):
        if not self.syncing:
            self.owner.request("resume" if row.get_active() else "pause")

    def render(self, count, model, limit=3):
        recovery = count == 2 and model == "recovery"
        self.manage.set_description("Замена прервана. Выберите палец для проверки."
                                    if recovery else enrollment_notice(count))
        self.keep_old.set_visible(recovery)
        self.keep_new.set_visible(recovery)
        self.enroll.set_visible(count == 0)
        for row in (self.record, self.delete):
            row.set_visible(count == 1)
        available = count == 1 and isinstance(model, tuple) and len(model) == 5
        active, samples, successes, updates, last = model if available else (False, 0, 0, 0, 0)
        self.tools.set_visible(count == 1)
        self.calibrate.set_sensitive(active)
        self.calibrate.set_tooltip_text(f"Сохранено образцов: {samples} из {limit}" if active
                                        else "Включите дообучение")
        self.learn.set_sensitive(available)
        if available:
            subtitle = "Сохранять образцы после успешных проверок"
        elif count == 0:
            subtitle = "Сначала добавьте отпечаток"
        elif count is not None and count > 1:
            subtitle = "Доступно только для одного отпечатка"
        else:
            subtitle = "Служба дообучения недоступна"
        self.learn.set_subtitle(subtitle)
        self.syncing = True
        self.learn.set_active(active)
        self.syncing = False
        self.reset.set_visible(available)
        self.reset.set_subtitle(f"Дополнительные образцы · {samples} из {limit}")
        self.reset.set_sensitive(bool(samples or successes or updates))
        try:
            date = datetime.fromtimestamp(last).strftime("%d.%m.%Y в %H:%M") if last else "Ещё не было"
        except (ValueError, OverflowError, OSError):
            date = "—"
        self.stats.set_visible(available and not self.diagnostic.get_expanded())
        self.stats.set_label(f"Успешных проверок при дообучении — {successes}\n"
                             f"Последнее дообучение — {date}")
        device = "FPC A921 · " if count is not None else ""
        self.diagnostic.set_subtitle(f"{device}{TITLE} 0.4.0")


def enrollment_notice(count):
    if count is None:
        return "Не удалось получить список отпечатков"
    if count > 1:
        return "Несколько записей. Проверьте их в GNOME → Система → Пользователи"
    return None


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=TITLE, default_width=460, default_height=532,
                         width_request=320, height_request=300)
        self.value = None
        self.count = None
        self.pending = False
        self.syncing = False
        self.query = 0
        self.refresh_id = 0
        self.resume_retries = 2
        self.closed = False
        layout = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.stack = Adw.ViewStack(enable_transitions=True)
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)
        self.spinner = Gtk.Spinner(opacity=0, can_target=False)
        header.pack_start(self.spinner)
        compact = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 430sp"))
        compact.add_setter(switcher, "policy", Adw.ViewSwitcherPolicy.NARROW)
        self.add_breakpoint(compact)
        header.add_css_class("flat")
        layout.add_top_bar(header)
        layout.set_content(self.stack)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER,
                      margin_start=20, margin_end=20, margin_top=16, margin_bottom=24)
        home = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                  child=Adw.Clamp(child=box, maximum_size=500))
        self.settings = Settings(self)
        self.stack.add_titled_with_icon(home, "login", "Вход", "auth-fingerprint-symbolic")
        self.stack.add_titled_with_icon(self.settings, "settings", "Настройки", "emblem-system-symbolic")
        self.stack.connect("notify::visible-child", self.schedule)
        self.symbol = Gtk.Image(icon_name="auth-fingerprint-symbolic",
                                halign=Gtk.Align.CENTER, pixel_size=53,
                                width_request=100, height_request=100,
                                css_classes=["scanner-symbol"])
        box.append(self.symbol)
        self.status = Gtk.Label(label="Проверка…", margin_top=14,
                                css_classes=["title-1"], wrap=True,
                                justify=Gtk.Justification.CENTER, max_width_chars=24)
        box.append(self.status)
        self.detail = Gtk.Label(margin_top=5, margin_bottom=24, wrap=True,
                                justify=Gtk.Justification.CENTER, css_classes=["dim-label"])
        box.append(self.detail)
        group = Adw.PreferencesGroup()
        self.login_row = Adw.ActionRow(title="Вход по отпечатку", subtitle="Для всех пользователей")
        self.toggle = Gtk.Switch(valign=Gtk.Align.CENTER, sensitive=False)
        self.login_row.add_suffix(self.toggle)
        self.login_row.set_activatable_widget(self.toggle)
        group.add(self.login_row)
        self.suggestion = Adw.ActionRow(title="Пройти калибровку", visible=False, activatable=True)
        self.suggestion.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        self.suggestion.connect("activated", lambda *_: self.request("calibrate"))
        group.add(self.suggestion)
        box.append(group)
        self.primary = Gtk.Button(margin_top=20, visible=False, halign=Gtk.Align.CENTER,
                                  css_classes=["suggested-action", "pill"])
        self.primary.connect("clicked", self.primary_action)
        box.append(self.primary)
        self.overlay = Adw.ToastOverlay(child=layout)
        self.set_content(self.overlay)
        self.toggle.connect("state-set", self.set_requested)
        self.connect("close-request", self.close_request)
        self.connect("notify::is-active", self.on_focus)
        self.monitor = Gio.File.new_for_path("/etc/authselect").monitor_directory(
            Gio.FileMonitorFlags.NONE, None)
        self.monitor.connect("changed", self.schedule)
        self.sleep_watch = None
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            self.sleep_watch = self.bus.signal_subscribe(
                "org.freedesktop.login1", "org.freedesktop.login1.Manager", "PrepareForSleep",
                "/org/freedesktop/login1", None, Gio.DBusSignalFlags.NONE, self.on_sleep)
        except GLib.Error:
            pass
        self.update()

    def on_sleep(self, bus, sender, path, interface, signal, params, *_):
        if not params.unpack()[0]:
            self.resume_retries = 2
            self.schedule()

    def primary_action(self, *_):
        if self.count == 2:
            self.settings.diagnostic.set_expanded(False)
            self.stack.set_visible_child_name("settings")
        elif self.count is None:
            self.status.set_label("Проверка…")
            self.primary.set_sensitive(False)
            self.update()
        elif self.count in (0, 1):
            self.request("check" if self.count else "add")

    def request(self, command):
        if self.pending:
            return
        confirmations = {
            "keep-old": ("Оставить прежний палец?", "После проверки прежнего пальца новая запись будет удалена.", "Проверить"),
            "keep-new": ("Оставить новый палец?", "После проверки нового пальца прежняя запись будет удалена.", "Проверить"),
            "replace": ("Заменить отпечаток?", "Приложите другой палец несколько раз, затем ещё раз для проверки. Старый отпечаток удалится только после успешной проверки.", "Заменить"),
            "delete": ("Удалить отпечаток?", "Для входа понадобится пароль. Данные дообучения этого пальца тоже станут недоступны.", "Удалить"),
            "reset": ("Сбросить дообучение?", "Дополнительные образцы и статистика будут удалены. Исходный отпечаток сохранится.", "Сбросить"),
        }
        if command not in confirmations:
            self.start(command)
            return
        heading, body, accept = confirmations[command]
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("cancel", "Отмена")
        dialog.add_response("ok", accept)
        dialog.set_close_response("cancel")
        dialog.set_default_response("cancel")
        if command != "replace":
            dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _, choice: self.start(command) if choice == "ok" else None)
        dialog.present(self)

    def start(self, command):
        if self.pending or self.closed:
            return
        try:
            self.proc = subprocess.Popen(
                [sys.executable, "-Es", str(Path(__file__).with_name("login.py")),
                 command, "--interactive"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                text=True)
        except OSError:
            self.notify_result("system-error")
            self.update()
            return
        self.pending = True
        self.query += 1
        self.set_controls(False)
        self.progress = None
        self.command = command
        self.total = 10
        if command in ("calibrate", "test"):
            self.open_series(command)
        elif command in ("add", "replace", "check", "keep-old", "keep-new"):
            self.progress = Adw.AlertDialog(heading="Подготовка сканера", body="Дождитесь приглашения")
            self.progress.add_response("cancel", "Отмена")
            self.progress.set_close_response("cancel")
            self.progress.connect("response", self.cancel_scan)
            self.progress.present(self)
        threading.Thread(target=self.process_events, args=(self.proc,), daemon=True).start()

    def open_series(self, command):
        test = command == "test"
        self.ready = False
        dialog = Adw.AlertDialog(heading="Тест сканера" if test else "Калибровка",
                                 body="Прикладывайте палец и поднимайте его после каждого касания." if test else
                                 "После каждого касания поднимайте палец и немного меняйте угол.")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.counter = Gtk.Label(css_classes=["title-2"])
        self.feedback = Gtk.Label(label="Подготовка сканера…", wrap=True,
                                  justify=Gtk.Justification.CENTER)
        box.append(self.counter)
        self.bar = Gtk.ProgressBar(visible=not test)
        box.append(self.bar)
        box.append(self.feedback)
        if test:
            reset = Gtk.Button(label="Сбросить счётчик", halign=Gtk.Align.CENTER)
            reset.connect("clicked", self.reset_series)
            box.append(reset)
            self.reset_series()
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Завершить")
        dialog.set_close_response("cancel")
        dialog.connect("response", self.cancel_scan)
        self.progress = dialog
        dialog.present(self)

    def reset_series(self, *_):
        self.hits = self.attempts = 0
        self.counter.set_label("0 из 0")
        self.feedback.set_label("Приложите палец")
        self.feedback.set_css_classes([])

    def series_hint(self, event):
        if event == "check-touch":
            return
        self.feedback.set_css_classes([])
        if event.startswith("progress "):
            _, n, limit = event.split()
            self.counter.set_label(f"{n} из {limit} образцов")
            self.bar.set_fraction(int(n) / int(limit))
            self.feedback.set_label("Образец сохранён" if self.ready else "Приложите записанный палец")
            self.ready = True
        elif event in ("hit", "miss"):
            hit = event == "hit"
            if self.command == "test":
                self.attempts += 1
                self.hits += int(hit)
                self.counter.set_label(f"{self.hits} из {self.attempts} · {self.hits/self.attempts:.0%}")
            self.feedback.set_label("Распознан" if hit else "Нет совпадения")
            self.feedback.set_css_classes(["success" if hit else "error"])
        elif event == "similar":
            self.feedback.set_label("Палец распознан. Измените угол, чтобы добавить новый образец.")
        elif event == "retry":
            self.feedback.set_label("Не удалось считать. Поднимите палец и повторите.")

    def cancel_scan(self, dialog, *_):
        if self.progress is dialog:
            self.progress = None
            self.proc.stdin.close()

    def process_events(self, proc):
        last = "system-error"
        with proc.stdout:
            for line in proc.stdout:
                last = line.strip()
                GLib.idle_add(self.hint, last)
        code = proc.wait()
        GLib.idle_add(self.finish, last if code == 0 else "system-error")

    def hint(self, event):
        dialog = self.progress
        if event == "stats-error":
            self.overlay.add_toast(Adw.Toast(title="Статистику сохранить не удалось"))
        if not dialog:
            return
        if self.command in ("calibrate", "test"):
            self.series_hint(event)
            return
        if event.startswith("total "):
            self.total = int(event.split()[1])
        elif event == "touch":
            dialog.set_heading("Приложите палец")
            dialog.set_body("Коснитесь центра сканера подушечкой пальца и поднимите его.")
        elif event.startswith("stage "):
            step = int(event.split()[1])
            dialog.set_heading(f"Касание {min(step, self.total)} из {self.total}")
            dialog.set_body("Поднимите палец и приложите снова, немного меняя угол.")
        elif event == "retry":
            dialog.set_body("Не удалось считать. Поднимите палец и плотнее приложите его к центру.")
        elif event == "check-touch":
            dialog.set_heading("Проверка отпечатка")
            if self.command in ("keep-old", "keep-new"):
                dialog.set_body("Приложите прежний палец." if self.command == "keep-old"
                                else "Приложите новый палец.")
                return
            dialog.set_body("Приложите зарегистрированный палец к центру сканера."
                            if self.command == "check" else "Поднимите и снова приложите тот же палец.")

    def notify_result(self, result):
        message = RESULTS.get(result, "Ошибка сканера. Проверьте состояние отпечатка")
        self.overlay.add_toast(Adw.Toast(title=message))

    def finish(self, result):
        self.proc.stdin.close()
        dialog, self.progress = self.progress, None
        if dialog:
            dialog.force_close()
        self.notify_result(result)
        self.refresh_status()

    def set_controls(self, enabled):
        self.spinner.set_opacity(0 if enabled else 1)
        self.spinner.set_spinning(not enabled)
        self.primary.set_sensitive(enabled)
        self.suggestion.set_sensitive(enabled)
        self.toggle.set_sensitive(enabled and self.value is not None)
        self.settings.set_sensitive(enabled)

    def close_request(self, *_):
        if self.pending:
            return True
        self.closed = True
        self.monitor.cancel()
        if self.sleep_watch:
            self.bus.signal_unsubscribe(self.sleep_watch)
        if self.refresh_id:
            GLib.source_remove(self.refresh_id)
        return False

    def on_focus(self, *_):
        if self.is_active():
            self.schedule()

    def schedule(self, *_, delay=250):
        if not self.closed and not self.pending and not self.refresh_id:
            self.refresh_id = GLib.timeout_add(delay, self.scheduled_update)

    def scheduled_update(self):
        self.refresh_id = 0
        self.update()
        return GLib.SOURCE_REMOVE

    def set_requested(self, switch, desired):
        if self.syncing:
            return False
        if not self.pending and self.value is not None and desired != self.value:
            self.update(desired)
        return True

    def update(self, desired=None):
        if self.closed or self.pending:
            return
        if desired is not None:
            self.pending = True
            self.set_controls(False)
            self.status.set_label("Применение…")
        self.refresh_status(desired)

    def refresh_status(self, desired=None):
        if self.refresh_id:
            GLib.source_remove(self.refresh_id)
            self.refresh_id = 0
        self.query += 1
        expanded = self.settings.diagnostic.get_expanded()
        threading.Thread(target=self.worker, args=(self.query, desired, expanded), daemon=True).start()

    def worker(self, query, desired, expanded):
        code = 0
        if desired is not None:
            try:
                code = change_login(desired)
            except OSError:
                code = 1
        try:
            snapshot = read_status()
        except (OSError, ValueError, subprocess.SubprocessError, GLib.Error):
            snapshot = None, "Статус недоступен", None, None
        GLib.idle_add(self.apply, query, desired, code, *snapshot)
        if expanded:
            GLib.idle_add(self.report, query, diagnostics())

    def report(self, query, values):
        if not self.closed and query == self.query:
            self.settings.show_diagnostics(values)

    def apply(self, query, desired, code, value, status, count=None, model=None, limit=3):
        if self.closed or query != self.query:
            return False
        self.pending = False
        self.syncing = True
        self.count = count
        self.value = value
        if value is not None:
            self.toggle.set_active(value)
            self.toggle.set_state(value)
        self.login_row.set_visible(value is not None)
        self.set_controls(True)
        recovery = count == 2 and model == "recovery"
        self.primary.set_visible(recovery or count in (None, 0, 1))
        self.primary.set_label({None: "Повторить", 0: "Добавить отпечаток"}.get(count, "Проверить отпечаток"))
        self.settings.render(count, model, limit)
        suggest = count == 1 and self.settings.calibrate.get_sensitive() and model[1] < limit
        self.suggestion.set_visible(suggest)
        if suggest:
            self.suggestion.set_subtitle(f"Сохранено образцов · {model[1]} из {limit}")
        self.syncing = False
        self.status.set_label(status)
        self.detail.set_label(enrollment_notice(count) or (
            "FPC A921 · Отпечаток записан" if count else "Добавьте отпечаток для входа в Fedora"))
        self.symbol.set_css_classes(["scanner-symbol",
            "problem" if count is None else "ready" if value and count else "idle"])
        if recovery:
            self.primary.set_label("Завершить замену")
            self.status.set_label("Замена прервана")
            self.detail.set_label("Сохранены два отпечатка")
            self.symbol.set_css_classes(["scanner-symbol", "problem"])
        if count is not None:
            self.resume_retries = 0
        elif self.resume_retries:
            self.resume_retries -= 1
            self.schedule(delay=2000)
        if desired is not None and value != desired:
            message = "Изменение отменено" if code == 126 else "Не удалось подтвердить изменение"
            self.overlay.add_toast(Adw.Toast(title=message))
        return False


def activate(app):
    window = app.get_active_window()
    if not window:
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        window = Window(app)
        Gtk.StyleContext.add_provider_for_display(window.get_display(), provider,
                                                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    window.present()


if __name__ == "__main__":
    GLib.set_application_name(TITLE)
    app = Adw.Application(application_id="io.github.fedora_scanner.Lab")
    app.connect("activate", activate)
    app.run(sys.argv)
