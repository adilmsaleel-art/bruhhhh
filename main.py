"""
SENTINEL - main.py
Cross-platform Kivy app for Windows and Android.

Hardware assumed by this version:
Arduino Uno/Nano + HC-05/HC-06 Bluetooth Classic module.

Required files in the same folder:
    main.py
    ai_support.py
    bluetooth_manager.py

BluetoothManager must provide:
    connect(address, on_data, on_status)
    send(command)
    disconnect()
"""

import json
import re
from datetime import datetime

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.screenmanager import NoTransition, Screen, ScreenManager
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.utils import platform

# This import matches the ai_support.py supplied with this version.
from ai_support import  SentinelAI
from blutooth_manager import BluetoothManager

try:
    from plyer import notification
except ImportError:
    notification = None

try:
    from android.permissions import request_permissions
except ImportError:
    request_permissions = None


# ---------------- THEME ----------------

BG = (0.035, 0.065, 0.11, 1)
PANEL = (0.075, 0.12, 0.19, 1)
PANEL2 = (0.09, 0.16, 0.24, 1)
CYAN = (0.12, 0.72, 0.91, 1)
WHITE = (0.93, 0.96, 0.99, 1)
MUTED = (0.60, 0.69, 0.79, 1)
GREEN = (0.13, 0.78, 0.46, 1)
RED = (0.94, 0.25, 0.27, 1)
AMBER = (0.96, 0.66, 0.18, 1)
DARK_TEXT = (0.02, 0.07, 0.11, 1)

# MUST match the threshold in your Arduino sketch.
# 600 is only a prototype value; calibrate it for your actual sensor.
ALERT_THRESHOLD = 600
ALERT_WORDS = {"ALERT", "DANGER", "HIGH", "THREAT", "TRUE", "GAS"}


# ---------------- UI HELPERS ----------------

class Panel(BoxLayout):
    def __init__(self, color=PANEL, radius=16, **kwargs):
        super().__init__(**kwargs)
        with self.canvas.before:
            self._color = Color(*color)
            self._shape = RoundedRectangle(
                pos=self.pos,
                size=self.size,
                radius=[dp(radius)]
            )
        self.bind(pos=self._redraw, size=self._redraw)

    def _redraw(self, *_):
        self._shape.pos = self.pos
        self._shape.size = self.size

    def set_color(self, color):
        self._color.rgba = color


def make_label(text, size=14, color=WHITE, bold=False, height=None):
    label = Label(
        text=text,
        font_size=sp(size),
        color=color,
        bold=bold,
        halign="left",
        valign="middle",
        size_hint_y=None if height else 1,
        height=dp(height) if height else 0,
    )
    label.bind(
        size=lambda obj, value:
        setattr(obj, "text_size", (value[0], None))
    )
    return label


def make_button(text, callback, color=CYAN, text_color=DARK_TEXT):
    button = Button(
        text=text,
        size_hint_y=None,
        height=dp(46),
        background_normal="",
        background_down="",
        background_color=color,
        color=text_color,
        bold=True,
        font_size=sp(13),
    )
    button.bind(on_release=lambda *_: callback())
    return button


# ---------------- TELEMETRY PARSER ----------------

def parse_telemetry(line):
    """
    Accepts:
      1. JSON: {"sensor": 350, "threat": "SAFE", "buzzer": "OFF"}
      2. A bare number: 350
      3. A status word: SAFE / ALERT / DANGER / HIGH

    The Arduino sketch and this parser must agree on the data format.
    """
    line = str(line).strip()

    if not line:
        return None

    # JSON input
    try:
        data = json.loads(line)

        if isinstance(data, dict):
            sensor_value = data.get(
                "sensor",
                data.get("value", data.get("reading", "unknown"))
            )

            threat = str(data.get("threat", "UNKNOWN")).strip().upper()
            buzzer = str(data.get("buzzer", "UNKNOWN")).strip().upper()

            # If the Arduino sends a numeric sensor value but no threat
            # field, calculate a prototype status using the threshold.
            if threat in ("", "UNKNOWN", "NONE"):
                try:
                    numeric_value = float(sensor_value)
                    threat = (
                        "ALERT"
                        if numeric_value >= ALERT_THRESHOLD
                        else "SAFE"
                    )
                except (TypeError, ValueError):
                    threat = "UNKNOWN"

            return {
                "sensor": sensor_value,
                "threat": threat,
                "buzzer": buzzer,
            }

    except (ValueError, TypeError):
        pass

    # Bare numeric sensor value
    if re.fullmatch(r"-?\d+(?:\.\d+)?", line):
        value = float(line)
        threat = "ALERT" if value >= ALERT_THRESHOLD else "SAFE"

        return {
            "sensor": value,
            "threat": threat,
            "buzzer": "UNKNOWN",
        }

    # Plain text status
    word = line.upper()

    if word in ALERT_WORDS or word == "SAFE":
        return {
            "sensor": "n/a",
            "threat": word,
            "buzzer": "UNKNOWN",
        }

    return None


# ---------------- MAIN APPLICATION ----------------

class SentinelApp(App):
    title = "SENTINEL"

    def build(self):
        Window.clearcolor = BG

        self.bt = BluetoothManager()
        self.ai = SentinelAI(threshold=ALERT_THRESHOLD)

        self.telemetry = {}
        self.was_alert = False
        self.was_watch = False

        root = BoxLayout(
            orientation="vertical",
            padding=dp(10),
            spacing=dp(8)
        )

        self.sm = ScreenManager(transition=NoTransition())
        self.sm.add_widget(self._build_dashboard())
        self.sm.add_widget(self._build_chat())
        root.add_widget(self.sm)

        nav = BoxLayout(
            size_hint_y=None,
            height=dp(46),
            spacing=dp(8)
        )

        nav.add_widget(make_button(
            "DASHBOARD",
            lambda: setattr(self.sm, "current", "dashboard")
        ))

        nav.add_widget(make_button(
            "AI SUPPORT",
            lambda: setattr(self.sm, "current", "chat"),
            PANEL2,
            WHITE
        ))

        root.add_widget(nav)
        return root

    def on_start(self):
        # Android 12+ Bluetooth permissions.
        if request_permissions:
            try:
                request_permissions([
                    "android.permission.BLUETOOTH_CONNECT",
                    "android.permission.BLUETOOTH_SCAN",
                    "android.permission.POST_NOTIFICATIONS",
                ])
            except Exception as error:
                self.status_label.text = (
                    "Permission request failed: " + str(error)
                )

    def on_stop(self):
        try:
            self.bt.disconnect()
        except Exception:
            pass

    # ---------------- DASHBOARD ----------------

    def _build_dashboard(self):
        screen = Screen(name="dashboard")

        box = BoxLayout(
            orientation="vertical",
            spacing=dp(10)
        )

        box.add_widget(make_label(
            "SENTINEL",
            26,
            CYAN,
            True,
            40
        ))

        self.banner = Panel(
            color=PANEL,
            padding=dp(12),
            size_hint_y=None,
            height=dp(90)
        )

        self.threat_label = make_label(
            "NO DATA",
            28,
            WHITE,
            True
        )

        self.banner.add_widget(self.threat_label)
        box.add_widget(self.banner)

        stats = Panel(
            color=PANEL,
            orientation="vertical",
            padding=dp(12),
            spacing=dp(4),
            size_hint_y=None,
            height=dp(150)
        )

        self.sensor_label = make_label(
            "Sensor: --", 16, WHITE, False, 30
        )
        self.buzzer_label = make_label(
            "Buzzer: --", 16, WHITE, False, 30
        )
        self.ai_label = make_label(
            "AI: waiting for data", 14, CYAN, False, 30
        )
        self.updated_label = make_label(
            "Last update: --", 12, MUTED, False, 24
        )

        for widget in (
            self.sensor_label,
            self.buzzer_label,
            self.ai_label,
            self.updated_label
        ):
            stats.add_widget(widget)

        box.add_widget(stats)

        is_windows = platform == "win"

        self.address_input = TextInput(
            text="COM5" if is_windows else "",
            hint_text=(
                "HC-05 COM port (e.g. COM5)"
                if is_windows
                else "HC-05 MAC (AA:BB:CC:DD:EE:FF)"
            ),
            multiline=False,
            size_hint_y=None,
            height=dp(44),
            background_color=PANEL2,
            foreground_color=WHITE,
            cursor_color=CYAN,
            hint_text_color=MUTED,
        )

        box.add_widget(self.address_input)

        connect_row = BoxLayout(
            size_hint_y=None,
            height=dp(46),
            spacing=dp(8)
        )

        connect_row.add_widget(make_button(
            "CONNECT", self.do_connect
        ))

        connect_row.add_widget(make_button(
            "DISCONNECT",
            self.do_disconnect,
            PANEL2,
            WHITE
        ))

        box.add_widget(connect_row)

        buzzer_row = BoxLayout(
            size_hint_y=None,
            height=dp(46),
            spacing=dp(8)
        )

        buzzer_row.add_widget(make_button(
            "BUZZER ON",
            lambda: self.send_command("BUZZER:ON"),
            AMBER
        ))

        buzzer_row.add_widget(make_button(
            "BUZZER OFF",
            lambda: self.send_command("BUZZER:OFF"),
            PANEL2,
            WHITE
        ))

        box.add_widget(buzzer_row)

        self.status_label = make_label(
            "Not connected",
            13,
            MUTED,
            False,
            30
        )

        box.add_widget(self.status_label)
        box.add_widget(BoxLayout())  # flexible spacer

        screen.add_widget(box)
        return screen

    def do_connect(self):
        address = self.address_input.text.strip()

        if not address:
            self.status_label.text = (
                "Enter the HC-05 COM port or Bluetooth address"
            )
            return

        self.status_label.text = "Connecting..."

        try:
            self.bt.connect(
                address,
                self._bt_data,
                self._bt_status
            )
        except Exception as error:
            self.status_label.text = "Connection error: " + str(error)

    def do_disconnect(self):
        try:
            self.bt.disconnect()
            self.status_label.text = "Disconnected"
        except Exception as error:
            self.status_label.text = "Disconnect error: " + str(error)

    def send_command(self, command):
        try:
            sent = self.bt.send(command)

            if not sent:
                self.status_label.text = (
                    "Not connected - command was not sent"
                )
        except Exception as error:
            self.status_label.text = "Command error: " + str(error)

    # Bluetooth callbacks may run on a worker thread.
    # Schedule UI changes on Kivy's main thread.
    def _bt_data(self, line):
        Clock.schedule_once(
            lambda dt, received=line: self.handle_line(received),
            0
        )

    def _bt_status(self, message, connected):
        Clock.schedule_once(
            lambda dt, msg=message: self._set_status(msg),
            0
        )

    def _set_status(self, message):
        self.status_label.text = str(message)

    def handle_line(self, line):
        data = parse_telemetry(line)

        if data is None:
            return

        self.telemetry = data

        # AI trend analysis. It is not a replacement for the
        # hardware's independent threshold/alarm.
        analysis = self.ai.observe(data)

        threat = str(data.get("threat", "UNKNOWN")).upper()
        alert = threat in ALERT_WORDS

        watch = (
            bool(analysis)
            and analysis.get("level") == "WATCH"
            and not alert
        )

        self.sensor_label.text = (
            "Sensor: " + str(data.get("sensor", "--"))
        )

        self.buzzer_label.text = (
            "Buzzer: " + str(data.get("buzzer", "UNKNOWN"))
        )

        self.updated_label.text = (
            "Last update: " +
            datetime.now().strftime("%H:%M:%S")
        )

        self.threat_label.text = "THREAT: " + threat

        if analysis:
            level = analysis.get("level", "UNKNOWN")

            if level == "LEARNING":
                self.ai_label.text = (
                    "AI: learning baseline ({}/{})".format(
                        analysis.get("samples", 0),
                        self.ai.sensor.warmup
                    )
                )
            else:
                self.ai_label.text = (
                    "AI: {} ({:+.1f} sigma)".format(
                        level,
                        float(analysis.get("z", 0.0))
                    )
                )

        if alert:
            self.banner.set_color(RED)
        elif watch:
            self.banner.set_color(AMBER)
        elif threat == "SAFE":
            self.banner.set_color(GREEN)
        else:
            self.banner.set_color(PANEL)

        if alert and not self.was_alert:
            self.raise_alert(data)

        elif watch and not self.was_watch:
            self.notify(
                "Sentinel early warning",
                "Unusual sensor trend detected. Check the area safely."
            )

        self.was_alert = alert
        self.was_watch = watch

    # ---------------- ALERTS ----------------

    def notify(self, title, message):
        if notification is None:
            return

        try:
            notification.notify(
                title=title,
                message=message,
                timeout=10
            )
        except Exception:
            # Notification support may not be available on Windows
            # or may require Android permissions.
            pass

    def raise_alert(self, data):
        self.notify(
            "Sentinel ALERT",
            "Threat detected. Sensor: " + str(data.get("sensor", "unknown"))
        )

        # Backup command only. The Arduino must activate its own
        # buzzer locally, even if Bluetooth or the phone disconnects.
        if str(data.get("buzzer", "")).upper() != "ON":
            self.send_command("BUZZER:ON")

    # ---------------- OFFLINE AI CHAT ----------------

    def _build_chat(self):
        screen = Screen(name="chat")

        box = BoxLayout(
            orientation="vertical",
            spacing=dp(8)
        )

        box.add_widget(make_label(
            "AI SUPPORT",
            22,
            CYAN,
            True,
            36
        ))

        self.chat_scroll = ScrollView()

        self.chat_box = GridLayout(
            cols=1,
            spacing=dp(8),
            padding=dp(4),
            size_hint_y=None
        )

        self.chat_box.bind(
            minimum_height=self.chat_box.setter("height")
        )

        self.chat_scroll.add_widget(self.chat_box)
        box.add_widget(self.chat_scroll)

        input_row = BoxLayout(
            size_hint_y=None,
            height=dp(46),
            spacing=dp(8)
        )

        self.chat_input = TextInput(
            hint_text="Ask about Sentinel...",
            multiline=False,
            background_color=PANEL2,
            foreground_color=WHITE,
            cursor_color=CYAN,
            hint_text_color=MUTED,
        )

        self.chat_input.bind(
            on_text_validate=lambda *_: self.send_chat()
        )

        send_button = make_button(
            "SEND",
            self.send_chat
        )

        send_button.size_hint_x = None
        send_button.width = dp(90)

        input_row.add_widget(self.chat_input)
        input_row.add_widget(send_button)
        box.add_widget(input_row)

        screen.add_widget(box)

        self._add_bubble(
            "Sentinel: Hello. Ask me about readings, trends, "
            "alerts, Bluetooth or the buzzer.",
            MUTED
        )

        return screen

    def _add_bubble(self, message, color):
        label = Label(
            text=str(message),
            color=color,
            font_size=sp(14),
            halign="left",
            valign="top",
            size_hint_y=None
        )

        label.bind(
            width=lambda obj, width:
            setattr(obj, "text_size", (width, None))
        )

        label.bind(
            texture_size=lambda obj, size:
            setattr(obj, "height", size[1] + dp(8))
        )

        self.chat_box.add_widget(label)

        Clock.schedule_once(
            lambda dt: setattr(self.chat_scroll, "scroll_y", 0),
            0.1
        )

    def send_chat(self):
        message = self.chat_input.text.strip()

        if not message:
            return

        self.chat_input.text = ""

        self._add_bubble(
            "You: " + message,
            CYAN
        )

        try:
            response = self.ai.reply(
                message,
                self.telemetry
            )
        except Exception as error:
            response = "AI error: " + str(error)

        self._add_bubble(
            "Sentinel: " + str(response),
            WHITE
        )

        self.chat_input.focus = True


if __name__ == "__main__":
    SentinelApp().run()
