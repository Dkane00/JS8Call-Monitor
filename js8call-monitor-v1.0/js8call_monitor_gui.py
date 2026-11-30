#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
JS8Call Monitor GUI - PyQt5 control panel

The monitor (js8call_monitor.py) runs as its own background process.
This window only starts it, stops it and shows what it is doing, so the
window can be closed (or reopened) at any time without affecting the monitor.

How the two talk to each other (all files live in this folder):
  js8call_monitor.pid          PID of the running monitor (written by the monitor)
  js8call_monitor.status.json  live status, rewritten every ~2 s by the monitor
  monitor-console.log          everything the monitor prints (shown in Activity)
"""

import sys
import os
import json
import time
import signal
import subprocess
import configparser

from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                             QHBoxLayout, QLabel, QPushButton, QDialog,
                             QFrame, QPlainTextEdit, QMessageBox, QSizePolicy,
                             QStyleFactory)
from PyQt5.QtCore import QTimer, Qt, QUrl
from PyQt5.QtGui import QIcon, QFont, QDesktopServices, QTextCursor

from settings import SettingsDialog

APP_DIR = os.path.dirname(os.path.abspath(__file__))
MONITOR_SCRIPT = os.path.join(APP_DIR, "js8call_monitor.py")
PID_FILE = os.path.join(APP_DIR, "js8call_monitor.pid")
STATUS_FILE = os.path.join(APP_DIR, "js8call_monitor.status.json")
CONSOLE_LOG = os.path.join(APP_DIR, "monitor-console.log")
ICON_FILE = os.path.join(APP_DIR, "JS8Call-Monitor-icon.png")

# Colours (matches the dark/flat-red JS8Call theme)
BG = "#1a1a1a"
PANEL = "#242424"
BORDER = "#333333"
TEXT = "#dcdcdc"
MUTED = "#8a8a8a"
ACCENT = "#c62828"
GREEN = "#2ecc71"
AMBER = "#f39c12"
RED = "#e74c3c"
GREY = "#555555"

STYLE = f"""
QMainWindow, QDialog, QWidget {{
    background-color: {BG};
    color: {TEXT};
    font-size: 10pt;
}}
QFrame#card {{
    background-color: {PANEL};
    border: 1px solid {BORDER};
    border-radius: 8px;
}}
QFrame#card QLabel, QWidget#row {{ background: transparent; }}
QLabel#cardTitle {{
    color: {MUTED};
    font-size: 9pt;
    font-weight: bold;
    letter-spacing: 1px;
}}
QLabel#muted {{ color: {MUTED}; }}
QLabel#bigTitle {{ font-size: 16pt; font-weight: bold; }}
QPushButton {{
    background-color: #2d2d2d;
    color: {TEXT};
    border: 1px solid #3d3d3d;
    border-radius: 4px;
    padding: 7px 16px;
}}
QPushButton:hover {{ background-color: #3d3d3d; border-color: {ACCENT}; }}
QPushButton:pressed {{ background-color: {ACCENT}; color: white; }}
QPushButton:disabled {{ color: #666666; border-color: #2d2d2d; }}
QPushButton#primaryButton {{
    background-color: {ACCENT}; color: white; border-color: #b71c1c; font-weight: bold;
}}
QPushButton#primaryButton:hover {{ background-color: #d32f2f; }}
QPushButton#startButton {{
    background-color: #1e7e46; color: white; border-color: #176338;
    font-weight: bold; font-size: 11pt; padding: 10px 22px;
}}
QPushButton#startButton:hover {{ background-color: #239653; }}
QPushButton#stopButton {{
    background-color: {ACCENT}; color: white; border-color: #b71c1c;
    font-weight: bold; font-size: 11pt; padding: 10px 22px;
}}
QPushButton#stopButton:hover {{ background-color: #d32f2f; }}
QPlainTextEdit {{
    background-color: #141414;
    color: #c8c8c8;
    border: 1px solid {BORDER};
    border-radius: 6px;
    font-family: "DejaVu Sans Mono", "Consolas", monospace;
    font-size: 9pt;
    selection-background-color: {ACCENT};
}}
QTabWidget::pane {{ border: 1px solid {BORDER}; }}
QTabBar::tab {{ background-color: {PANEL}; padding: 8px 12px; border: 1px solid {BG}; }}
QTabBar::tab:selected {{ background-color: {BG}; border-bottom: 2px solid {ACCENT}; color: #ff5252; }}
QLineEdit, QSpinBox, QComboBox {{
    background-color: {PANEL}; border: 1px solid {BORDER}; border-radius: 3px; padding: 3px;
}}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 6px; margin-top: 10px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {MUTED}; }}
QScrollBar:vertical {{ border: none; background: {BG}; width: 10px; }}
QScrollBar::handle:vertical {{ background: #3d3d3d; min-height: 20px; border-radius: 4px; }}
QScrollBar::handle:vertical:hover {{ background: {ACCENT}; }}
QToolTip {{ background-color: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; }}
"""


# --------------------------------------------------------------------------
# Talking to the background monitor process
# --------------------------------------------------------------------------

def _pid_is_monitor(pid):
    """True if pid is a running js8call_monitor.py process."""
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return b"js8call_monitor.py" in f.read()
    except IOError:
        return True  # no /proc (not Linux): trust the pid


def monitor_pid():
    """PID of the running monitor, or None if it is not running."""
    try:
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
    except (IOError, ValueError):
        return None
    return pid if _pid_is_monitor(pid) else None


def read_status():
    try:
        with open(STATUS_FILE) as f:
            return json.load(f)
    except (IOError, ValueError):
        return {}


def start_monitor_process():
    """Launch the monitor fully detached from this window."""
    log = open(CONSOLE_LOG, "w")
    log.write("=== Started %s ===\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
    log.flush()
    kwargs = dict(cwd=APP_DIR, stdin=subprocess.DEVNULL, stdout=log,
                  stderr=subprocess.STDOUT, close_fds=True)
    if os.name == "nt":
        kwargs["creationflags"] = (subprocess.DETACHED_PROCESS |
                                   subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        # New session: closing the GUI or its terminal won't touch the monitor
        kwargs["start_new_session"] = True
    proc = subprocess.Popen([sys.executable, "-u", MONITOR_SCRIPT], **kwargs)
    log.close()
    return proc


def fmt_duration(seconds):
    seconds = int(max(0, seconds))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d:
        return "%dd %dh %dm" % (d, h, m)
    if h:
        return "%dh %dm" % (h, m)
    if m:
        return "%dm %ds" % (m, s)
    return "%ds" % s


def is_true(value):
    return str(value).strip().lower() in ("1", "true", "yes", "on")


# --------------------------------------------------------------------------
# Widgets
# --------------------------------------------------------------------------

class Led(QLabel):
    """Small round status light."""
    def __init__(self, size=14):
        super().__init__()
        self._size = size
        self.setFixedSize(size, size)
        self.set_color(GREY)

    def set_color(self, color):
        self.setStyleSheet(
            "background-color: %s; border-radius: %dpx; border: 1px solid rgba(0,0,0,0.5);"
            % (color, self._size // 2))


def make_card(title):
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(14, 10, 14, 12)
    layout.setSpacing(6)
    label = QLabel(title.upper())
    label.setObjectName("cardTitle")
    layout.addWidget(label)
    return card, layout


class ConnectionRow(QWidget):
    """One line: light, name, protocol, address, state text."""
    def __init__(self, name, protocol, address):
        super().__init__()
        self.setObjectName("row")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 3, 0, 3)
        row.setSpacing(10)
        self.led = Led()
        name_lbl = QLabel(name)
        name_lbl.setStyleSheet("font-weight: bold;")
        name_lbl.setMinimumWidth(130)
        proto = QLabel(protocol)
        proto.setObjectName("muted")
        proto.setMinimumWidth(45)
        addr = QLabel(address)
        addr.setObjectName("muted")
        addr.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.state = QLabel("")
        self.state.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.state.setMinimumWidth(150)
        row.addWidget(self.led)
        row.addWidget(name_lbl)
        row.addWidget(proto)
        row.addWidget(addr, 1)
        row.addWidget(self.state)

    def set_state(self, color, text):
        self.led.set_color(color)
        self.state.setText(text)
        self.state.setStyleSheet("color: %s;" % (color if color != GREY else MUTED))


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------

class JS8CallMonitorGUI(QMainWindow):

    def __init__(self):
        super().__init__()
        self.source_row = None
        self.client_rows = []
        self.console_pos = 0
        self.console_inode = None
        self.pending_start = None   # Popen while waiting for the monitor to come up
        self.stopping_pid = None
        self.stop_deadline = 0

        self.init_ui()
        self.load_config()
        self.refresh()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)

    # ---------------- layout ----------------
    def init_ui(self):
        self.setWindowTitle("JS8Call Monitor")
        self.setMinimumSize(680, 600)
        self.resize(760, 680)
        if os.path.exists(ICON_FILE):
            self.setWindowIcon(QIcon(ICON_FILE))

        central = QWidget()
        self.setCentralWidget(central)
        main = QVBoxLayout(central)
        main.setContentsMargins(16, 14, 16, 14)
        main.setSpacing(12)

        # Header: icon, title, callsign
        header = QHBoxLayout()
        if os.path.exists(ICON_FILE):
            icon = QLabel()
            icon.setPixmap(QIcon(ICON_FILE).pixmap(42, 42))
            header.addWidget(icon)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        t = QLabel("JS8Call Monitor")
        t.setObjectName("bigTitle")
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("muted")
        titles.addWidget(t)
        titles.addWidget(self.subtitle)
        header.addLayout(titles)
        header.addStretch()
        main.addLayout(header)

        # Monitor control card
        card, lay = make_card("Monitor")
        row = QHBoxLayout()
        row.setSpacing(14)
        self.main_led = Led(22)
        row.addWidget(self.main_led)
        state_col = QVBoxLayout()
        state_col.setSpacing(2)
        self.state_label = QLabel("Stopped")
        self.state_label.setStyleSheet("font-size: 14pt; font-weight: bold;")
        self.detail_label = QLabel("")
        self.detail_label.setObjectName("muted")
        state_col.addWidget(self.state_label)
        state_col.addWidget(self.detail_label)
        row.addLayout(state_col, 1)
        self.toggle_btn = QPushButton("Start Monitor")
        self.toggle_btn.setMinimumWidth(160)
        self.toggle_btn.setCursor(Qt.PointingHandCursor)
        self.toggle_btn.clicked.connect(self.toggle_monitor)
        row.addWidget(self.toggle_btn)
        lay.addLayout(row)

        stats = QHBoxLayout()
        self.stat_uptime = QLabel("")
        self.stat_msgs = QLabel("")
        self.stat_last = QLabel("")
        for w in (self.stat_uptime, self.stat_msgs, self.stat_last):
            w.setObjectName("muted")
            stats.addWidget(w)
        stats.addStretch()
        lay.addLayout(stats)
        main.addWidget(card)

        # Source card
        card, self.source_layout = make_card("Source  (JS8Call)")
        main.addWidget(card)

        # Clients card
        card, self.clients_layout = make_card("Sending to")
        main.addWidget(card)

        # Activity card
        card, lay = make_card("Activity")
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(500)
        self.console.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay.addWidget(self.console)
        main.addWidget(card, 1)

        # Bottom buttons
        buttons = QHBoxLayout()
        settings_btn = QPushButton("Settings")
        settings_btn.setObjectName("primaryButton")
        settings_btn.clicked.connect(self.open_settings)
        log_btn = QPushButton("Open Log File")
        log_btn.clicked.connect(self.open_log)
        buttons.addWidget(settings_btn)
        buttons.addWidget(log_btn)
        buttons.addStretch()
        hint = QLabel("Closing this window leaves the monitor running")
        hint.setObjectName("muted")
        buttons.addWidget(hint)
        close_btn = QPushButton("Close Window")
        close_btn.clicked.connect(self.close)
        buttons.addWidget(close_btn)
        main.addLayout(buttons)

    # ---------------- config ----------------
    def load_config(self):
        """(Re)build the source and client rows from the config file."""
        for row in ([self.source_row] if self.source_row else []) + self.client_rows:
            row.setParent(None)
            row.deleteLater()
        self.client_rows = []
        # remove any "none enabled" label
        while self.clients_layout.count() > 1:
            item = self.clients_layout.takeAt(1)
            if item.widget():
                item.widget().deleteLater()

        config = configparser.ConfigParser()
        config.read(os.path.join(APP_DIR, "config"))
        self.config = config

        def get(section, key, default=""):
            return config.get(section, key, fallback=default)

        call = get("STATION", "operator")
        grid = get("STATION", "my_gridsquare")
        self.subtitle.setText("  ·  ".join(x for x in (call, grid) if x) or
                              "JS8Call → N1MM / GridTracker bridge")

        if is_true(get("TCP", "enabled", "false")):
            self.source_row = ConnectionRow("JS8Call", "TCP",
                                            "%s:%s" % (get("TCP", "host", "127.0.0.1"),
                                                       get("TCP", "port", "2442")))
        else:
            self.source_row = ConnectionRow("JS8Call", "UDP",
                                            "%s:%s" % (get("JS8Call", "host", "127.0.0.1"),
                                                       get("JS8Call", "port", "2242")))
        self.source_layout.addWidget(self.source_row)

        clients = []
        if is_true(get("N1MM", "enabled", "false")):
            clients.append(("N1MM+", "UDP", "%s:%s" % (get("N1MM", "host"), get("N1MM", "port"))))
        if is_true(get("GRIDTRACKER", "enabled", "false")):
            clients.append(("GridTracker", "UDP", "%s:%s" % (get("GRIDTRACKER", "host"),
                                                              get("GRIDTRACKER", "port"))))
        if is_true(get("OPENHAMCLOCK", "enabled", "false")):
            clients.append(("OpenHamClock", "UDP", "%s:%s" % (get("OPENHAMCLOCK", "host"),
                                                               get("OPENHAMCLOCK", "port"))))
        if is_true(get("GEOSERVER", "enabled_msg", "false")) or \
                is_true(get("GEOSERVER", "enabled_spot", "false")):
            clients.append(("GeoServer", "HTTP", "%s:%s" % (get("GEOSERVER", "host"),
                                                             get("GEOSERVER", "port"))))
        if is_true(get("YAAC", "enabled", "false")):
            clients.append(("YAAC", "FILE", get("YAAC", "logfile")))
        if is_true(get("ADIF", "enabled", "false")):
            clients.append(("ADIF log", "FILE", get("ADIF", "logfile")))
        if is_true(get("SMTP", "enabled", "false")):
            clients.append(("Email (SMTP)", "SMTP", "%s:%s" % (get("SMTP", "host"),
                                                               get("SMTP", "port"))))

        for name, proto, addr in clients:
            row = ConnectionRow(name, proto, addr)
            self.clients_layout.addWidget(row)
            self.client_rows.append(row)
        if not clients:
            none = QLabel("No outputs enabled — turn some on in Settings.")
            none.setObjectName("muted")
            self.clients_layout.addWidget(none)

    # ---------------- periodic refresh ----------------
    def refresh(self):
        pid = monitor_pid()
        status = read_status() if pid else {}
        now = time.time()

        # Finish a pending Start
        if self.pending_start is not None:
            if pid:
                self.pending_start = None
            elif self.pending_start.poll() is not None:
                self.pending_start = None
                self.append_console_tail()
                QMessageBox.warning(self, "Monitor did not start",
                                    "The monitor exited right after starting.\n"
                                    "See the Activity panel for the reason.")

        # Finish a pending Stop (force-kill if it ignores the polite request)
        if self.stopping_pid:
            if not pid:
                self.stopping_pid = None
            elif now > self.stop_deadline:
                try:
                    os.kill(self.stopping_pid, signal.SIGKILL if hasattr(signal, "SIGKILL")
                            else signal.SIGTERM)
                except OSError:
                    pass
                self.stopping_pid = None

        connected = bool(status.get("source_connected"))
        stale = pid and status and now - status.get("updated", now) > 15

        if self.stopping_pid:
            self.set_main_state(AMBER, "Stopping…", "Waiting for the monitor to exit")
            self.toggle_btn.setEnabled(False)
        elif self.pending_start is not None:
            self.set_main_state(AMBER, "Starting…", "")
            self.toggle_btn.setEnabled(False)
        elif pid:
            if stale:
                self.set_main_state(AMBER, "Running — not responding",
                                    "PID %d · no status update for %s" %
                                    (pid, fmt_duration(now - status.get("updated", now))))
            elif connected:
                self.set_main_state(GREEN, "Running", "PID %d · connected to JS8Call" % pid)
            else:
                self.set_main_state(AMBER, "Running — waiting for JS8Call",
                                    "PID %d · is JS8Call open with its API enabled?" % pid)
            self.toggle_btn.setEnabled(True)
        else:
            self.set_main_state(GREY, "Stopped", "Press Start to begin monitoring")
            self.toggle_btn.setEnabled(True)

        self.set_button(running=bool(pid))

        # Stats line
        if pid and status:
            started = status.get("started")
            self.stat_uptime.setText("Up %s" % fmt_duration(now - started) if started else "")
            self.stat_msgs.setText("·  %d messages" % status.get("msg_count", 0))
            last = status.get("last_msg_time")
            self.stat_last.setText("·  last %s ago" % fmt_duration(now - last) if last
                                   else "·  nothing received yet")
        else:
            for w in (self.stat_uptime, self.stat_msgs, self.stat_last):
                w.setText("")

        # Source row
        if not pid:
            self.source_row.set_state(GREY, "stopped")
        elif connected:
            self.source_row.set_state(GREEN, "connected")
        else:
            self.source_row.set_state(AMBER, "waiting…")

        # Client rows: outputs are send-only, so "active" while the monitor runs
        for row in self.client_rows:
            if pid and connected:
                row.set_state(GREEN, "active")
            elif pid:
                row.set_state(AMBER, "idle")
            else:
                row.set_state(GREY, "stopped")

        self.append_console_tail()

    def set_main_state(self, color, text, detail):
        self.main_led.set_color(color)
        self.state_label.setText(text)
        self.state_label.setStyleSheet("font-size: 14pt; font-weight: bold; color: %s;"
                                       % (color if color != GREY else TEXT))
        self.detail_label.setText(detail)

    def set_button(self, running):
        name = "stopButton" if running else "startButton"
        if self.toggle_btn.objectName() != name:
            self.toggle_btn.setObjectName(name)
            self.toggle_btn.setText("Stop Monitor" if running else "Start Monitor")
            self.toggle_btn.style().unpolish(self.toggle_btn)
            self.toggle_btn.style().polish(self.toggle_btn)

    # ---------------- Activity panel ----------------
    def append_console_tail(self):
        try:
            st = os.stat(CONSOLE_LOG)
        except OSError:
            return
        # New file (monitor restarted) → start over
        if st.st_ino != self.console_inode or st.st_size < self.console_pos:
            self.console_inode = st.st_ino
            self.console.clear()
            self.console_pos = max(0, st.st_size - 20000)
        if st.st_size == self.console_pos:
            return
        try:
            with open(CONSOLE_LOG, "r", errors="replace") as f:
                f.seek(self.console_pos)
                data = f.read()
                self.console_pos = f.tell()
        except OSError:
            return
        bar = self.console.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        cursor = self.console.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(data)
        if at_bottom:
            bar.setValue(bar.maximum())

    # ---------------- actions ----------------
    def toggle_monitor(self):
        if monitor_pid():
            self.stop_monitor()
        else:
            self.start_monitor()

    def start_monitor(self):
        if monitor_pid():
            return
        try:
            self.pending_start = start_monitor_process()
        except Exception as e:
            QMessageBox.critical(self, "Could not start monitor", str(e))
            return
        self.console_inode = None  # reload Activity from the new log
        self.refresh()

    def stop_monitor(self):
        pid = monitor_pid()
        if not pid:
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError as e:
            QMessageBox.critical(self, "Could not stop monitor", str(e))
            return
        self.stopping_pid = pid
        self.stop_deadline = time.time() + 6
        self.refresh()

    def open_settings(self):
        old_cwd = os.getcwd()
        os.chdir(APP_DIR)   # SettingsDialog reads/writes 'config' in the cwd
        try:
            dialog = SettingsDialog(self)
            accepted = dialog.exec_() == QDialog.Accepted
        finally:
            os.chdir(old_cwd)
        if not accepted:
            return
        self.load_config()
        if monitor_pid():
            reply = QMessageBox.question(
                self, "Restart monitor?",
                "Settings saved. The monitor only reads them when it starts.\n\n"
                "Restart the monitor now?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if reply == QMessageBox.Yes:
                self.restart_monitor()
        self.refresh()

    def restart_monitor(self):
        pid = monitor_pid()
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            deadline = time.time() + 6
            while _pid_is_monitor(pid) and time.time() < deadline:
                QApplication.processEvents()
                time.sleep(0.1)
            if _pid_is_monitor(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
                time.sleep(0.3)
        self.start_monitor()

    def open_log(self):
        logfile = self.config.get("DEBUG", "logfile", fallback="js8callmonitor.log")
        path = logfile if os.path.isabs(logfile) else os.path.join(APP_DIR, logfile)
        if not os.path.exists(path):
            path = CONSOLE_LOG
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def closeEvent(self, event):
        # Only the window closes; the monitor keeps running in the background.
        self.timer.stop()
        event.accept()


def main():
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    os.chdir(APP_DIR)
    app = QApplication(sys.argv)
    app.setApplicationName("JS8Call Monitor")
    app.setStyle(QStyleFactory.create("Fusion"))
    app.setStyleSheet(STYLE)
    gui = JS8CallMonitorGUI()
    gui.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
