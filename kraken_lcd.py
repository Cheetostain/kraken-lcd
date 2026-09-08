"""NZXT Kraken LCD Uploader — images, presets, and custom display editor."""

import json, os, sys, subprocess, threading, copy, time
import tkinter as tk
from tkinter import filedialog, colorchooser
from pathlib import Path
from PIL import Image, ImageTk, ImageDraw, ImageFont, ImageSequence

try:
    import pystray
    from pystray import MenuItem as TrayItem
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False

import shutil as _shutil

# When frozen as EXE, sys.executable is the EXE — find system Python for liquidctl
if getattr(sys, "frozen", False):
    _py = _shutil.which("python") or _shutil.which("python3") or "python"
    LIQUIDCTL = [_py, "-m", "liquidctl", "--match", "Kraken"]
    DATA = Path(sys.executable).parent
else:
    LIQUIDCTL = [sys.executable, "-m", "liquidctl", "--match", "Kraken"]
    DATA = Path(__file__).parent
HIST_FILE = DATA / ".kraken_lcd_history.json"
PREFS_FILE = DATA / ".kraken_lcd_prefs.json"
LAYOUT_FILE = DATA / ".kraken_lcd_layout.json"
LASTDIR_FILE = DATA / ".kraken_lcd_lastdir.txt"
TMP_IMG = DATA / ".kraken_lcd_tmp.png"
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}
# Hide subprocess console windows on Windows
_SI = None
if sys.platform == "win32":
    _SI = subprocess.STARTUPINFO()
    _SI.dwFlags |= subprocess.STARTF_USESHOWWINDOW
LCD = 640
CANVAS = 300
SCALE = CANVAS / LCD
GRID_VISUAL = 32  # visual grid dot interval in LCD space
GRID_STEP = int(GRID_VISUAL * CANVAS / LCD)  # precomputed canvas-space grid step
SNAP_SIZES = [("Fine", 8), ("Normal", 16), ("Coarse", 32)]
MAX_HIST = 8
MAX_UNDO = 50
ROT_OFFSET = -90  # Kraken Elite 360: liquidctl 0° = physical 90°

# ── Palette ──
BG       = "#0c0c10"
CARD     = "#141418"
ELEV     = "#1b1b22"
BORDER   = "#26263a"
ACCENT   = "#6e56cf"
ACCENT2  = "#8b72e8"
RED      = "#e5484d"
GREEN    = "#30a46c"
WARN     = "#e5a200"
FG       = "#eeeef0"
FG2      = "#aaaab4"
FG3      = "#55556a"
WHITE    = "#ffffff"


# ═══ Helpers ═══════════════════════════════════════════════════

def lctl(*args, timeout=30):
    try:
        r = subprocess.run(LIQUIDCTL + list(args), capture_output=True, text=True,
                           timeout=timeout, env=ENV, startupinfo=_SI)
        return r.returncode == 0, r.stdout.strip(), r.stderr.strip()
    except subprocess.TimeoutExpired:
        return False, "", "Timed out"
    except Exception as e:
        return False, "", str(e)


def cam_running():
    try:
        r = subprocess.run(["tasklist", "/NH"], capture_output=True, text=True,
                           timeout=5, startupinfo=_SI)
        out = r.stdout
        return "NZXT CAM" in out or "CAM.exe" in out
    except Exception:
        return False


def jload(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def jsave(path, data):
    try:
        path.write_text(json.dumps(data, indent=2))
    except Exception:
        pass


_FONT_CACHE = {}

def get_font(size, bold=False):
    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    for name in (["seguisb.ttf", "segoeuib.ttf", "arialbd.ttf"] if bold
                 else ["segoeui.ttf", "arial.ttf", "calibri.ttf"]):
        try:
            font = ImageFont.truetype(name, size)
            _FONT_CACHE[key] = font
            return font
        except Exception:
            continue
    font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def hex2rgb(h):
    if isinstance(h, (list, tuple)):
        return tuple(h[:3])
    h = h.lstrip("#")
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))


def dim(h, f=0.15):
    r, g, b = hex2rgb(h)
    return (int(r * f), int(g * f), int(b * f))


def circ_mask(size):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).ellipse([0, 0, size - 1, size - 1], fill=255)
    return m


def read_stats():
    ok, out, _ = lctl("status")
    s = {"temp": None, "pump": None, "pump_pct": None, "fan": None, "fan_pct": None}
    if not ok:
        return s
    for line in out.splitlines():
        lo = line.lower()
        nums = [p for p in line.split() if p.replace(".", "").isdigit()]
        if not nums:
            continue
        if "liquid temp" in lo:
            s["temp"] = float(nums[0])
        elif "pump speed" in lo:
            s["pump"] = int(nums[0])
        elif "pump duty" in lo:
            s["pump_pct"] = int(nums[0])
        elif "fan speed" in lo:
            s["fan"] = int(nums[0])
        elif "fan duty" in lo:
            s["fan_pct"] = int(nums[0])
    return s


def c2f(c):
    return c * 9 / 5 + 32 if c is not None else None


def _color_str(color):
    if isinstance(color, str):
        return color
    if isinstance(color, (list, tuple)):
        return f"#{color[0]:02x}{color[1]:02x}{color[2]:02x}"
    return "#ffffff"


# ── History ──

def load_hist():
    return [p for p in jload(HIST_FILE, []) if os.path.isfile(p)][:MAX_HIST]

def add_hist(path):
    h = load_hist()
    p = str(Path(path).resolve())
    if p in h:
        h.remove(p)
    h.insert(0, p)
    jsave(HIST_FILE, h[:MAX_HIST])
    return h[:MAX_HIST]


# ═══ Element Types ═════════════════════════════════════════════

def make_el(etype, x, y, **kw):
    return {"type": etype, "x": x, "y": y, **kw}


# Default element templates
EL_DEFAULTS = {
    "temp":       {"size": 140, "color": "#ffffff", "bold": True},
    "temp_unit":  {"size": 48,  "color": "#6e56cf", "bold": False},
    "pump_val":   {"size": 32,  "color": "#ffffff", "bold": True},
    "fan_val":    {"size": 32,  "color": "#ffffff", "bold": True},
    "pump_label": {"size": 24,  "color": "#6e56cf", "bold": False, "text": "PUMP"},
    "fan_label":  {"size": 24,  "color": "#6e56cf", "bold": False, "text": "FAN"},
    "rpm_label":  {"size": 18,  "color": "#555570", "bold": False, "text": "RPM"},
    "label":      {"size": 28,  "color": "#ffffff", "bold": False, "text": "Text"},
    "arc":        {"radius": 280, "width": 6, "color": "#6e56cf", "start": 135, "sweep": 270},
    "ring":       {"radius": 280, "width": 4, "color": "#1a1a30"},
    "line":       {"length": 200, "width": 2, "color": "#1a1a30"},
}

ADDABLE = ["temp", "temp_unit", "pump_val", "fan_val", "pump_label",
           "fan_label", "rpm_label", "label", "arc", "ring", "line"]

EL_ABBR = {
    "temp": "T\u00b0", "temp_unit": "\u00b0C", "pump_val": "PMP",
    "fan_val": "FAN", "pump_label": "PmpL", "fan_label": "FanL",
    "rpm_label": "RPM", "label": "Lbl", "arc": "Arc",
    "ring": "Ring", "line": "Line",
}

TEXT_TYPES = ("temp", "temp_unit", "pump_val", "fan_val", "pump_label",
              "fan_label", "rpm_label", "label")
LABEL_TYPES = ("label", "pump_label", "fan_label", "rpm_label")
SHAPE_TYPES = ("arc", "ring", "line")


# ═══ Presets ═══════════════════════════════════════════════════

def _p_gauge(a):
    return {"bg": "#0a0a0f", "bg_image": None, "elements": [
        make_el("ring", 320, 320, radius=280, width=6, color=dim(a, 0.15)),
        make_el("arc", 320, 320, radius=280, width=6, color=a, start=135, sweep=270),
        make_el("temp", 320, 240, size=140, color="#ffffff", bold=True),
        make_el("temp_unit", 445, 195, size=44, color=a, bold=False),
        make_el("line", 320, 360, length=200, width=2, color=dim(a, 0.2)),
        make_el("pump_label", 240, 395, size=24, color=a, bold=False, text="PUMP"),
        make_el("pump_val", 240, 430, size=32, color="#ffffff", bold=True),
        make_el("rpm_label", 240, 458, size=18, color="#555570", bold=False, text="RPM"),
        make_el("fan_label", 400, 395, size=24, color=a, bold=False, text="FAN"),
        make_el("fan_val", 400, 430, size=32, color="#ffffff", bold=True),
        make_el("rpm_label", 400, 458, size=18, color="#555570", bold=False, text="RPM"),
    ]}

def _p_minimal(a):
    return {"bg": "#0a0a0f", "bg_image": None, "elements": [
        make_el("temp", 320, 290, size=200, color="#ffffff", bold=True),
        make_el("temp_unit", 320, 420, size=56, color=a, bold=False),
    ]}

def _p_rings(a):
    r, g, b = hex2rgb(a)
    c2 = f"#{min(255,r+40):02x}{max(0,g-20):02x}{min(255,b+20):02x}"
    c3 = f"#{max(0,r-30):02x}{min(255,g+30):02x}{min(255,b+10):02x}"
    return {"bg": "#0a0a0f", "bg_image": None, "elements": [
        make_el("ring", 320, 320, radius=290, width=18, color=dim(a, 0.1)),
        make_el("arc", 320, 320, radius=290, width=18, color=a, start=-90, sweep=270),
        make_el("ring", 320, 320, radius=250, width=12, color=dim(c2, 0.1)),
        make_el("arc", 320, 320, radius=250, width=12, color=c2, start=-90, sweep=200),
        make_el("ring", 320, 320, radius=218, width=8, color=dim(c3, 0.1)),
        make_el("arc", 320, 320, radius=218, width=8, color=c3, start=-90, sweep=120),
        make_el("temp", 320, 270, size=110, color="#ffffff", bold=True),
        make_el("temp_unit", 400, 225, size=36, color=a, bold=False),
        make_el("pump_val", 320, 365, size=26, color="#aaaabc", bold=True),
        make_el("fan_val", 320, 400, size=26, color="#aaaabc", bold=True),
    ]}

def _p_clean(a):
    return {"bg": "#080810", "bg_image": None, "elements": [
        make_el("ring", 320, 320, radius=295, width=2, color=dim(a, 0.25)),
        make_el("ring", 320, 320, radius=260, width=1, color=dim(a, 0.1)),
        make_el("temp", 320, 260, size=120, color="#ffffff", bold=True),
        make_el("temp_unit", 410, 215, size=40, color=a, bold=False),
        make_el("label", 320, 340, size=20, color=dim(a, 0.6), bold=False, text="LIQUID"),
        make_el("pump_label", 220, 410, size=18, color=dim(a, 0.5), bold=False, text="PUMP"),
        make_el("pump_val", 220, 435, size=24, color="#ccccdd", bold=True),
        make_el("fan_label", 420, 410, size=18, color=dim(a, 0.5), bold=False, text="FAN"),
        make_el("fan_val", 420, 435, size=24, color="#ccccdd", bold=True),
    ]}

def _p_dual_arc(a):
    return {"bg": "#060610", "bg_image": None, "elements": [
        make_el("arc", 320, 320, radius=290, width=8, color=a, start=200, sweep=140),
        make_el("arc", 320, 320, radius=290, width=8, color=dim(a, 0.6), start=20, sweep=140),
        make_el("ring", 320, 320, radius=290, width=2, color=dim(a, 0.08)),
        make_el("temp", 320, 260, size=150, color="#ffffff", bold=True),
        make_el("temp_unit", 320, 380, size=40, color=a, bold=False),
        make_el("pump_val", 250, 440, size=22, color="#888899", bold=True),
        make_el("label", 250, 465, size=16, color="#444455", bold=False, text="PUMP"),
        make_el("fan_val", 390, 440, size=22, color="#888899", bold=True),
        make_el("label", 390, 465, size=16, color="#444455", bold=False, text="FAN"),
    ]}

def _p_neon(a):
    return {"bg": "#020208", "bg_image": None, "elements": [
        make_el("ring", 320, 320, radius=295, width=3, color=a),
        make_el("ring", 320, 320, radius=285, width=1, color=dim(a, 0.3)),
        make_el("ring", 320, 320, radius=230, width=1, color=dim(a, 0.15)),
        make_el("arc", 320, 320, radius=260, width=10, color=a, start=180, sweep=180),
        make_el("temp", 320, 260, size=130, color=a, bold=True),
        make_el("temp_unit", 420, 210, size=42, color=a, bold=False),
        make_el("pump_label", 240, 400, size=20, color=a, bold=False, text="PUMP"),
        make_el("pump_val", 240, 430, size=28, color=a, bold=True),
        make_el("fan_label", 400, 400, size=20, color=a, bold=False, text="FAN"),
        make_el("fan_val", 400, 430, size=28, color=a, bold=True),
    ]}

def _p_big_pump(a):
    return {"bg": "#0a0a0f", "bg_image": None, "elements": [
        make_el("ring", 320, 320, radius=290, width=3, color=dim(a, 0.2)),
        make_el("temp", 320, 200, size=90, color="#ffffff", bold=True),
        make_el("temp_unit", 390, 170, size=32, color=a, bold=False),
        make_el("label", 320, 260, size=18, color="#555570", bold=False, text="LIQUID TEMP"),
        make_el("line", 320, 290, length=240, width=1, color=dim(a, 0.2)),
        make_el("pump_label", 320, 325, size=18, color=dim(a, 0.5), bold=False, text="PUMP"),
        make_el("pump_val", 320, 365, size=50, color="#ffffff", bold=True),
        make_el("rpm_label", 320, 398, size=18, color="#555570", bold=False, text="RPM"),
        make_el("fan_label", 320, 435, size=16, color=dim(a, 0.4), bold=False, text="FAN"),
        make_el("fan_val", 320, 460, size=28, color="#aaaabc", bold=True),
    ]}

def _p_corners(a):
    return {"bg": "#0a0a0f", "bg_image": None, "elements": [
        make_el("ring", 320, 320, radius=295, width=1, color=dim(a, 0.15)),
        make_el("temp", 320, 300, size=160, color="#ffffff", bold=True),
        make_el("temp_unit", 460, 245, size=48, color=a, bold=False),
        make_el("pump_label", 160, 480, size=16, color=dim(a, 0.4), bold=False, text="PUMP"),
        make_el("pump_val", 160, 505, size=24, color="#ccccdd", bold=True),
        make_el("fan_label", 480, 480, size=16, color=dim(a, 0.4), bold=False, text="FAN"),
        make_el("fan_val", 480, 505, size=24, color="#ccccdd", bold=True),
    ]}


PRESETS = [
    ("Gauge",    _p_gauge),
    ("Minimal",  _p_minimal),
    ("Rings",    _p_rings),
    ("Clean",    _p_clean),
    ("Dual Arc", _p_dual_arc),
    ("Neon",     _p_neon),
    ("Detailed", _p_big_pump),
    ("Corners",  _p_corners),
]


# ═══ Fan Presets ═══════════════════════════════════════════════

FAN_PRESETS = [
    {"name": "Super Silent", "desc": "Minimum speed, idle/desktop",
     "curve": [(25, 25), (30, 25), (35, 25), (40, 30), (45, 40), (50, 60)]},
    {"name": "Silent", "desc": "Low noise, light gaming",
     "curve": [(25, 25), (30, 25), (35, 30), (40, 40), (45, 55), (50, 75)]},
    {"name": "Quiet", "desc": "Balanced toward quiet",
     "curve": [(25, 25), (30, 30), (35, 35), (40, 50), (45, 65), (50, 85)]},
    {"name": "Balanced", "desc": "Default all-rounder",
     "curve": [(25, 30), (30, 35), (35, 45), (40, 60), (45, 80), (50, 100)]},
    {"name": "Performance", "desc": "Higher speeds, better cooling",
     "curve": [(25, 40), (30, 50), (35, 65), (40, 80), (45, 95), (50, 100)]},
    {"name": "Full Speed", "desc": "Max cooling, max noise",
     "fixed": 100},
]

PUMP_PRESETS = [
    {"name": "Silent", "desc": "Near-silent, idle/desktop",
     "curve": [(25, 25), (30, 25), (35, 25), (40, 30), (45, 50), (50, 75)]},
    {"name": "Quiet", "desc": "Low noise, light load",
     "curve": [(25, 25), (30, 30), (35, 35), (40, 50), (45, 70), (50, 90)]},
    {"name": "Balanced", "desc": "Default all-rounder",
     "curve": [(25, 30), (30, 40), (35, 50), (40, 65), (45, 85), (50, 100)]},
    {"name": "Performance", "desc": "Better cooling, more noise",
     "curve": [(25, 50), (30, 60), (35, 75), (40, 90), (45, 100), (50, 100)]},
    {"name": "Full Speed", "desc": "Max flow",
     "fixed": 100},
]


def _interp_duty(curve, temp):
    """Interpolate duty% for a given temperature on a fan curve."""
    if not curve:
        return 0
    if temp <= curve[0][0]:
        return curve[0][1]
    if temp >= curve[-1][0]:
        return curve[-1][1]
    for i in range(len(curve) - 1):
        t1, d1 = curve[i]
        t2, d2 = curve[i + 1]
        if t1 <= temp <= t2:
            frac = (temp - t1) / (t2 - t1) if t2 != t1 else 0
            return int(d1 + frac * (d2 - d1))
    return curve[-1][1]


# ═══ Renderer ══════════════════════════════════════════════════

def render_display(layout, stats, unit="C"):
    """Render a 640x640 display image from layout + stats."""
    bg_color = layout.get("bg", "#0a0a0f")
    img = Image.new("RGB", (LCD, LCD), bg_color)

    # Background image
    bg_path = layout.get("bg_image")
    if bg_path and os.path.isfile(bg_path):
        try:
            bg = Image.open(bg_path).resize((LCD, LCD), Image.LANCZOS).convert("RGB")
            img.paste(bg)
        except Exception:
            pass

    draw = ImageDraw.Draw(img)

    temp = stats.get("temp")
    if unit == "F" and temp is not None:
        temp = c2f(temp)

    for el in layout.get("elements", []):
        _render_element(draw, el, temp, stats, unit)

    return img


def _render_element(draw, el, temp, stats, unit):
    t = el["type"]
    x, y = el["x"], el["y"]
    color = el.get("color", "#ffffff")
    rgb = hex2rgb(color) if isinstance(color, str) else tuple(color) if isinstance(color, (list, tuple)) else (255, 255, 255)

    if t in TEXT_TYPES:
        sz = el.get("size", 28)
        bold = el.get("bold", False)
        font = get_font(sz, bold)

        if t == "temp":
            txt = f"{temp:.0f}" if temp is not None else "--"
        elif t == "temp_unit":
            txt = f"\u00b0{'F' if unit == 'F' else 'C'}"
        elif t == "pump_val":
            v = stats.get("pump")
            txt = str(v) if v is not None else "--"
        elif t == "fan_val":
            v = stats.get("fan")
            txt = str(v) if v is not None else "--"
        else:
            txt = el.get("text", "")

        draw.text((x, y), txt, fill=rgb, font=font, anchor="mm")

    elif t == "arc":
        r = el.get("radius", 280)
        w = el.get("width", 6)
        start = el.get("start", 135)
        sweep = el.get("sweep", 270)
        bbox = [x - r, y - r, x + r, y + r]
        draw.arc(bbox, start=start, end=start + sweep, fill=rgb, width=w)

    elif t == "ring":
        r = el.get("radius", 280)
        w = el.get("width", 4)
        draw.ellipse([x - r, y - r, x + r, y + r], outline=rgb, width=w)

    elif t == "line":
        ln = el.get("length", 200)
        w = el.get("width", 2)
        draw.line([(x - ln // 2, y), (x + ln // 2, y)], fill=rgb, width=w)


def render_thumb(layout, stats, size=60, unit="C"):
    """Small circular thumbnail of a layout."""
    img = render_display(layout, stats, unit)
    img = img.resize((size, size), Image.LANCZOS)
    img = img.convert("RGBA")
    m = circ_mask(size)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(img, (0, 0), m)
    return out


# ═══ App ═══════════════════════════════════════════════════════

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Kraken LCD")
        self.resizable(False, False)
        self.configure(bg=BG)

        self.selected_file = None
        self.tk_preview = None
        self.hist_thumbs = []
        self.preset_thumbs = []
        self.tab = "image"
        self.editing = False
        self.live = False
        self.drag_el = None
        self.drag_off = (0, 0)
        self.selected_el_idx = None

        # Snap
        self.snap_on = True
        self.snap_level = 1  # 0=Fine, 1=Normal, 2=Coarse

        # Undo
        self._undo_stack = []
        self._edit_snapshot = None

        # GIF animation
        self._gif_frames = []
        self._gif_durations = []
        self._gif_idx = 0
        self._gif_after_id = None

        # Prefs
        p = jload(PREFS_FILE, {})
        self.accent = p.get("accent", ACCENT)
        self.unit = p.get("unit", "C")
        self.preset_idx = p.get("preset", 0)
        self.fan_preset_idx = p.get("fan_preset", 3)  # default: Balanced
        self.pump_preset_idx = p.get("pump_preset", 2)  # default: Balanced
        self.close_to_tray = p.get("close_to_tray", True)
        self.start_minimized = p.get("start_minimized", False)
        self.start_with_windows = p.get("start_with_windows", False)

        self.live_interval = p.get("live_interval", 10)
        self.lcd_keepalive = p.get("lcd_keepalive", True)
        self._last_apply_mode = p.get("last_apply_mode", "display")  # file/liquid/display
        print(f"[Init] Loaded last_apply_mode={self._last_apply_mode} from prefs (raw prefs: {p.get('last_apply_mode', 'MISSING')})")
        self._keepalive_stop = None
        self._keepalive_thread = None
        self._last_keepalive_time = time.time()
        # Restore last selected file
        lf = p.get("last_file")
        if lf and os.path.isfile(lf):
            self.selected_file = lf

        # Layout
        saved = jload(LAYOUT_FILE, None)
        if saved and "elements" in saved:
            self.layout = saved
        else:
            self.layout = PRESETS[self.preset_idx][1](self.accent)

        self.stats = {"temp": None, "pump": None, "fan": None, "pump_pct": None, "fan_pct": None}

        self._build()
        self._center()

        # System tray
        self._tray_icon = None
        self._setup_tray()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Start minimized only when launched from Windows startup (--startup flag)
        if self.start_minimized and HAS_TRAY and "--startup" in sys.argv:
            self.withdraw()

        if cam_running():
            self._status("NZXT CAM is running \u2014 close it first", RED)
        else:
            self._init_device()

    def _save_prefs(self):
        # Debounce: schedule a single write 500ms from now
        if hasattr(self, '_prefs_save_id') and self._prefs_save_id:
            self.after_cancel(self._prefs_save_id)
        self._prefs_save_id = self.after(500, self._flush_prefs)

    def _flush_prefs(self):
        self._prefs_save_id = None
        jsave(PREFS_FILE, {
            "accent": self.accent, "unit": self.unit, "preset": self.preset_idx,
            "fan_preset": self.fan_preset_idx,
            "pump_preset": self.pump_preset_idx,
            "close_to_tray": self.close_to_tray,
            "start_minimized": self.start_minimized,
            "start_with_windows": self.start_with_windows,

            "live_interval": self.live_interval,
            "lcd_keepalive": self.lcd_keepalive,
            "last_apply_mode": self._last_apply_mode,
            "last_file": self.selected_file,
        })

    def _save_layout(self):
        jsave(LAYOUT_FILE, self.layout)

    def _center(self):
        self.update_idletasks()
        x = (self.winfo_screenwidth() - self.winfo_width()) // 2
        y = (self.winfo_screenheight() - self.winfo_height()) // 2
        self.geometry(f"+{x}+{y}")

    # ── Build UI ───────────────────────────────────────────────

    def _build(self):
        self.root = tk.Frame(self, bg=BG, padx=20, pady=14)
        self.root.pack(fill="both", expand=True)
        self._build_header()
        self._build_tabs()
        self._build_canvas()

        # Fixed-height container for tab-specific content
        self.tab_content = tk.Frame(self.root, bg=BG)
        self.tab_content.pack(fill="x")

        self._build_file_label()       # NOT packed yet
        self._build_editor_toolbar()   # NOT packed yet
        self._build_el_list()          # NOT packed yet
        self._build_presets()          # NOT packed yet
        self._build_el_props()         # NOT packed yet
        self._build_display_settings() # NOT packed yet
        self._build_fan_settings()     # NOT packed yet
        self._build_shared_settings()  # ALWAYS packed
        self._build_history()          # NOT packed yet
        self._build_actions()          # ALWAYS packed
        self._build_status()           # ALWAYS packed

        # Measure tallest tab (display) to lock content frame height
        self._show_presets()
        self.ed_frame.pack(fill="x", pady=(0, 6))
        self.preset_frame.pack(fill="x", pady=(0, 8))
        self.disp_frame.pack(fill="x")
        self.update_idletasks()
        content_h = self.tab_content.winfo_reqheight()
        for w in self.tab_content.winfo_children():
            w.pack_forget()

        # Lock content frame to tallest tab height
        self.tab_content.configure(height=content_h)
        self.tab_content.pack_propagate(False)

        # Default tab
        self._switch_tab("image")

        # Freeze window size
        self.update_idletasks()
        self.geometry(f"{self.winfo_reqwidth()}x{self.winfo_reqheight()}")
        self.minsize(self.winfo_reqwidth(), self.winfo_reqheight())
        self.maxsize(self.winfo_reqwidth(), self.winfo_reqheight())

        # Keyboard bindings
        self.bind("<Control-z>", lambda e: self._undo())
        self.bind("<Delete>", lambda e: self._del_key())
        self.bind("<Up>", lambda e: self._nudge(0, -1))
        self.bind("<Down>", lambda e: self._nudge(0, 1))
        self.bind("<Left>", lambda e: self._nudge(-1, 0))
        self.bind("<Right>", lambda e: self._nudge(1, 0))
        self.bind("<Control-d>", lambda e: self._duplicate_element())
        self.bind("<Escape>", lambda e: self._cancel_edit())

    def _build_header(self):
        r = tk.Frame(self.root, bg=BG)
        r.pack(fill="x", pady=(0, 10))
        tk.Label(r, text="Kraken LCD", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 15)).pack(side="left")
        tk.Button(r, text="Reconnect", command=self._init_device,
                  bg=ELEV, fg=FG3, font=("Segoe UI", 9), relief="flat",
                  padx=8, pady=2, cursor="hand2",
                  activebackground=CARD, activeforeground=FG2).pack(side="right")
        gear = tk.Label(r, text="\u2699", bg=BG, fg=FG3, font=("Segoe UI", 14),
                        cursor="hand2")
        gear.pack(side="right", padx=(0, 8))
        gear.bind("<Button-1>", lambda e: self._open_settings())

    def _build_tabs(self):
        r = tk.Frame(self.root, bg=CARD)
        r.pack(fill="x", pady=(0, 12))
        self._tabs = {}
        for k, l in [("image", "Image"), ("liquid", "Liquid"), ("display", "Display"), ("fans", "Fans")]:
            b = tk.Label(r, text=l, bg=CARD, fg=FG3,
                         font=("Segoe UI Semibold", 10), padx=20, pady=7, cursor="hand2")
            b.pack(side="left", fill="x", expand=True)
            b.bind("<Button-1>", lambda e, k=k: self._switch_tab(k))
            self._tabs[k] = b

    def _build_canvas(self):
        self.cv = tk.Canvas(self.root, width=CANVAS, height=CANVAS, bg=BG,
                            highlightthickness=0, cursor="hand2")
        self.cv.pack(pady=(0, 4))
        self.cv.bind("<Button-1>", self._cv_click)
        self.cv.bind("<B1-Motion>", self._cv_drag)
        self.cv.bind("<ButtonRelease-1>", self._cv_release)
        self._draw_empty()

    def _build_file_label(self):
        self.file_var = tk.StringVar()
        self.file_lbl = tk.Label(self.tab_content, textvariable=self.file_var, bg=BG, fg=FG3,
                                  font=("Segoe UI", 9))
        # NOT packed — managed by _switch_tab

    def _build_editor_toolbar(self):
        self.ed_frame = tk.Frame(self.tab_content, bg=BG)
        # NOT packed — managed by _switch_tab

        # Top row: Edit/Done, Cancel, Undo, Snap, BG Image
        r1 = tk.Frame(self.ed_frame, bg=BG)
        r1.pack(fill="x", pady=(0, 6))
        r1.columnconfigure(4, weight=1)  # spacer pushes BG Image right

        self.edit_btn = tk.Label(r1, text="Edit Layout", bg=ELEV, fg=FG2,
                                  font=("Segoe UI", 9), padx=10, pady=3, cursor="hand2")
        self.edit_btn.grid(row=0, column=0)
        self.edit_btn.bind("<Button-1>", lambda e: self._toggle_edit())

        self.cancel_btn = tk.Label(r1, text="Cancel", bg="#2a1520", fg=RED,
                                    font=("Segoe UI", 9), padx=8, pady=3, cursor="hand2")
        self.cancel_btn.grid(row=0, column=1, padx=(6, 0))
        self.cancel_btn.bind("<Button-1>", lambda e: self._cancel_edit())
        self.cancel_btn.grid_remove()

        self.undo_btn = tk.Label(r1, text="Undo", bg=ELEV, fg=FG3,
                                  font=("Segoe UI", 9), padx=8, pady=3, cursor="hand2")
        self.undo_btn.grid(row=0, column=2, padx=(6, 0))
        self.undo_btn.bind("<Button-1>", lambda e: self._undo())
        self.undo_btn.grid_remove()

        self.snap_btn = tk.Label(r1, text="Snap: Normal", bg=ELEV, fg=GREEN,
                                  font=("Segoe UI", 9), padx=8, pady=3, cursor="hand2")
        self.snap_btn.grid(row=0, column=3, padx=(6, 0))
        self.snap_btn.bind("<Button-1>", lambda e: self._cycle_snap())

        self.bg_img_btn = tk.Label(r1, text="BG Image", bg=ELEV, fg=FG3,
                                    font=("Segoe UI", 9), padx=8, pady=3, cursor="hand2")
        self.bg_img_btn.grid(row=0, column=5, sticky="e")
        self.bg_img_btn.bind("<Button-1>", lambda e: self._pick_bg_image())

        # Add element row (hidden until edit mode)
        self.add_frame = tk.Frame(self.ed_frame, bg=BG)
        # NOT packed — shown on edit toggle

        add_items = [("Temp", "temp"), ("Unit", "temp_unit"), ("Pump", "pump_val"),
                     ("Fan", "fan_val"), ("Label", "label"), ("Arc", "arc"),
                     ("Ring", "ring"), ("Line", "line")]
        tk.Label(self.add_frame, text="Add:", bg=BG, fg=FG3,
                 font=("Segoe UI", 9)).pack(side="left")
        for label, etype in add_items:
            b = tk.Label(self.add_frame, text=label, bg=ELEV, fg=FG3,
                         font=("Segoe UI", 8), padx=6, pady=2, cursor="hand2")
            b.pack(side="left", padx=1)
            b.bind("<Button-1>", lambda e, t=etype: self._add_element(t))

        self.dup_btn = tk.Label(self.add_frame, text="Dup", bg="#1a2a20", fg=WARN,
                                 font=("Segoe UI", 8), padx=6, pady=2, cursor="hand2")
        self.dup_btn.pack(side="right", padx=(0, 2))
        self.dup_btn.bind("<Button-1>", lambda e: self._duplicate_element())

        self.del_btn = tk.Label(self.add_frame, text="Del", bg="#3a1520", fg=RED,
                                 font=("Segoe UI", 8), padx=6, pady=2, cursor="hand2")
        self.del_btn.pack(side="right")
        self.del_btn.bind("<Button-1>", lambda e: self._del_element())

    def _build_el_list(self):
        self.el_list_frame = tk.Frame(self.tab_content, bg=BG)
        # NOT packed — managed by _toggle_edit

    def _build_presets(self):
        self.preset_frame = tk.Frame(self.tab_content, bg=BG)
        # NOT packed — managed by _switch_tab

    def _build_el_props(self):
        """Element property controls (shown when element selected in edit mode)."""
        self.props_frame = tk.Frame(self.tab_content, bg=BG)
        # NOT packed — managed by _show_props

        border = tk.Frame(self.props_frame, bg=BORDER)
        border.pack(fill="x")
        card = tk.Frame(border, bg=CARD, padx=12, pady=8)
        card.pack(fill="x", padx=1, pady=1)
        card.columnconfigure(0, weight=1)

        # Row 0: Title + z-order
        r0 = tk.Frame(card, bg=CARD)
        r0.grid(row=0, column=0, sticky="ew")
        self.prop_title = tk.Label(r0, text="Element", bg=CARD, fg=FG2,
                                    font=("Segoe UI Semibold", 9))
        self.prop_title.pack(side="left")
        zf = tk.Frame(r0, bg=CARD)
        zf.pack(side="right")
        self.z_up_btn = tk.Label(zf, text="\u25b2", bg=ELEV, fg=FG3, font=("Segoe UI", 8),
                                  padx=4, cursor="hand2")
        self.z_up_btn.pack(side="left", padx=1)
        self.z_up_btn.bind("<Button-1>", lambda e: self._move_element(1))
        self.z_down_btn = tk.Label(zf, text="\u25bc", bg=ELEV, fg=FG3, font=("Segoe UI", 8),
                                    padx=4, cursor="hand2")
        self.z_down_btn.pack(side="left", padx=1)
        self.z_down_btn.bind("<Button-1>", lambda e: self._move_element(-1))

        # Row 1: Size / Radius / Length
        r1 = tk.Frame(card, bg=CARD)
        r1.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.prop_size_label = tk.Label(r1, text="Size", bg=CARD, fg=FG3, font=("Segoe UI", 9))
        self.prop_size_label.pack(side="left")
        self.prop_size_var = tk.IntVar(value=28)
        self.prop_size = tk.Scale(r1, from_=10, to=220, variable=self.prop_size_var,
                                   orient="horizontal", showvalue=True, length=140,
                                   bg=CARD, fg=FG, troughcolor="#3a3a50",
                                   highlightthickness=0, sliderrelief="flat", bd=0,
                                   font=("Segoe UI", 8),
                                   command=lambda v: self._on_prop_change())
        self.prop_size.pack(side="right")
        self.prop_size.bind("<ButtonPress-1>", lambda e: self._push_undo(), add="+")

        # Row 2: Color + Bold
        r2 = tk.Frame(card, bg=CARD)
        r2.grid(row=2, column=0, sticky="ew", pady=(2, 0))
        tk.Label(r2, text="Color", bg=CARD, fg=FG3, font=("Segoe UI", 9)).pack(side="left")
        self.prop_bold_btn = tk.Label(r2, text="B", bg=ELEV, fg=FG3,
                                       font=("Segoe UI", 9, "bold"), padx=6, pady=1, cursor="hand2")
        self.prop_bold_btn.pack(side="right", padx=(4, 0))
        self.prop_bold_btn.bind("<Button-1>", lambda e: self._toggle_bold())
        self.prop_color_swatch = tk.Frame(r2, bg="#fff", width=20, height=20, cursor="hand2")
        self.prop_color_swatch.pack(side="right", padx=(0, 4))
        self.prop_color_swatch.pack_propagate(False)
        self.prop_color_swatch.bind("<Button-1>", lambda e: self._pick_el_color())

        # Row 3: Text (optional — grid_remove by default)
        self.prop_text_row = tk.Frame(card, bg=CARD)
        self.prop_text_row.grid(row=3, column=0, sticky="ew", pady=(2, 0))
        tk.Label(self.prop_text_row, text="Text", bg=CARD, fg=FG3, font=("Segoe UI", 9)).pack(side="left")
        self.prop_text_var = tk.StringVar()
        self.prop_text = tk.Entry(self.prop_text_row, textvariable=self.prop_text_var, bg=ELEV, fg=FG,
                                   font=("Segoe UI", 9), insertbackground=FG, relief="flat", width=15)
        self.prop_text.pack(side="right")
        self.prop_text.bind("<Return>", lambda e: self._on_prop_change())
        self.prop_text.bind("<FocusOut>", lambda e: self._on_prop_change())
        self.prop_text.bind("<FocusIn>", lambda e: self._push_undo())
        self.prop_text_row.grid_remove()

        # Row 4: Width (optional — grid_remove by default)
        self.prop_width_row = tk.Frame(card, bg=CARD)
        self.prop_width_row.grid(row=4, column=0, sticky="ew", pady=(2, 0))
        tk.Label(self.prop_width_row, text="Width", bg=CARD, fg=FG3, font=("Segoe UI", 9)).pack(side="left")
        self.prop_width_var = tk.IntVar(value=4)
        self.prop_width = tk.Scale(self.prop_width_row, from_=1, to=30, variable=self.prop_width_var,
                                    orient="horizontal", showvalue=True, length=140,
                                    bg=CARD, fg=FG, troughcolor="#3a3a50",
                                    highlightthickness=0, sliderrelief="flat", bd=0,
                                    font=("Segoe UI", 8),
                                    command=lambda v: self._on_prop_change())
        self.prop_width.pack(side="right")
        self.prop_width.bind("<ButtonPress-1>", lambda e: self._push_undo(), add="+")
        self.prop_width_row.grid_remove()

    def _build_display_settings(self):
        self.disp_frame = tk.Frame(self.tab_content, bg=BG)
        # NOT packed — managed by _switch_tab / _toggle_edit

        card = tk.Frame(self.disp_frame, bg=BORDER)
        card.pack(fill="x", pady=(0, 8))
        inner = tk.Frame(card, bg=CARD, padx=14, pady=10)
        inner.pack(fill="x", padx=1, pady=1)

        # Accent color
        r = tk.Frame(inner, bg=CARD)
        r.pack(fill="x", pady=(0, 8))
        tk.Label(r, text="Accent", bg=CARD, fg=FG2, font=("Segoe UI", 10)).pack(side="left")
        cf = tk.Frame(r, bg=CARD)
        cf.pack(side="right")
        presets = ["#6e56cf", "#e5484d", "#30a46c", "#e5a200", "#0091ff", "#ff6bea", "#ffffff"]
        self._accent_btns = []
        for c in presets:
            b = tk.Frame(cf, bg=c, width=20, height=20, cursor="hand2",
                         highlightthickness=2, highlightbackground=CARD)
            b.pack(side="left", padx=1)
            b.pack_propagate(False)
            b.bind("<Button-1>", lambda e, col=c: self._set_accent(col))
            self._accent_btns.append((b, c))
        plus = tk.Label(cf, text="+", bg=ELEV, fg=FG3, font=("Segoe UI", 9),
                         width=2, cursor="hand2")
        plus.pack(side="left", padx=(3, 0))
        plus.bind("<Button-1>", lambda e: self._pick_accent())

        # BG color
        r2 = tk.Frame(inner, bg=CARD)
        r2.pack(fill="x", pady=(0, 8))
        tk.Label(r2, text="Background", bg=CARD, fg=FG2, font=("Segoe UI", 10)).pack(side="left")
        bgf = tk.Frame(r2, bg=CARD)
        bgf.pack(side="right")
        bgs = ["#0a0a0f", "#080810", "#060610", "#020208", "#0f1923", "#0a1a0f"]
        self._bg_btns = []
        for c in bgs:
            b = tk.Frame(bgf, bg=c, width=20, height=20, cursor="hand2",
                         highlightthickness=2, highlightbackground=CARD)
            b.pack(side="left", padx=1)
            b.pack_propagate(False)
            b.bind("<Button-1>", lambda e, col=c: self._set_bg(col))
            self._bg_btns.append((b, c))
        plus2 = tk.Label(bgf, text="+", bg=ELEV, fg=FG3, font=("Segoe UI", 9),
                          width=2, cursor="hand2")
        plus2.pack(side="left", padx=(3, 0))
        plus2.bind("<Button-1>", lambda e: self._pick_bg_color())

        # Unit toggle
        r3 = tk.Frame(inner, bg=CARD)
        r3.pack(fill="x", pady=(0, 8))
        tk.Label(r3, text="Unit", bg=CARD, fg=FG2, font=("Segoe UI", 10)).pack(side="left")
        uf = tk.Frame(r3, bg=CARD)
        uf.pack(side="right")
        self._unit_btns = {}
        for u in ["C", "F"]:
            b = tk.Label(uf, text=f"\u00b0{u}", bg=ELEV, fg=FG3,
                         font=("Segoe UI", 10), padx=10, pady=2, cursor="hand2")
            b.pack(side="left", padx=1)
            b.bind("<Button-1>", lambda e, u=u: self._set_unit(u))
            self._unit_btns[u] = b

        # Live toggle
        r4 = tk.Frame(inner, bg=CARD)
        r4.pack(fill="x")
        tk.Label(r4, text="Live update", bg=CARD, fg=FG2, font=("Segoe UI", 10)).pack(side="left")
        tk.Label(r4, text="(every 10s)", bg=CARD, fg=FG3, font=("Segoe UI", 8)).pack(side="left", padx=(4, 0))
        self.live_btn = tk.Label(r4, text="OFF", bg=ELEV, fg=FG3,
                                  font=("Segoe UI Semibold", 9), padx=10, pady=2, cursor="hand2")
        self.live_btn.pack(side="right")
        self.live_btn.bind("<Button-1>", lambda e: self._toggle_live())

        self._update_accent_ui()
        self._update_bg_ui()
        self._update_unit_ui()

    def _build_fan_settings(self):
        self.fan_frame = tk.Frame(self.tab_content, bg=BG)
        # NOT packed — managed by _switch_tab

        # ── Pump presets ──
        pcard = tk.Frame(self.fan_frame, bg=BORDER)
        pcard.pack(fill="x", pady=(0, 6))
        pinner = tk.Frame(pcard, bg=CARD, padx=14, pady=8)
        pinner.pack(fill="x", padx=1, pady=1)

        tk.Label(pinner, text="Pump", bg=CARD, fg=FG2,
                 font=("Segoe UI Semibold", 10)).pack(anchor="w", pady=(0, 6))

        self._pump_preset_rows = []
        for i, pp in enumerate(PUMP_PRESETS):
            row = tk.Frame(pinner, bg=CARD, cursor="hand2", padx=8, pady=3)
            row.pack(fill="x", pady=1)

            is_sel = (i == self.pump_preset_idx)
            bg_c = ACCENT if is_sel else CARD

            name_lbl = tk.Label(row, text=pp["name"], bg=bg_c, fg="#fff" if is_sel else FG,
                                font=("Segoe UI Semibold", 9), anchor="w", width=14)
            name_lbl.pack(side="left")

            curve = pp.get("curve")
            lo = curve[0][1] if curve else pp.get("fixed", 100)
            hi = curve[-1][1] if curve else pp.get("fixed", 100)

            bar_frame = tk.Frame(row, bg="#1a1a28", width=60, height=8)
            bar_frame.pack(side="left", padx=(8, 0))
            bar_frame.pack_propagate(False)
            bar_fill = tk.Frame(bar_frame, bg=self.accent if is_sel else FG3,
                                width=max(4, int(60 * hi / 100)), height=8)
            bar_fill.place(x=0, y=0)

            range_lbl = tk.Label(row, text=f"{lo}-{hi}%" if lo != hi else f"{hi}%",
                                 bg=bg_c, fg=FG3 if not is_sel else "#ccc",
                                 font=("Segoe UI", 8), width=8)
            range_lbl.pack(side="left", padx=(6, 0))

            desc_lbl = tk.Label(row, text=pp["desc"], bg=bg_c, fg=FG3,
                                font=("Segoe UI", 7), anchor="e")
            desc_lbl.pack(side="right")

            for widget in [row, name_lbl, range_lbl, desc_lbl, bar_frame]:
                widget.bind("<Button-1>", lambda e, idx=i: self._select_pump_preset(idx))

            self._pump_preset_rows.append({
                "row": row, "name": name_lbl, "range": range_lbl,
                "desc": desc_lbl, "bar_frame": bar_frame, "bar_fill": bar_fill,
            })

        # ── Fan presets ──
        fcard = tk.Frame(self.fan_frame, bg=BORDER)
        fcard.pack(fill="x", pady=(0, 6))
        finner = tk.Frame(fcard, bg=CARD, padx=14, pady=8)
        finner.pack(fill="x", padx=1, pady=1)

        tk.Label(finner, text="Fan", bg=CARD, fg=FG2,
                 font=("Segoe UI Semibold", 10)).pack(anchor="w", pady=(0, 6))

        self._fan_preset_rows = []
        for i, fp in enumerate(FAN_PRESETS):
            row = tk.Frame(finner, bg=CARD, cursor="hand2", padx=8, pady=3)
            row.pack(fill="x", pady=1)

            is_sel = (i == self.fan_preset_idx)
            bg_c = ACCENT if is_sel else CARD

            name_lbl = tk.Label(row, text=fp["name"], bg=bg_c, fg="#fff" if is_sel else FG,
                                font=("Segoe UI Semibold", 9), anchor="w", width=14)
            name_lbl.pack(side="left")

            curve = fp.get("curve")
            lo = curve[0][1] if curve else fp.get("fixed", 100)
            hi = curve[-1][1] if curve else fp.get("fixed", 100)

            bar_frame = tk.Frame(row, bg="#1a1a28", width=60, height=8)
            bar_frame.pack(side="left", padx=(8, 0))
            bar_frame.pack_propagate(False)
            bar_fill = tk.Frame(bar_frame, bg=self.accent if is_sel else FG3,
                                width=max(4, int(60 * hi / 100)), height=8)
            bar_fill.place(x=0, y=0)

            range_lbl = tk.Label(row, text=f"{lo}-{hi}%" if lo != hi else f"{hi}%",
                                 bg=bg_c, fg=FG3 if not is_sel else "#ccc",
                                 font=("Segoe UI", 8), width=8)
            range_lbl.pack(side="left", padx=(6, 0))

            desc_lbl = tk.Label(row, text=fp["desc"], bg=bg_c, fg=FG3,
                                font=("Segoe UI", 7), anchor="e")
            desc_lbl.pack(side="right")

            for widget in [row, name_lbl, range_lbl, desc_lbl, bar_frame]:
                widget.bind("<Button-1>", lambda e, idx=i: self._select_fan_preset(idx))

            self._fan_preset_rows.append({
                "row": row, "name": name_lbl, "range": range_lbl,
                "desc": desc_lbl, "bar_frame": bar_frame, "bar_fill": bar_fill,
            })

    def _update_fan_ui(self):
        for i, widgets in enumerate(self._fan_preset_rows):
            fp = FAN_PRESETS[i]
            is_sel = (i == self.fan_preset_idx)
            bg_c = ACCENT if is_sel else CARD

            widgets["row"].config(bg=bg_c)
            widgets["name"].config(bg=bg_c, fg="#fff" if is_sel else FG)
            widgets["range"].config(bg=bg_c, fg="#ccc" if is_sel else FG3)
            widgets["desc"].config(bg=bg_c)
            widgets["bar_fill"].config(bg=self.accent if is_sel else FG3)

    def _draw_fan_curve(self):
        """Draw both pump and fan curves overlaid in the canvas."""
        self.cv.delete("all")
        s = CANVAS
        pad = 35

        self.cv.create_rectangle(0, 0, s, s, fill=CARD, outline="")
        self.cv.create_oval(2, 2, s - 2, s - 2, outline=BORDER, width=1)

        gx, gy = pad, pad
        gw = s - 2 * pad
        gh = s - 2 * pad
        t_min, t_max = 20, 55

        # Axes
        self.cv.create_line(gx, gy + gh, gx + gw, gy + gh, fill=FG3, width=1)
        self.cv.create_line(gx, gy, gx, gy + gh, fill=FG3, width=1)

        for pct in [25, 50, 75, 100]:
            y = gy + gh - (pct / 100) * gh
            self.cv.create_line(gx, y, gx + gw, y, fill="#1a1a28", dash=(2, 4))
            self.cv.create_text(gx - 4, y, text=f"{pct}", fill=FG3,
                                font=("Segoe UI", 6), anchor="e")

        for temp in [25, 30, 35, 40, 45, 50]:
            x = gx + ((temp - t_min) / (t_max - t_min)) * gw
            self.cv.create_line(x, gy, x, gy + gh, fill="#1a1a28", dash=(2, 4))
            self.cv.create_text(x, gy + gh + 10, text=f"{temp}\u00b0",
                                fill=FG3, font=("Segoe UI", 6))

        self.cv.create_text(gx + gw / 2, s - 6, text="Liquid Temp (\u00b0C)",
                            fill=FG3, font=("Segoe UI", 7))
        self.cv.create_text(10, gy + gh / 2, text="Duty %",
                            fill=FG3, font=("Segoe UI", 7), angle=90)

        # Draw both curves
        pump_color = GREEN
        fan_color = self.accent
        curves_to_draw = [
            (PUMP_PRESETS[self.pump_preset_idx], pump_color, "Pump"),
            (FAN_PRESETS[self.fan_preset_idx], fan_color, "Fan"),
        ]

        temp_now = self.stats.get("temp")
        legend_y = gy + 4

        for preset, color, label in curves_to_draw:
            curve = preset.get("curve")
            if curve:
                points = []
                for temp, duty in curve:
                    x = gx + ((temp - t_min) / (t_max - t_min)) * gw
                    y = gy + gh - (duty / 100) * gh
                    points.append((x, y))
                for j in range(len(points) - 1):
                    self.cv.create_line(points[j][0], points[j][1],
                                        points[j + 1][0], points[j + 1][1],
                                        fill=color, width=2)
                for x, y in points:
                    self.cv.create_oval(x - 2, y - 2, x + 2, y + 2,
                                        fill=color, outline="")
                if temp_now is not None:
                    duty_now = _interp_duty(curve, temp_now)
                    mx = gx + ((temp_now - t_min) / (t_max - t_min)) * gw
                    my = gy + gh - (duty_now / 100) * gh
                    mx = max(gx, min(gx + gw, mx))
                    self.cv.create_oval(mx - 4, my - 4, mx + 4, my + 4,
                                        fill="#fff", outline=color, width=2)
            else:
                duty = preset.get("fixed", 100)
                y = gy + gh - (duty / 100) * gh
                self.cv.create_line(gx, y, gx + gw, y, fill=color, width=2, dash=(4, 4))

            # Legend
            self.cv.create_rectangle(gx + gw - 60, legend_y, gx + gw - 48, legend_y + 8,
                                      fill=color, outline="")
            self.cv.create_text(gx + gw - 44, legend_y + 4,
                                text=f"{label}: {preset['name']}", fill=FG2,
                                font=("Segoe UI", 7), anchor="w")
            legend_y += 14

        # Temp marker label
        if temp_now is not None:
            self.cv.create_text(gx + 4, gy + gh - 4,
                                text=f"{temp_now:.0f}\u00b0C now", fill=FG3,
                                font=("Segoe UI", 7), anchor="sw")

    def _update_pump_ui(self):
        for i, widgets in enumerate(self._pump_preset_rows):
            is_sel = (i == self.pump_preset_idx)
            bg_c = ACCENT if is_sel else CARD
            widgets["row"].config(bg=bg_c)
            widgets["name"].config(bg=bg_c, fg="#fff" if is_sel else FG)
            widgets["range"].config(bg=bg_c, fg="#ccc" if is_sel else FG3)
            widgets["desc"].config(bg=bg_c)
            widgets["bar_fill"].config(bg=self.accent if is_sel else FG3)

    def _select_fan_preset(self, idx):
        self.fan_preset_idx = idx
        self._save_prefs()
        self._update_fan_ui()
        self._draw_fan_curve()

    def _select_pump_preset(self, idx):
        self.pump_preset_idx = idx
        self._save_prefs()
        self._update_pump_ui()
        self._draw_fan_curve()

    def _apply_fans(self):
        fp = FAN_PRESETS[self.fan_preset_idx]
        pp = PUMP_PRESETS[self.pump_preset_idx]

        def work():
            errors = []
            # Apply fan curve
            curve = fp.get("curve")
            if curve:
                args = []
                for t, d in curve:
                    args.extend([str(t), str(d)])
                ok, _, err = lctl("set", "fan", "speed", *args)
            else:
                duty = fp.get("fixed", 100)
                ok, _, err = lctl("set", "fan", "speed",
                                  "25", str(duty), "50", str(duty))
            if not ok:
                errors.append(f"Fan: {err}")

            # Apply pump curve
            curve = pp.get("curve")
            if curve:
                args = []
                for t, d in curve:
                    args.extend([str(t), str(d)])
                ok, _, err = lctl("set", "pump", "speed", *args)
            else:
                duty = pp.get("fixed", 100)
                ok, _, err = lctl("set", "pump", "speed",
                                  "25", str(duty), "50", str(duty))
            if not ok:
                errors.append(f"Pump: {err}")

            if errors:
                self.after(0, lambda: self._status("; ".join(errors), RED))
            else:
                self.after(0, lambda: self._status(
                    f"Pump: {pp['name']} \u2022 Fan: {fp['name']}", GREEN))

        self._run_bg("Applying...", work)

    def _build_shared_settings(self):
        card = tk.Frame(self.root, bg=BORDER)
        card.pack(fill="x", pady=(0, 8))
        inner = tk.Frame(card, bg=CARD, padx=14, pady=10)
        inner.pack(fill="x", padx=1, pady=1)
        self.shared_card = card

        # Brightness
        r = tk.Frame(inner, bg=CARD)
        r.pack(fill="x", pady=(0, 6))
        tk.Label(r, text="Brightness", bg=CARD, fg=FG2, font=("Segoe UI", 10)).pack(side="left")
        self.brt_lbl = tk.Label(r, text="80%", bg=CARD, fg=FG,
                                 font=("Segoe UI Semibold", 10), width=4, anchor="e")
        self.brt_lbl.pack(side="right")
        self.brt_var = tk.DoubleVar(value=80)
        self.brt_scale = tk.Scale(r, from_=0, to=100, variable=self.brt_var,
                                   orient="horizontal", showvalue=False, length=170,
                                   bg=CARD, fg=FG, troughcolor="#3a3a50",
                                   activebackground=WHITE, highlightthickness=0,
                                   sliderrelief="flat", bd=0,
                                   command=lambda v: self.brt_lbl.config(text=f"{int(float(v))}%"))
        self.brt_scale.pack(side="right", padx=(10, 6))

        # Rotation
        r2 = tk.Frame(inner, bg=CARD)
        r2.pack(fill="x")
        tk.Label(r2, text="Rotation", bg=CARD, fg=FG2, font=("Segoe UI", 10)).pack(side="left")
        sf = tk.Frame(r2, bg=CARD)
        sf.pack(side="right")
        self.rot_var = tk.StringVar(value="0")
        self._rot_btns = []
        for d in ["0", "90", "180", "270"]:
            b = tk.Label(sf, text=f"{d}\u00b0", bg=ELEV, fg=FG3,
                         font=("Segoe UI", 9), padx=9, pady=3, cursor="hand2")
            b.pack(side="left", padx=1)
            b.bind("<Button-1>", lambda e, d=d: self._set_rot(d))
            self._rot_btns.append((b, d))
        self._update_rot_ui()

    def _build_history(self):
        self.hist_frame = tk.Frame(self.tab_content, bg=BG)
        # NOT packed — managed by _switch_tab
        self._refresh_hist()

    def _build_actions(self):
        r = tk.Frame(self.root, bg=BG)
        r.pack(fill="x", pady=(0, 8))
        r.columnconfigure(0, weight=1)
        r.columnconfigure(1, weight=2)
        self.browse_btn = tk.Button(r, text="Browse", command=self._browse,
                                     bg=ELEV, fg=FG2, font=("Segoe UI", 10),
                                     relief="flat", pady=8, cursor="hand2",
                                     activebackground=CARD, activeforeground=FG)
        self.browse_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.action_btn = tk.Button(r, text="Upload", command=self._do_action,
                                     bg=ACCENT, fg="#fff", font=("Segoe UI Semibold", 10),
                                     relief="flat", pady=8, cursor="hand2",
                                     disabledforeground="#444",
                                     activebackground=ACCENT2, activeforeground="#fff")
        self.action_btn.grid(row=0, column=1, sticky="ew", padx=(5, 0))

    def _build_status(self):
        r = tk.Frame(self.root, bg=BG)
        r.pack(fill="x")
        self.st_dot = tk.Label(r, text="\u25cf", bg=BG, fg=FG3, font=("Segoe UI", 7))
        self.st_dot.pack(side="left", padx=(0, 5))
        self.st_var = tk.StringVar(value="Starting...")
        self.st_lbl = tk.Label(r, textvariable=self.st_var, bg=BG, fg=FG3,
                                font=("Segoe UI", 9), anchor="w")
        self.st_lbl.pack(side="left")
        # Shortcut hint
        self.hint_lbl = tk.Label(r, text="", bg=BG, fg=FG3, font=("Segoe UI", 7), anchor="e")
        self.hint_lbl.pack(side="right")

    # ── Tab switching ──────────────────────────────────────────

    def _switch_tab(self, tab):
        self._stop_gif()
        if self.editing:
            self._toggle_edit()
        self.tab = tab
        for k, b in self._tabs.items():
            b.config(bg=ACCENT if k == tab else CARD, fg="#fff" if k == tab else FG3)

        # Hide all tab-specific widgets
        for w in self.tab_content.winfo_children():
            w.pack_forget()

        self.hint_lbl.config(text="")

        if tab == "image":
            self.file_lbl.pack(fill="x", pady=(0, 8))
            self.hist_frame.pack(fill="x", pady=(0, 8))
            self.browse_btn.config(state="normal")
            self.action_btn.config(text="Apply",
                                    state="normal" if self.selected_file else "disabled")
            if self.selected_file and os.path.isfile(self.selected_file):
                nm = Path(self.selected_file).name
                self.file_var.set(nm if len(nm) <= 42 else nm[:39] + "...")
            else:
                self.file_var.set("")
            self._show_file_preview()
        elif tab == "liquid":
            self.browse_btn.config(state="disabled")
            self.action_btn.config(text="Apply", state="normal")
            self._show_liquid_preview()
        elif tab == "display":
            self.ed_frame.pack(fill="x", pady=(0, 6))
            self._show_presets()
            self.preset_frame.pack(fill="x", pady=(0, 8))
            self.disp_frame.pack(fill="x")
            self.browse_btn.config(state="disabled")
            self.action_btn.config(text="Apply", state="normal")
            self._render_display_preview()
            self._fetch_stats(callback=self._render_display_preview)
            self.hint_lbl.config(text="Ctrl+Z undo \u2022 Del \u2022 Ctrl+D dup \u2022 Arrows nudge")
        elif tab == "fans":
            self.fan_frame.pack(fill="x")
            self.browse_btn.config(state="disabled")
            self.action_btn.config(text="Apply", state="normal")
            self._draw_fan_curve()
            self._fetch_stats(callback=self._draw_fan_curve)

    # ── Canvas drawing ─────────────────────────────────────────

    def _draw_empty(self):
        self.cv.delete("all")
        s = CANVAS
        self.cv.create_oval(2, 2, s - 2, s - 2, outline=BORDER, width=2, fill=CARD)
        self.cv.create_text(s // 2, s // 2, text="No preview", fill=FG3,
                            font=("Segoe UI", 10))

    def _show_circular(self, pil_img):
        self._stop_gif()
        img = pil_img.resize((CANVAS, CANVAS), Image.LANCZOS).convert("RGBA")
        m = circ_mask(CANVAS)
        out = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
        out.paste(img, (0, 0), m)
        self.tk_preview = ImageTk.PhotoImage(out)
        self.cv.delete("all")
        self.cv.create_image(CANVAS // 2, CANVAS // 2, image=self.tk_preview)

    def _show_file_preview(self):
        self._stop_gif()
        if self.selected_file and os.path.isfile(self.selected_file):
            ext = Path(self.selected_file).suffix.lower()
            if ext == ".gif":
                if self._load_gif_frames(self.selected_file):
                    return
            try:
                self._show_circular(Image.open(self.selected_file))
                return
            except Exception:
                pass
        self._draw_empty()

    def _show_liquid_preview(self):
        img = Image.new("RGB", (LCD, LCD), "#060612")
        d = ImageDraw.Draw(img)
        d.ellipse([80, 80, LCD - 80, LCD - 80], outline=(26, 48, 80), width=4)
        d.text((320, 280), "LIQUID", fill=(42, 96, 144), font=get_font(80, True), anchor="mm")
        d.text((320, 370), "Built-in display", fill=(26, 48, 80), font=get_font(30), anchor="mm")
        self._show_circular(img)

    def _fetch_stats(self, callback=None):
        tab_at_call = self.tab  # snapshot which tab requested this

        def work():
            stats = read_stats()
            def apply():
                self.stats = stats
                # Only fire callback if still on the same tab
                if callback and self.tab == tab_at_call:
                    callback()
            self.after(0, apply)
        threading.Thread(target=work, daemon=True).start()

    def _render_display_preview(self):
        img = render_display(self.layout, self.stats, self.unit)
        self._show_circular(img)

    # ── GIF animation ──────────────────────────────────────────

    def _load_gif_frames(self, path):
        self._stop_gif()
        try:
            gif = Image.open(path)
            if not hasattr(gif, "n_frames") or gif.n_frames <= 1:
                return False

            self._status(f"Loading GIF ({gif.n_frames} frames)...", WARN)
            self.update_idletasks()

            mask = circ_mask(CANVAS)
            frames = []
            durations = []
            for i, frame in enumerate(ImageSequence.Iterator(gif)):
                if i >= 200:
                    break
                f = frame.convert("RGBA").resize((CANVAS, CANVAS), Image.LANCZOS)
                out = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
                out.paste(f, (0, 0), mask)
                frames.append(ImageTk.PhotoImage(out))
                dur = frame.info.get("duration", 100)
                durations.append(max(dur, 20))

            if len(frames) <= 1:
                return False

            self._gif_frames = frames
            self._gif_durations = durations
            self._gif_idx = 0
            self._animate_gif()
            self._status(f"Ready \u2014 GIF ({len(frames)} frames)", GREEN)
            return True
        except Exception:
            return False

    def _animate_gif(self):
        if not self._gif_frames:
            return
        # Pause animation when window is hidden (minimized to tray)
        if not self.winfo_viewable():
            self._gif_after_id = self.after(500, self._animate_gif)
            return
        self.cv.delete("all")
        self.cv.create_image(CANVAS // 2, CANVAS // 2, image=self._gif_frames[self._gif_idx])
        dur = self._gif_durations[self._gif_idx]
        self._gif_idx = (self._gif_idx + 1) % len(self._gif_frames)
        self._gif_after_id = self.after(dur, self._animate_gif)

    def _stop_gif(self):
        if self._gif_after_id is not None:
            self.after_cancel(self._gif_after_id)
            self._gif_after_id = None
        # Explicitly delete PhotoImage refs to free memory
        for frame in self._gif_frames:
            try:
                del frame
            except Exception:
                pass
        self._gif_frames = []
        self._gif_durations = []
        self._gif_idx = 0

    # ── Editor ─────────────────────────────────────────────────

    def _toggle_edit(self):
        self.editing = not self.editing
        if self.editing:
            self._edit_snapshot = copy.deepcopy(self.layout)
            self._undo_stack.clear()

            self.edit_btn.config(text="Done", bg=GREEN, fg="#fff")
            self.cancel_btn.grid()
            self.undo_btn.grid()
            self.add_frame.pack(fill="x", pady=(4, 0))

            # Hide presets + display settings in edit mode
            self.preset_frame.pack_forget()
            self.disp_frame.pack_forget()

            # Show element list
            self.el_list_frame.pack(fill="x", pady=(2, 0))

            self._update_el_list()
            self._draw_editor()
        else:
            self.edit_btn.config(text="Edit Layout", bg=ELEV, fg=FG2)
            self.cancel_btn.grid_remove()
            self.undo_btn.grid_remove()
            self.add_frame.pack_forget()
            self.el_list_frame.pack_forget()
            self.props_frame.pack_forget()
            self.selected_el_idx = None

            # Re-show presets + display settings
            self._show_presets()
            self.preset_frame.pack(fill="x", pady=(0, 8))
            self.disp_frame.pack(fill="x")

            self._edit_snapshot = None
            self._save_layout()
            self._render_display_preview()

    def _cancel_edit(self):
        if not self.editing:
            return
        if self._edit_snapshot is not None:
            self.layout = self._edit_snapshot
            self._edit_snapshot = None
        self._undo_stack.clear()
        self._toggle_edit()  # exits edit mode, saves reverted layout

    def _cycle_snap(self):
        # Cycle: Fine → Normal → Coarse → Off → Fine ...
        if not self.snap_on:
            self.snap_on = True
            self.snap_level = 0
        else:
            self.snap_level += 1
            if self.snap_level >= len(SNAP_SIZES):
                self.snap_on = False

        if self.snap_on:
            name, _ = SNAP_SIZES[self.snap_level]
            self.snap_btn.config(text=f"Snap: {name}", fg=GREEN)
        else:
            self.snap_btn.config(text="Snap: Off", fg=FG3)

        if self.editing:
            self._draw_editor()

    def _draw_editor(self):
        """Draw the editor canvas with grid dots and elements with bounding boxes."""
        self.cv.delete("all")
        s = CANVAS

        # Background
        bg = self.layout.get("bg", "#0a0a0f")
        self.cv.create_rectangle(0, 0, s, s, fill=bg, outline="")

        # Circular boundary
        self.cv.create_oval(2, 2, s - 2, s - 2, outline="#333348", width=1, dash=(4, 4))

        # Grid dots (at GRID_VISUAL intervals, regardless of snap level)
        if self.snap_on:
            step = GRID_STEP
            if step > 0:
                for ix in range(step, s, step):
                    for iy in range(step, s, step):
                        self.cv.create_oval(ix - 1, iy - 1, ix + 1, iy + 1,
                                            fill="#1a1a2a", outline="")

        # Draw elements
        self._el_items = {}
        for i, el in enumerate(self.layout.get("elements", [])):
            cx = int(el["x"] * SCALE)
            cy = int(el["y"] * SCALE)
            t = el["type"]
            color = _color_str(el.get("color", "#ffffff"))
            tag = f"el_{i}"

            if t in TEXT_TYPES:
                sz = max(8, int(el.get("size", 28) * SCALE))
                if t == "temp":
                    txt = f"{self.stats.get('temp', 36):.0f}" if self.stats.get("temp") else "--"
                elif t == "temp_unit":
                    txt = f"\u00b0{self.unit}"
                elif t == "pump_val":
                    txt = str(self.stats.get("pump", "--"))
                elif t == "fan_val":
                    txt = str(self.stats.get("fan", "--"))
                else:
                    txt = el.get("text", "Text")

                weight = "bold" if el.get("bold") else "normal"
                self.cv.create_text(cx, cy, text=txt, fill=color,
                                    font=("Segoe UI", sz, weight), tags=(tag,))

            elif t == "arc":
                r = int(el.get("radius", 280) * SCALE)
                w = max(1, int(el.get("width", 6) * SCALE))
                start = el.get("start", 135)
                extent = el.get("sweep", 270)
                self.cv.create_arc(cx - r, cy - r, cx + r, cy + r,
                                   start=start, extent=extent,
                                   outline=color, width=w, style="arc", tags=(tag,))

            elif t == "ring":
                r = int(el.get("radius", 280) * SCALE)
                w = max(1, int(el.get("width", 4) * SCALE))
                self.cv.create_oval(cx - r, cy - r, cx + r, cy + r,
                                    outline=color, width=w, tags=(tag,))

            elif t == "line":
                ln = int(el.get("length", 200) * SCALE / 2)
                w = max(1, int(el.get("width", 2) * SCALE))
                self.cv.create_line(cx - ln, cy, cx + ln, cy,
                                    fill=color, width=w, tags=(tag,))

            self._el_items[i] = tag

            # Bounding box for ALL elements
            bbox = self.cv.bbox(tag)
            if bbox:
                p = 3
                is_sel = (i == self.selected_el_idx)
                outline_c = ACCENT if is_sel else "#282840"
                w = 2 if is_sel else 1
                dash = () if is_sel else (2, 3)
                self.cv.create_rectangle(bbox[0] - p, bbox[1] - p,
                                          bbox[2] + p, bbox[3] + p,
                                          outline=outline_c, width=w,
                                          dash=dash if dash else "",
                                          tags=("bbox",))

    def _update_el_list(self):
        """Update the element chip list below the add row."""
        for w in self.el_list_frame.winfo_children():
            w.destroy()
        elements = self.layout.get("elements", [])
        if not elements:
            return

        row = tk.Frame(self.el_list_frame, bg=BG)
        row.pack(fill="x")

        for i, el in enumerate(elements):
            t = el["type"]
            if t in LABEL_TYPES:
                name = el.get("text", EL_ABBR.get(t, "?"))[:6]
            else:
                name = EL_ABBR.get(t, t[:3].upper())

            is_sel = (i == self.selected_el_idx)
            bg_c = ACCENT if is_sel else "#1a1a28"
            fg_c = "#fff" if is_sel else FG3

            lbl = tk.Label(row, text=name, bg=bg_c, fg=fg_c,
                           font=("Segoe UI", 7), padx=3, pady=1, cursor="hand2")
            lbl.pack(side="left", padx=1)
            lbl.bind("<Button-1>", lambda e, idx=i: self._select_el_from_list(idx))

    def _select_el_from_list(self, idx):
        self.selected_el_idx = idx
        self._show_props(idx)
        self._update_el_list()
        self._draw_editor()

    # ── Canvas interaction ─────────────────────────────────────

    def _cv_click(self, event):
        if not self.editing:
            if self.tab == "image":
                self._browse()
            return

        # Find closest element
        items = self.cv.find_overlapping(event.x - 8, event.y - 8,
                                          event.x + 8, event.y + 8)
        clicked_idx = None
        for item in reversed(items):
            tags = self.cv.gettags(item)
            for tag in tags:
                if tag.startswith("el_"):
                    idx = int(tag.split("_")[1])
                    clicked_idx = idx
                    break
            if clicked_idx is not None:
                break

        if clicked_idx is not None:
            self.selected_el_idx = clicked_idx
            el = self.layout["elements"][clicked_idx]
            self.drag_el = clicked_idx
            self.drag_off = (event.x - int(el["x"] * SCALE),
                             event.y - int(el["y"] * SCALE))
            self._push_undo()  # save state before drag
            self._show_props(clicked_idx)
        else:
            self.selected_el_idx = None
            self.props_frame.pack_forget()

        self._update_el_list()
        self._draw_editor()

    def _cv_drag(self, event):
        if not self.editing or self.drag_el is None:
            return
        el = self.layout["elements"][self.drag_el]
        lx = (event.x - self.drag_off[0]) / SCALE
        ly = (event.y - self.drag_off[1]) / SCALE
        lx = max(0, min(LCD, lx))
        ly = max(0, min(LCD, ly))

        if self.snap_on and self.snap_level < len(SNAP_SIZES):
            grid = SNAP_SIZES[self.snap_level][1]
            lx = round(lx / grid) * grid
            ly = round(ly / grid) * grid

        el["x"] = int(lx)
        el["y"] = int(ly)
        self._draw_editor()

    def _cv_release(self, event):
        self.drag_el = None

    # ── Element CRUD ───────────────────────────────────────────

    def _add_element(self, etype):
        if not self.editing:
            return
        self._push_undo()
        defaults = EL_DEFAULTS.get(etype, {})
        el = make_el(etype, 320, 320, **copy.deepcopy(defaults))
        if etype in ("arc", "ring", "pump_label", "fan_label", "temp_unit"):
            el["color"] = self.accent
        self.layout.setdefault("elements", []).append(el)
        self.selected_el_idx = len(self.layout["elements"]) - 1
        self._show_props(self.selected_el_idx)
        self._update_el_list()
        self._draw_editor()

    def _del_element(self):
        if not self.editing or self.selected_el_idx is None:
            return
        if self.selected_el_idx >= len(self.layout.get("elements", [])):
            return
        self._push_undo()
        self.layout["elements"].pop(self.selected_el_idx)
        self.selected_el_idx = None
        self.props_frame.pack_forget()
        self._update_el_list()
        self._draw_editor()

    def _del_key(self):
        if self.editing and self.selected_el_idx is not None:
            self._del_element()

    def _duplicate_element(self):
        if not self.editing or self.selected_el_idx is None:
            return
        self._push_undo()
        el = copy.deepcopy(self.layout["elements"][self.selected_el_idx])
        # Offset the duplicate by one snap unit
        grid = SNAP_SIZES[self.snap_level][1] if self.snap_on else 16
        el["x"] = min(LCD, el["x"] + grid)
        el["y"] = min(LCD, el["y"] + grid)
        self.layout["elements"].append(el)
        self.selected_el_idx = len(self.layout["elements"]) - 1
        self._show_props(self.selected_el_idx)
        self._update_el_list()
        self._draw_editor()

    def _move_element(self, direction):
        """Move selected element in z-order. +1 = forward (drawn later), -1 = backward."""
        if not self.editing or self.selected_el_idx is None:
            return
        els = self.layout["elements"]
        i = self.selected_el_idx
        if direction > 0 and i < len(els) - 1:
            self._push_undo()
            els[i], els[i + 1] = els[i + 1], els[i]
            self.selected_el_idx = i + 1
        elif direction < 0 and i > 0:
            self._push_undo()
            els[i], els[i - 1] = els[i - 1], els[i]
            self.selected_el_idx = i - 1
        self._update_el_list()
        self._draw_editor()

    def _nudge(self, dx, dy):
        if not self.editing or self.selected_el_idx is None:
            return
        self._push_undo()
        el = self.layout["elements"][self.selected_el_idx]
        grid = SNAP_SIZES[self.snap_level][1] if self.snap_on else 1
        el["x"] = max(0, min(LCD, el["x"] + dx * grid))
        el["y"] = max(0, min(LCD, el["y"] + dy * grid))
        self._draw_editor()

    # ── Undo ───────────────────────────────────────────────────

    def _push_undo(self):
        self._undo_stack.append(copy.deepcopy(self.layout))
        if len(self._undo_stack) > MAX_UNDO:
            self._undo_stack.pop(0)

    def _undo(self):
        if not self.editing or not self._undo_stack:
            return
        self.layout = self._undo_stack.pop()
        self.selected_el_idx = None
        self.props_frame.pack_forget()
        self._update_el_list()
        self._draw_editor()

    # ── Element properties ─────────────────────────────────────

    def _show_props(self, idx):
        if idx >= len(self.layout.get("elements", [])):
            return
        el = self.layout["elements"][idx]
        t = el["type"]
        self.prop_title.config(text=el["type"].replace("_", " ").title())

        is_text = t in TEXT_TYPES
        is_shape = t in SHAPE_TYPES
        has_text = t in LABEL_TYPES

        # Size / Radius / Length
        if is_text:
            self.prop_size_label.config(text="Size")
            self.prop_size.config(from_=10, to=220)
            self.prop_size_var.set(el.get("size", 28))
        elif t in ("arc", "ring"):
            self.prop_size_label.config(text="Radius")
            self.prop_size.config(from_=20, to=320)
            self.prop_size_var.set(el.get("radius", 280))
        elif t == "line":
            self.prop_size_label.config(text="Length")
            self.prop_size.config(from_=20, to=600)
            self.prop_size_var.set(el.get("length", 200))

        # Color
        color = _color_str(el.get("color", "#ffffff"))
        self.prop_color_swatch.config(bg=color)

        # Bold (text only)
        if is_text:
            bold = el.get("bold", False)
            self.prop_bold_btn.config(bg=ACCENT if bold else ELEV,
                                       fg="#fff" if bold else FG3)
            self.prop_bold_btn.pack(side="right", padx=(4, 0))
        else:
            self.prop_bold_btn.pack_forget()

        # Text row
        if has_text:
            self.prop_text_var.set(el.get("text", ""))
            self.prop_text_row.grid()
        else:
            self.prop_text_row.grid_remove()

        # Width row (shapes only)
        if is_shape:
            self.prop_width_var.set(el.get("width", 4))
            self.prop_width_row.grid()
        else:
            self.prop_width_row.grid_remove()

        # Show props frame
        self.props_frame.pack_forget()
        self.props_frame.pack(fill="x", pady=(0, 6))

    def _on_prop_change(self):
        # Debounce: redraw 50ms after last slider tick instead of every tick
        if hasattr(self, '_prop_redraw_id') and self._prop_redraw_id:
            self.after_cancel(self._prop_redraw_id)
        self._prop_redraw_id = self.after(50, self._apply_prop_change)

    def _apply_prop_change(self):
        self._prop_redraw_id = None
        if self.selected_el_idx is None:
            return
        if self.selected_el_idx >= len(self.layout.get("elements", [])):
            return
        el = self.layout["elements"][self.selected_el_idx]
        t = el["type"]
        val = self.prop_size_var.get()
        if t in ("arc", "ring"):
            el["radius"] = val
        elif t == "line":
            el["length"] = val
        else:
            el["size"] = val

        if t in SHAPE_TYPES:
            el["width"] = self.prop_width_var.get()

        if t in LABEL_TYPES:
            el["text"] = self.prop_text_var.get()

        self._draw_editor()
        self._update_el_list()

    def _toggle_bold(self):
        if self.selected_el_idx is None:
            return
        el = self.layout["elements"][self.selected_el_idx]
        if el["type"] not in TEXT_TYPES:
            return
        self._push_undo()
        el["bold"] = not el.get("bold", False)
        self.prop_bold_btn.config(bg=ACCENT if el["bold"] else ELEV,
                                   fg="#fff" if el["bold"] else FG3)
        self._draw_editor()

    def _pick_el_color(self):
        if self.selected_el_idx is None:
            return
        el = self.layout["elements"][self.selected_el_idx]
        cur = _color_str(el.get("color", "#ffffff"))
        c = colorchooser.askcolor(cur, title="Element Color")
        if c and c[1]:
            self._push_undo()
            el["color"] = c[1]
            self.prop_color_swatch.config(bg=c[1])
            self._draw_editor()

    # ── Presets ────────────────────────────────────────────────

    def _show_presets(self):
        """Build or rebuild preset widgets. Only regenerates thumbnails when needed."""
        cache_key = (self.accent, self.unit)
        need_regen = not hasattr(self, '_preset_cache_key') or self._preset_cache_key != cache_key

        if need_regen:
            self.preset_thumbs.clear()
            dummy_stats = {"temp": 36, "pump": 2857, "fan": 0}
            for i, (name, fn) in enumerate(PRESETS):
                layout = fn(self.accent)
                thumb_pil = render_thumb(layout, dummy_stats, 44, self.unit)
                self.preset_thumbs.append(ImageTk.PhotoImage(thumb_pil))
            self._preset_cache_key = cache_key

        # Only rebuild widget tree if not built yet or thumbnails changed
        if need_regen or not hasattr(self, '_preset_widgets') or not self._preset_widgets:
            for w in self.preset_frame.winfo_children():
                w.destroy()

            tk.Label(self.preset_frame, text="Presets", bg=BG, fg=FG3,
                     font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 4))

            # 2 rows of 4 so all 8 fit
            row1 = tk.Frame(self.preset_frame, bg=BG)
            row1.pack(fill="x")
            row2 = tk.Frame(self.preset_frame, bg=BG)
            row2.pack(fill="x", pady=(4, 0))

            self._preset_widgets = []
            for i, (name, _fn) in enumerate(PRESETS):
                parent = row1 if i < 4 else row2
                w = tk.Frame(parent, bg=BG, cursor="hand2")
                w.pack(side="left", padx=(0, 4))
                img_lbl = tk.Label(w, image=self.preset_thumbs[i], bg=BG, bd=0,
                                   highlightthickness=2, highlightbackground=BG)
                img_lbl.pack()
                img_lbl.bind("<Button-1>", lambda e, idx=i: self._select_preset(idx))
                name_lbl = tk.Label(w, text=name, bg=BG, fg=FG3,
                                    font=("Segoe UI", 7))
                name_lbl.pack()
                name_lbl.bind("<Button-1>", lambda e, idx=i: self._select_preset(idx))
                self._preset_widgets.append((img_lbl, name_lbl))

        # Update highlight (no destroy/rebuild)
        self._update_preset_highlight()

    def _update_preset_highlight(self):
        if not hasattr(self, '_preset_widgets'):
            return
        for i, (img_lbl, name_lbl) in enumerate(self._preset_widgets):
            is_sel = (i == self.preset_idx)
            img_lbl.config(highlightbackground=ACCENT if is_sel else BG)
            name_lbl.config(fg=FG2 if is_sel else FG3)

    def _select_preset(self, idx):
        self.preset_idx = idx
        name, fn = PRESETS[idx]
        self.layout = fn(self.accent)
        self._save_prefs()
        self._save_layout()
        self._update_preset_highlight()
        self._render_display_preview()

    # ── Display settings ───────────────────────────────────────

    def _set_accent(self, c):
        self.accent = c
        self._preset_widgets = []  # force preset thumbnail rebuild
        self._update_accent_ui()
        for el in self.layout.get("elements", []):
            if el["type"] in ("temp_unit", "pump_label", "fan_label") or \
               (el["type"] == "arc" and el.get("color") != "#ffffff"):
                el["color"] = c
        self._save_prefs()
        if self.tab == "display":
            if self.editing:
                self._draw_editor()
            else:
                self._render_display_preview()

    def _update_accent_ui(self):
        for b, c in self._accent_btns:
            b.config(highlightbackground="#fff" if c == self.accent else CARD)

    def _pick_accent(self):
        c = colorchooser.askcolor(self.accent, title="Accent Color")
        if c and c[1]:
            self._set_accent(c[1])

    def _set_bg(self, c):
        self.layout["bg"] = c
        self._update_bg_ui()
        self._save_layout()
        if self.tab == "display":
            if self.editing:
                self._draw_editor()
            else:
                self._render_display_preview()

    def _update_bg_ui(self):
        cur = self.layout.get("bg", "#0a0a0f")
        for b, c in self._bg_btns:
            b.config(highlightbackground="#fff" if c == cur else CARD)

    def _pick_bg_color(self):
        c = colorchooser.askcolor(self.layout.get("bg", "#0a0a0f"), title="Background")
        if c and c[1]:
            self._set_bg(c[1])

    def _pick_bg_image(self):
        p = filedialog.askopenfilename(
            title="Background Image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp"), ("All", "*.*")])
        if p:
            self.layout["bg_image"] = str(Path(p).resolve())
            self._save_layout()
            if self.editing:
                self._draw_editor()
            else:
                self._render_display_preview()

    def _set_unit(self, u):
        self.unit = u
        self._preset_widgets = []  # force preset thumbnail rebuild
        self._update_unit_ui()
        self._save_prefs()
        if self.tab == "display":
            if self.editing:
                self._draw_editor()
            else:
                self._render_display_preview()

    def _update_unit_ui(self):
        for u, b in self._unit_btns.items():
            b.config(bg=ACCENT if u == self.unit else ELEV,
                     fg="#fff" if u == self.unit else FG3)

    def _toggle_live(self):
        self.live = not self.live
        if self.live:
            self.live_btn.config(text="ON", bg=GREEN, fg="#fff")
            self._live_tick()
        else:
            self.live_btn.config(text="OFF", bg=ELEV, fg=FG3)

    def _live_tick(self):
        if not self.live or self.tab != "display":
            self.live = False
            self.live_btn.config(text="OFF", bg=ELEV, fg=FG3)
            return

        def do():
            stats = read_stats()
            img = render_display(self.layout, stats, self.unit)
            img.save(str(TMP_IMG))
            lctl("set", "lcd", "screen", "static", str(TMP_IMG), timeout=60)
            self.after(0, lambda: setattr(self, 'stats', stats))
            self.after(0, lambda: self._show_circular(img))
            self.after(0, lambda: self._status("Live updated", GREEN))
            self.after(self.live_interval * 1000, self._live_tick)

        self._status("Live updating...", WARN)
        threading.Thread(target=do, daemon=True).start()

    # ── Rotation ───────────────────────────────────────────────

    def _set_rot(self, d):
        self.rot_var.set(d)
        self._update_rot_ui()

    def _update_rot_ui(self):
        sel = self.rot_var.get()
        for b, d in self._rot_btns:
            b.config(bg=ACCENT if d == sel else ELEV, fg="#fff" if d == sel else FG3)

    # ── History ────────────────────────────────────────────────

    def _refresh_hist(self):
        for w in self.hist_frame.winfo_children():
            w.destroy()
        self.hist_thumbs.clear()
        h = load_hist()
        if not h:
            return
        tk.Label(self.hist_frame, text="Recent", bg=BG, fg=FG3,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 4))
        row = tk.Frame(self.hist_frame, bg=BG)
        row.pack(fill="x")
        for path in h:
            try:
                img = Image.open(path)
                img.thumbnail((40, 40), Image.LANCZOS)
                img = img.convert("RGBA")
                m = circ_mask(40)
                bg = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
                t = Image.new("RGB", (40, 40), CARD)
                ox, oy = (40 - img.width) // 2, (40 - img.height) // 2
                t.paste(img.convert("RGB"), (ox, oy))
                bg.paste(t.convert("RGBA"), (0, 0), m)
                tk_img = ImageTk.PhotoImage(bg)
            except Exception:
                tk_img = None
            if tk_img:
                self.hist_thumbs.append(tk_img)
                w = tk.Frame(row, bg=BG, cursor="hand2")
                w.pack(side="left", padx=(0, 4))
                lbl = tk.Label(w, image=tk_img, bg=BG, bd=0)
                lbl.pack()
                lbl.bind("<Button-1>", lambda e, p=path: self._load_file(p))
                nm = Path(path).stem
                if len(nm) > 6:
                    nm = nm[:5] + "\u2026"
                tk.Label(w, text=nm, bg=BG, fg=FG3, font=("Segoe UI", 7)).pack()

    # ── System tray ─────────────────────────────────────────────

    def _make_tray_icon_image(self):
        sz = 64
        purple = (110, 86, 207)  # always ACCENT purple
        img = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse([2, 2, sz - 2, sz - 2], fill=(12, 12, 16, 255))
        d.ellipse([6, 6, sz - 6, sz - 6], outline=purple, width=3)
        c = sz // 2
        r = sz // 5
        d.ellipse([c - r, c - r, c + r, c + r], fill=purple)
        return img

    def _setup_tray(self):
        if not HAS_TRAY:
            return
        icon_img = self._make_tray_icon_image()
        menu = pystray.Menu(
            TrayItem("Show", lambda icon, item: self.after(0, self._show_window)),
            TrayItem("Apply Display", lambda icon, item: self.after(0, self._apply_display)),
            TrayItem("Apply Fans", lambda icon, item: self.after(0, self._apply_fans)),
            pystray.Menu.SEPARATOR,
            TrayItem("Quit", lambda icon, item: self.after(0, self._quit)),
        )
        self._tray_icon = pystray.Icon("Kraken LCD", icon_img, "Kraken LCD", menu)
        # Left-click tray icon → show window
        self._tray_icon.default_action = lambda icon, item: self.after(0, self._show_window)
        threading.Thread(target=self._tray_icon.run, daemon=True).start()

    def _on_close(self):
        if self.close_to_tray and HAS_TRAY and self._tray_icon:
            self._stop_gif()  # pause animation while hidden
            self.withdraw()
        else:
            self._quit()

    def _show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()
        # Resume GIF if we were on image tab with a GIF
        if self.tab == "image":
            self._show_file_preview()

    def _quit(self):
        self._stop_keepalive()
        self._flush_prefs()  # ensure prefs written before exit
        if self._tray_icon:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
        self.destroy()

    # ── Settings window ────────────────────────────────────────

    def _open_settings(self):
        if hasattr(self, "_settings_win") and self._settings_win and \
           self._settings_win.winfo_exists():
            self._settings_win.lift()
            self._settings_win.focus_force()
            return

        win = tk.Toplevel(self)
        win.title("Settings")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self)
        self._settings_win = win

        pad = tk.Frame(win, bg=BG, padx=20, pady=14)
        pad.pack(fill="both", expand=True)

        tk.Label(pad, text="Settings", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 13)).pack(anchor="w", pady=(0, 12))

        toggles = [
            ("Close to tray", "close_to_tray",
             "X button minimizes to system tray"),
            ("Start with Windows", "start_with_windows",
             "Launch automatically on login"),
            ("Start minimized", "start_minimized",
             "Hide to tray on Windows startup"),
            ("LCD Keep-Alive", "lcd_keepalive",
             "Re-apply LCD image every 30s (survives sleep/wake)"),
        ]

        self._setting_btns = {}
        for label, key, desc in toggles:
            row = tk.Frame(pad, bg=BG)
            row.pack(fill="x", pady=4)

            lf = tk.Frame(row, bg=BG)
            lf.pack(side="left")
            tk.Label(lf, text=label, bg=BG, fg=FG,
                     font=("Segoe UI", 10)).pack(anchor="w")
            tk.Label(lf, text=desc, bg=BG, fg=FG3,
                     font=("Segoe UI", 8)).pack(anchor="w")

            val = getattr(self, key)
            btn = tk.Label(row, text="ON" if val else "OFF",
                           bg=GREEN if val else ELEV,
                           fg="#fff" if val else FG3,
                           font=("Segoe UI Semibold", 9),
                           padx=12, pady=3, cursor="hand2")
            btn.pack(side="right", pady=2)
            btn.bind("<Button-1>",
                     lambda e, k=key: self._toggle_setting(k))
            self._setting_btns[key] = btn

        # Tray not available warning
        if not HAS_TRAY:
            tk.Label(pad, text="(pystray not installed \u2014 tray features disabled)",
                     bg=BG, fg=WARN, font=("Segoe UI", 8)).pack(anchor="w", pady=(4, 0))

        # Live update interval
        sep = tk.Frame(pad, bg=BORDER, height=1)
        sep.pack(fill="x", pady=(12, 8))

        row = tk.Frame(pad, bg=BG)
        row.pack(fill="x", pady=4)
        lf = tk.Frame(row, bg=BG)
        lf.pack(side="left")
        tk.Label(lf, text="Live update interval", bg=BG, fg=FG,
                 font=("Segoe UI", 10)).pack(anchor="w")
        tk.Label(lf, text="Seconds between stat refreshes", bg=BG, fg=FG3,
                 font=("Segoe UI", 8)).pack(anchor="w")

        sf = tk.Frame(row, bg=BG)
        sf.pack(side="right")
        self._interval_btns = {}
        for sec in [5, 10, 15, 30, 60]:
            b = tk.Label(sf, text=f"{sec}s",
                         bg=ACCENT if sec == self.live_interval else ELEV,
                         fg="#fff" if sec == self.live_interval else FG3,
                         font=("Segoe UI", 9), padx=6, pady=2, cursor="hand2")
            b.pack(side="left", padx=1)
            b.bind("<Button-1>", lambda e, s=sec: self._set_interval(s))
            self._interval_btns[sec] = b

        # Center on parent
        win.update_idletasks()
        wx = self.winfo_x() + (self.winfo_width() - win.winfo_reqwidth()) // 2
        wy = self.winfo_y() + (self.winfo_height() - win.winfo_reqheight()) // 2
        win.geometry(f"+{wx}+{wy}")

    def _toggle_setting(self, key):
        val = not getattr(self, key)
        setattr(self, key, val)
        btn = self._setting_btns[key]
        btn.config(text="ON" if val else "OFF",
                   bg=GREEN if val else ELEV,
                   fg="#fff" if val else FG3)
        if key == "start_with_windows":
            self._set_startup(val)
        if key == "lcd_keepalive":
            if val:
                self._start_keepalive()
            else:
                self._stop_keepalive()
        self._save_prefs()

    def _set_interval(self, sec):
        self.live_interval = sec
        self._save_prefs()
        for s, b in self._interval_btns.items():
            b.config(bg=ACCENT if s == sec else ELEV,
                     fg="#fff" if s == sec else FG3)

    def _set_startup(self, enable):
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE)
            if enable:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}" --startup'
                else:
                    cmd = f'"{sys.executable}" "{os.path.abspath(__file__)}" --startup'
                winreg.SetValueEx(key, "Kraken LCD", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, "Kraken LCD")
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)
        except Exception:
            pass

    # ── Auto-apply ─────────────────────────────────────────────

    def _auto_apply_all(self):
        self._status("Auto-applying...", WARN)
        self.update_idletasks()
        threading.Thread(target=self._bg_auto_apply, daemon=True).start()

    def _bg_auto_apply(self):
        try:
            # Fan profile
            fp = FAN_PRESETS[self.fan_preset_idx]
            curve = fp.get("curve")
            if curve:
                args = []
                for t, d in curve:
                    args.extend([str(t), str(d)])
                lctl("set", "fan", "speed", *args)
            else:
                duty = fp.get("fixed", 100)
                lctl("set", "fan", "speed", "25", str(duty), "50", str(duty))

            # Pump profile
            pp = PUMP_PRESETS[self.pump_preset_idx]
            curve = pp.get("curve")
            if curve:
                args = []
                for t, d in curve:
                    args.extend([str(t), str(d)])
                lctl("set", "pump", "speed", *args)
            else:
                duty = pp.get("fixed", 100)
                lctl("set", "pump", "speed", "25", str(duty), "50", str(duty))

            # LCD brightness + rotation
            lctl("set", "lcd", "screen", "brightness",
                 str(int(self.brt_var.get())))
            hw_rot = str((int(self.rot_var.get()) + ROT_OFFSET) % 360)
            lctl("set", "lcd", "screen", "orientation", hw_rot)

            # LCD — apply whatever mode was last used
            mode = self._last_apply_mode
            print(f"[Auto-apply] mode={mode}, file={self.selected_file}, exists={os.path.isfile(self.selected_file) if self.selected_file else False}")
            if mode == "file" and self.selected_file and os.path.isfile(self.selected_file):
                ext = Path(self.selected_file).suffix.lower()
                fmode = "gif" if ext == ".gif" else "static"
                lctl("set", "lcd", "screen", fmode, self.selected_file, timeout=120)
                label = Path(self.selected_file).name
            elif mode == "liquid":
                lctl("set", "lcd", "screen", "liquid")
                label = "liquid display"
            else:
                # Default: display layout
                stats = read_stats()
                self.stats = stats
                img = render_display(self.layout, stats, self.unit)
                img.save(str(TMP_IMG))
                lctl("set", "lcd", "screen", "static", str(TMP_IMG), timeout=60)
                label = "display layout"

            self.after(0, lambda: self._status(
                f"Auto-applied \u2014 {fp['name']}, LCD: {label}", GREEN))
        except Exception as e:
            self.after(0, lambda: self._status(f"Auto-apply error: {e}", RED))

    # ── LCD Keep-Alive (30s heartbeat) ──────────────────────────

    def _start_keepalive(self):
        """Start the 30s keep-alive thread that re-applies the LCD image."""
        self._stop_keepalive()
        if not self.lcd_keepalive:
            return
        self._keepalive_stop = threading.Event()
        self._keepalive_thread = threading.Thread(
            target=self._keepalive_loop, daemon=True)
        self._keepalive_thread.start()

    def _stop_keepalive(self):
        if hasattr(self, '_keepalive_stop') and self._keepalive_stop:
            self._keepalive_stop.set()
        self._keepalive_stop = None
        self._keepalive_thread = None

    def _keepalive_loop(self):
        """Dedicated thread: sleeps 30s, detects wake-from-sleep AND USB resets."""
        stop = self._keepalive_stop
        self._device_was_ok = True
        while not stop.is_set():
            stop.wait(30)
            if stop.is_set() or not self.lcd_keepalive:
                break
            now = time.time()
            gap = now - self._last_keepalive_time
            self._last_keepalive_time = now

            if gap > 60:
                # Woke from sleep — full re-init + re-apply
                print(f"[Keep-alive] Sleep detected (gap={gap:.0f}s)")
                try:
                    self._wake_reinit()
                    self._wake_reapply()
                    self._device_was_ok = True
                except Exception as e:
                    self._device_was_ok = False
                    print(f"[Keep-alive] Wake error: {e}")
                continue

            # Probe: lightweight status check to detect USB reset/disconnect
            ok, out, _ = lctl("status", timeout=5)
            if ok and out:
                if not self._device_was_ok:
                    # Device just came back from broken state — recover
                    print("[Keep-alive] Device recovered, re-initializing")
                    self._recover_device()
                self._device_was_ok = True
            else:
                if self._device_was_ok:
                    print("[Keep-alive] Device lost — waiting for reconnect")
                self._device_was_ok = False

    def _recover_device(self):
        """Re-init and re-apply after USB reset. Handles 'broken' state with retry."""
        for attempt in range(1, 4):
            lctl("initialize", timeout=15)
            time.sleep(2)
            # Set brightness + rotation
            brt = str(int(self.brt_var.get()))
            lctl("set", "lcd", "screen", "brightness", brt, timeout=10)
            hw_rot = str((int(self.rot_var.get()) + ROT_OFFSET) % 360)
            lctl("set", "lcd", "screen", "orientation", hw_rot, timeout=10)
            # Try to re-apply LCD content
            mode = self._last_apply_mode
            if mode == "file" and self.selected_file and os.path.isfile(self.selected_file):
                ext = Path(self.selected_file).suffix.lower()
                fmode = "gif" if ext == ".gif" else "static"
                ok, _, err = lctl("set", "lcd", "screen", fmode,
                                  self.selected_file, timeout=120)
            elif mode == "liquid":
                ok, _, err = lctl("set", "lcd", "screen", "liquid")
            elif mode == "display" and TMP_IMG.exists():
                img = render_display(self.layout, read_stats(), self.unit)
                img.save(str(TMP_IMG))
                ok, _, err = lctl("set", "lcd", "screen", "static",
                                  str(TMP_IMG), timeout=60)
            else:
                print("[Recovery] No mode to re-apply")
                return
            if ok:
                print(f"[Recovery] OK (attempt {attempt})")
                return
            # "Failed to setup bucket" = need another init cycle
            print(f"[Recovery] Attempt {attempt} failed: {err}, retrying...")
            time.sleep(3)
        print("[Recovery] Failed after 3 attempts")

    def _wake_reinit(self):
        """Re-initialize Kraken after wake. Retries with increasing delays."""
        for attempt, delay in enumerate([5, 10, 20], 1):
            time.sleep(delay)
            ok, out, _ = lctl("initialize", timeout=30)
            if ok and "Kraken" in out:
                print(f"[Wake] Init OK (attempt {attempt})")
                time.sleep(2)  # firmware settling time
                brt = str(int(self.brt_var.get()))
                lctl("set", "lcd", "screen", "brightness", brt, timeout=10)
                hw_rot = str((int(self.rot_var.get()) + ROT_OFFSET) % 360)
                lctl("set", "lcd", "screen", "orientation", hw_rot, timeout=10)
                return
        raise RuntimeError("Init failed after 3 attempts")

    def _wake_reapply(self):
        """Re-apply the last LCD mode after wake."""
        mode = self._last_apply_mode
        if mode == "file" and self.selected_file and os.path.isfile(self.selected_file):
            ext = Path(self.selected_file).suffix.lower()
            fmode = "gif" if ext == ".gif" else "static"
            ok, _, err = lctl("set", "lcd", "screen", fmode, self.selected_file, timeout=60)
            print(f"[Wake] {fmode}: {'OK' if ok else err}")
        elif mode == "liquid":
            ok, _, err = lctl("set", "lcd", "screen", "liquid")
            print(f"[Wake] liquid: {'OK' if ok else err}")
        elif mode == "display" and TMP_IMG.exists():
            img = render_display(self.layout, read_stats(), self.unit)
            img.save(str(TMP_IMG))
            ok, _, err = lctl("set", "lcd", "screen", "static", str(TMP_IMG), timeout=60)
            print(f"[Wake] display: {'OK' if ok else err}")

    # ── Device ─────────────────────────────────────────────────

    def _status(self, text, color=FG3):
        self.st_var.set(text)
        self.st_lbl.config(fg=color)
        self.st_dot.config(fg=color)

    def _init_device(self):
        self._status("Detecting...", WARN)

        def work():
            ok, out, _ = lctl("list")
            if not ok or "Kraken" not in out:
                self.after(0, lambda: self._status("No Kraken found", RED))
                return
            self.after(0, lambda: self._status("Initializing...", WARN))
            ok, out, err = lctl("initialize")
            if not ok:
                self.after(0, lambda: self._status(f"Init failed: {err}", RED))
                return
            fw = ""
            for line in out.splitlines():
                if "Firmware" in line:
                    fw = line.split()[-1] if line.split() else ""
            name = out.splitlines()[0].replace("(broken)", "").strip() if out.splitlines() else "Kraken"
            self.after(0, lambda: self._status(
                f"{name}  FW {fw}" if fw else name, GREEN))
            self.after(500, self._auto_apply_all)
            self.after(2000, self._start_keepalive)

        threading.Thread(target=work, daemon=True).start()

    # ── File ───────────────────────────────────────────────────

    def _browse(self):
        last = LASTDIR_FILE.read_text().strip() if LASTDIR_FILE.exists() else str(Path.home())
        p = filedialog.askopenfilename(
            initialdir=last, title="Select image or GIF",
            filetypes=[("Images", "*.gif *.png *.jpg *.jpeg *.bmp *.webp"), ("All", "*.*")])
        if p:
            self._load_file(p)

    def _load_file(self, path):
        path = str(Path(path).resolve())
        if not os.path.isfile(path):
            return
        self.selected_file = path
        self._save_prefs()
        try:
            LASTDIR_FILE.write_text(str(Path(path).parent))
        except Exception:
            pass
        nm = Path(path).name
        self.file_var.set(nm if len(nm) <= 42 else nm[:39] + "...")

        ext = Path(path).suffix.lower()

        # Try animated GIF first
        if ext == ".gif" and self.tab == "image":
            if self._load_gif_frames(path):
                if self.tab == "image":
                    self.action_btn.config(state="normal")
                return

        # Static image
        try:
            self._show_circular(Image.open(path))
        except Exception:
            self._draw_empty()

        if self.tab == "image":
            self.action_btn.config(state="normal")
        self._status(f"Ready \u2014 {'GIF' if ext == '.gif' else 'Image'}", GREEN)

    # ── Actions ────────────────────────────────────────────────

    def _do_action(self):
        if self.tab == "image":
            self._upload_file()
        elif self.tab == "liquid":
            self._apply_liquid()
        elif self.tab == "display":
            self._apply_display()
        elif self.tab == "fans":
            self._apply_fans()

    def _apply_hw(self):
        """Apply brightness + rotation. Call from any thread."""
        ok, _, err = lctl("set", "lcd", "screen", "brightness", str(int(self.brt_var.get())))
        if not ok:
            return False, f"Brightness: {err}"
        hw_rot = str((int(self.rot_var.get()) + ROT_OFFSET) % 360)
        ok, _, err = lctl("set", "lcd", "screen", "orientation", hw_rot)
        if not ok:
            return False, f"Rotation: {err}"
        return True, ""

    def _run_bg(self, status_msg, work_fn):
        """Run work_fn in a background thread. Keeps UI responsive."""
        self._lock()
        self._status(status_msg, WARN)

        def wrapper():
            try:
                work_fn()
            except Exception as e:
                self.after(0, lambda: self._status(f"Error: {e}", RED))
            finally:
                self.after(0, self._unlock)

        threading.Thread(target=wrapper, daemon=True).start()

    def _upload_file(self):
        if not self.selected_file:
            return
        sel = self.selected_file

        def work():
            ok, err = self._apply_hw()
            if not ok:
                self.after(0, lambda: self._status(err, RED))
                return
            ext = Path(sel).suffix.lower()
            mode = "gif" if ext == ".gif" else "static"
            ok, _, err2 = lctl("set", "lcd", "screen", mode, sel, timeout=120)
            if ok:
                self._last_apply_mode = "file"
                self._save_prefs()
                add_hist(sel)
                self.after(0, self._refresh_hist)
                self.after(0, lambda: self._status("Done", GREEN))
            else:
                self.after(0, lambda: self._status(f"Failed: {err2}", RED))

        self._run_bg("Applying...", work)

    def _apply_liquid(self):
        def work():
            ok, err = self._apply_hw()
            if not ok:
                self.after(0, lambda: self._status(err, RED))
                return
            ok, _, err2 = lctl("set", "lcd", "screen", "liquid")
            if ok:
                self._last_apply_mode = "liquid"
                self._save_prefs()
            msg = "Liquid display active" if ok else f"Failed: {err2}"
            color = GREEN if ok else RED
            self.after(0, lambda: self._status(msg, color))

        self._run_bg("Applying...", work)

    def _apply_display(self):
        layout = copy.deepcopy(self.layout)
        unit = self.unit

        def work():
            ok, err = self._apply_hw()
            if not ok:
                self.after(0, lambda: self._status(err, RED))
                return
            stats = read_stats()
            img = render_display(layout, stats, unit)
            img.save(str(TMP_IMG))
            self.after(0, lambda: setattr(self, 'stats', stats))
            self.after(0, lambda: self._show_circular(img))
            ok, _, err2 = lctl("set", "lcd", "screen", "static", str(TMP_IMG), timeout=60)
            if ok:
                self._last_apply_mode = "display"
                self._save_prefs()
            msg = "Display applied" if ok else f"Failed: {err2}"
            color = GREEN if ok else RED
            self.after(0, lambda: self._status(msg, color))
            self.after(0, self._save_layout)

        self._run_bg("Generating...", work)

    def _lock(self):
        self.action_btn.config(state="disabled")
        self.browse_btn.config(state="disabled")

    def _unlock(self):
        self.browse_btn.config(state="normal" if self.tab == "image" else "disabled")
        self.action_btn.config(state="normal" if (self.tab != "image" or self.selected_file) else "disabled")


def _single_instance():
    """Ensure only one instance runs. Returns lock file handle or exits."""
    lock = DATA / ".kraken_lcd.lock"
    try:
        # Try to exclusively create the lock file
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        import atexit
        atexit.register(lambda: lock.unlink(missing_ok=True))
        return True
    except FileExistsError:
        # Lock file exists — check if the other process is still alive
        try:
            pid = int(lock.read_text().strip())
            # Check if process is running (Windows)
            r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                               capture_output=True, text=True, timeout=5, startupinfo=_SI)
            if str(pid) in r.stdout:
                return False  # other instance is alive
        except Exception:
            pass
        # Stale lock — remove and retry
        lock.unlink(missing_ok=True)
        return _single_instance()


if __name__ == "__main__":
    if not _single_instance():
        sys.exit(0)
    App().mainloop()
