"""
Kairo - cooldown watcher for Roblox "Bloodlines" (Windows).

What it does
  * Reads the cooldown list on your screen (screen capture + OCR, nothing is injected
    into the game and no game memory is read) and calls moves out when they come off cooldown.
  * Voice (Windows voices) or beep, speed / volume / heads-up warning.
  * Move list that learns new moves automatically.
  * Stats, hold/toggle auto clicker, key display, timer overlay - all movable on screen.
"""
import sys, os, re, json, time, copy, threading, queue, difflib, collections

IS_WIN = sys.platform == "win32"
if IS_WIN:
    import ctypes

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal, QObject, QTimer, QRectF, QRect, QPoint

APP_NAME = "Kairo"
DATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
os.makedirs(DATA_DIR, exist_ok=True)

# --------------------------------------------------------------------------- data

DEFAULTS = {
    "region": None,  # [x, y, w, h] in screen pixels
    "voice": {"id": "", "speed": 3, "volume": 100, "headsup": 0, "beep": False},
    "clicker": {"enabled": False, "cps": 20, "windup": "Fast", "mode": "Hold", "m2": False,
                "only_roblox": True, "toggle_key": "f6"},
    "keys": {"show": True, "show_cps": True, "only_roblox": True, "size": 55, "round": 16, "spacing": 6,
             "key": "#14141c", "pressed": "#6ee7b7", "text": "#6ee7b7", "ptext": "#06130d",
             "border": "#2e2e42", "pos": [60, 60]},
    "kills": {"show": False, "only_roblox": True, "speak": True, "pos": [60, 380],
              "keys": ["alt+1", "alt+2", "alt+3", "alt+4"], "undo": "alt+z"},
    "timer": {"card": "#141416", "name": "#ff2d6a", "time": "#9a9aa5", "bar": "#050506", "round": 14, "show": True, "size": 100, "opacity": 100, "max": 8, "only_roblox": True, "pos": [60, 200]},
    "settings": {"theme": "Midnight", "accent": "#6ee7b7", "watch_key": "f7", "scan_hz": 4, "upscale": 1, "lean": False, "tray": True,
                 "grace": 0.45, "match": 0.82, "autolearn": True, "start_watching": False},
}

# Only moves I could actually confirm from your screenshots. Everything else is learned
# automatically the first time Kairo reads it on your cooldown list (or add your own on the Moves page).
SEED_MOVES = ["Water Dragon", "Water Wave", "Twin Flame Dragons", "Fireball", "Kunai Throw", "Kunai Spin",
              "Lightning Ripple", "Wired Kunai", "Multi Kunai Throw", "Smoldering Earth", "Lion's Barrage",
              "Earth Slam", "Butterfly Slam", "Butterfly Mode", "Binding Seal", "Bug Swarm", "Shark Transformation"]

THEMES = {
    "Carbon": dict(bg="#0c0c0d", panel="#141415", panel2="#1d1d20", border="#27272a", text="#ededf0", muted="#85858f"),
    "Midnight": dict(bg="#0b0b10", panel="#14141c", panel2="#1c1c27", border="#272736", text="#ececf3", muted="#8a8aa0"),
    "Graphite": dict(bg="#121212", panel="#1b1b1b", panel2="#252525", border="#313131", text="#eeeeee", muted="#9a9a9a"),
    "Ocean": dict(bg="#07121a", panel="#0d1d29", panel2="#132836", border="#1d3a4d", text="#e6f3fa", muted="#7fa3b8"),
    "Light": dict(bg="#f3f4f8", panel="#ffffff", panel2="#eceef4", border="#d9dce6", text="#16161d", muted="#6b6f80"),
}
ACCENTS = ["#8b7cf6", "#6ee7b7", "#a78bfa", "#38bdf8", "#fb7185", "#fbbf24", "#f472b6"]
THEME = dict(THEMES["Midnight"], accent="#6ee7b7")

KEY_PRESETS = {
    "Mint":   dict(key="#14141c", pressed="#6ee7b7", text="#6ee7b7", ptext="#06130d", border="#2e2e42"),
    "Mono":   dict(key="#101010", pressed="#f2f2f2", text="#f2f2f2", ptext="#101010", border="#555555"),
    "Ice":    dict(key="#0b1620", pressed="#38bdf8", text="#7dd3fc", ptext="#04121c", border="#1e4a66"),
    "Crimson": dict(key="#16090c", pressed="#fb7185", text="#fb7185", ptext="#16090c", border="#5b2330"),
    "Violet": dict(key="#120d1d", pressed="#a78bfa", text="#c4b5fd", ptext="#120d1d", border="#40345f"),
    "Gold":   dict(key="#17130a", pressed="#fbbf24", text="#fbbf24", ptext="#17130a", border="#5c4a14"),
}

HOLD_DELAY = 0.12
WINDUP = {"Fast": 0.09, "Medium": 0.25, "Slow": 0.6}


def resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


ICON_FILE = resource_path("cooldown_watcher_logo.ico")


def app_icon():
    return QtGui.QIcon(ICON_FILE)


def deep_merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        else:
            base[k] = v
    return base


class Store:
    def __init__(self, name, default):
        self.path = os.path.join(DATA_DIR, name)
        self.data = copy.deepcopy(default)
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(self.data, dict) and isinstance(loaded, dict):
                deep_merge(self.data, loaded)
            else:
                self.data = loaded
        except Exception:
            pass

    def save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
            os.replace(tmp, self.path)
        except Exception:
            pass


# --------------------------------------------------------------------------- thread -> UI bridge

class Bridge(QObject):
    call = Signal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(self._run)

    @QtCore.Slot(object)
    def _run(self, fn):
        try:
            fn()
        except Exception as e:  # never let a UI callback kill a worker
            print("ui callback error:", e)


BRIDGE = None


def ui(fn):
    BRIDGE.call.emit(fn)


# --------------------------------------------------------------------------- windows helpers

def _fg():
    if not IS_WIN:
        return "", 0
    try:
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        n = u.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(h, buf, n + 1)
        pid = ctypes.c_ulong()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        return buf.value, pid.value
    except Exception:
        return "", 0


def game_focused():
    return _fg()[0] == "Roblox"


def own_focused():
    return _fg()[1] == os.getpid()


# --------------------------------------------------------------------------- moves / stats

KILL_NAMES = ["Jonin", "S-Rated Grip", "S-Rated Jail", "Chuunin / A-Rated"]
KILL_COLORS = ["#f87171", "#fbbf24", "#60a5fa", "#34d399"]


class Kills:
    def __init__(self):
        self.store = Store("kills.json", {"days": {}, "log": []})

    def counts(self, day=None):
        return self.store.data["days"].get(day or time.strftime("%Y-%m-%d"), [0, 0, 0, 0])

    def add(self, i, n=1):
        d, day = self.store.data, time.strftime("%Y-%m-%d")
        row = d["days"].setdefault(day, [0, 0, 0, 0])
        if n < 0 and row[i] <= 0:
            return
        row[i] += n
        if n > 0:
            d["log"] = (d["log"] + [[day, i]])[-300:]
        self.store.save()

    def undo(self):
        d = self.store.data
        while d["log"]:
            day, i = d["log"].pop()
            row = d["days"].get(day)
            if row and row[i] > 0:
                row[i] -= 1
                break
        self.store.save()

    def last_days(self, n=14):
        from datetime import date, timedelta
        out = []
        for k in range(n - 1, -1, -1):
            dt = date.today() - timedelta(days=k)
            out.append(("Today" if k == 0 else dt.strftime("%a"), self.counts(dt.isoformat())))
        return out

    def all_time(self):
        return sum(sum(r) for r in self.store.data["days"].values())


class Moves:
    def __init__(self):
        self.store = Store("moves.json", {"moves": SEED_MOVES})
        if self.store.data.get("seed") != 2:  # add the new moves once
            self.store.data["moves"] = list(set(self.store.data["moves"]) | set(SEED_MOVES))
            self.store.data["seed"] = 2
            self.store.save()
        self.names = sorted(set(self.store.data["moves"]), key=str.lower)

    def canonical(self, text, cutoff):
        low = {m.lower(): m for m in self.names}
        t = text.lower()
        if t in low:
            return low[t]
        c = difflib.get_close_matches(t, list(low), n=1, cutoff=cutoff)
        return low[c[0]] if c else None

    def add(self, name):
        name = re.sub(r"\s+", " ", name).strip()
        if len(name) < 2 or name.lower() in (m.lower() for m in self.names):
            return False
        self.names.append(name)
        self.names.sort(key=str.lower)
        self.store.data["moves"] = self.names
        self.store.save()
        return True

    def remove(self, name):
        if name in self.names:
            self.names.remove(name)
            self.store.data["moves"] = self.names
            self.store.save()


class Stats:
    def __init__(self):
        self.store = Store("stats.json", {"total": 0, "sessions": 0, "seconds": 0, "since": time.strftime("%b %d"),
                                          "moves": {}})
        self.s_moves = collections.Counter()
        self.s_total = 0
        self.s_start = None

    def begin(self):
        if self.s_start is None:
            self.s_start = time.time()
            self.s_moves.clear()
            self.s_total = 0
            self.store.data["sessions"] += 1

    def end(self):
        if self.s_start is not None:
            self.store.data["seconds"] += int(time.time() - self.s_start)
            self.s_start = None
            self.store.save()

    def session_seconds(self):
        return int(time.time() - self.s_start) if self.s_start else 0

    def record(self, name):
        self.s_moves[name] += 1
        self.s_total += 1
        d = self.store.data
        d["total"] += 1
        d["moves"][name] = d["moves"].get(name, 0) + 1
        if d["total"] % 5 == 0:
            self.store.save()

    def reset_all(self):
        d = self.store.data
        d.update({"total": 0, "sessions": 0, "seconds": 0, "since": time.strftime("%b %d"), "moves": {}})
        self.store.save()


def fmt_hm(sec):
    return f"{sec // 3600}h {(sec % 3600) // 60:02d}m"


# --------------------------------------------------------------------------- OCR + parsing

class OCREngine:
    _lock = threading.Lock()
    _eng = None

    @classmethod
    def read(cls, img_bgr):
        with cls._lock:
            if cls._eng is None:
                from rapidocr_onnxruntime import RapidOCR
                import cv2
                cv2.setNumThreads(1)
                cls._eng = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
            res, _ = cls._eng(img_bgr, use_cls=False)
        return res or []


TIME_RE = re.compile(r"(\d+(?:[.,]\d)?)\s*[sS]?\s*$")


def parse_rows(res, scale=1.0):
    """OCR result -> [{name, rem, box}] one per text line (name left, timer right)."""
    items = []
    for box, text, score in res:
        try:
            sc = float(score)
        except Exception:
            sc = 1.0
        if sc < 0.35 or not str(text).strip():
            continue
        xs = [p[0] / scale for p in box]
        ys = [p[1] / scale for p in box]
        items.append(dict(x0=min(xs), x1=max(xs), y0=min(ys), y1=max(ys), t=str(text)))
    items.sort(key=lambda i: (i["y0"] + i["y1"]) / 2)
    rows = []
    for it in items:
        cy = (it["y0"] + it["y1"]) / 2
        h = it["y1"] - it["y0"]
        if rows and abs(cy - rows[-1]["cy"]) < max(h, rows[-1]["h"]) * 0.6:
            r = rows[-1]
            r["items"].append(it)
            r["cy"] = (r["cy"] + cy) / 2
            r["h"] = max(r["h"], h)
        else:
            rows.append(dict(cy=cy, h=h, items=[it]))
    out = []
    for r in rows:
        its = sorted(r["items"], key=lambda i: i["x0"])
        text = " ".join(i["t"] for i in its).strip().replace("\u2019", "'")
        rem = None
        name = text
        m = TIME_RE.search(text)
        if m and m.start() > 0:
            try:
                rem = float(m.group(1).replace(",", "."))
                name = text[:m.start()]
            except ValueError:
                pass
        name = re.sub(r"[^A-Za-z' \-]", "", name).strip()
        name = re.sub(r"\s+", " ", name)
        if len(name) < 3:
            continue
        box = (min(i["x0"] for i in its), min(i["y0"] for i in its), max(i["x1"] for i in its), max(i["y1"] for i in its))
        out.append(dict(name=name, rem=rem, box=box))
    return out


def grab_region(sct, region):
    x, y, w, h = region
    shot = sct.grab({"left": int(x), "top": int(y), "width": int(w), "height": int(h)})
    return np.ascontiguousarray(np.array(shot)[:, :, :3])  # BGR


def prep(img, up):
    if up and up > 1:
        import cv2
        img = cv2.resize(img, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
    return img


# --------------------------------------------------------------------------- voice

class Speaker(threading.Thread):
    def __init__(self, cfg):
        super().__init__(daemon=True)
        self.cfg = cfg
        self.q = queue.Queue()
        self.voices = []
        self.ready = threading.Event()
        self.error = ""

    def say(self, text):
        while self.q.qsize() > 2:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.q.put(text)

    def run(self):
        sapi, tokens = None, {}
        try:
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            sapi = win32com.client.Dispatch("SAPI.SpVoice")
            for tk in sapi.GetVoices():
                tokens[tk.Id] = tk
            self.voices = [(i, tk.GetDescription()) for i, tk in tokens.items()]
        except Exception as e:
            self.error = str(e)
        self.ready.set()
        while True:
            text = self.q.get()
            v = self.cfg.data["voice"]
            try:
                if v["beep"]:
                    self.beep(v["volume"])
                elif sapi is not None:
                    if v["id"] in tokens:
                        sapi.Voice = tokens[v["id"]]
                    sapi.Rate = int(v["speed"])
                    sapi.Volume = int(v["volume"])
                    sapi.Speak(text)
            except Exception as e:
                self.error = str(e)

    @staticmethod
    def beep(volume):
        import io, wave, winsound
        n = 22050 * 14 // 100
        tone = np.sin(np.arange(n) * 2 * np.pi * 880 / 22050) * 32000 * volume / 100
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            w.writeframes(tone.astype("<i2").tobytes())
        winsound.PlaySound(buf.getvalue(), winsound.SND_MEMORY)


# --------------------------------------------------------------------------- input (clicks, keys, auto clicker)

class AutoClicker(threading.Thread):
    def __init__(self, cfg):
        super().__init__(daemon=True)
        self.cfg = cfg
        self.state = {b: dict(down=False, t=0.0, toggled=False, tt=0.0) for b in ("left", "right")}

    def on_real(self, btn, pressed):
        c = self.cfg.data["clicker"]
        if not c["enabled"] or (btn == "right" and not c["m2"]):
            return
        if c["only_roblox"] and not game_focused():
            return
        s = self.state[btn]
        if pressed:
            s["down"] = True
            s["t"] = time.perf_counter()
            if c["mode"] == "Toggle":
                s["toggled"] = not s["toggled"]
                s["tt"] = s["t"]
        else:
            s["down"] = False

    def run(self):
        try:
            from pynput import mouse
        except Exception:
            return
        if IS_WIN:
            try:
                ctypes.windll.winmm.timeBeginPeriod(1)
            except Exception:
                pass
        ctl = mouse.Controller()
        btns = {"left": mouse.Button.left, "right": mouse.Button.right}
        nxt = {"left": 0.0, "right": 0.0}
        focus_ok, last_check = True, 0.0
        while True:
            busy = any(x['down'] or x['toggled'] for x in self.state.values())
            time.sleep(0.001 if busy else 0.02)
            c = self.cfg.data["clicker"]
            now = time.perf_counter()
            if now - last_check > 0.1:
                focus_ok = (not c["only_roblox"]) or game_focused()
                last_check = now
            for name in ("left", "right"):
                s = self.state[name]
                if not c["enabled"] or not focus_ok or (name == "right" and not c["m2"]):
                    s["toggled"] = False
                    nxt[name] = 0.0
                    continue
                hold = c["mode"] == "Hold"
                if hold:
                    active = s["down"] and now - s["t"] >= HOLD_DELAY
                    start = s["t"] + HOLD_DELAY
                else:
                    active, start = s["toggled"], s["tt"]
                if not active:
                    nxt[name] = 0.0
                    continue
                if now >= nxt[name]:
                    wu = WINDUP.get(c["windup"], 0.09)
                    ramp = 1.0 if wu <= 0 else min(1.0, (now - start) / wu)
                    rate = max(1.0, 3 + (c["cps"] - 3) * ramp)
                    b = btns[name]
                    try:
                        if hold:  # physical button is already down: re-press to create a fresh click
                            ctl.release(b); time.sleep(0.003); ctl.press(b)
                        else:
                            ctl.press(b); time.sleep(0.003); ctl.release(b)
                    except Exception:
                        pass
                    nxt[name] = time.perf_counter() + 1.0 / rate


class InputHub(QObject):
    mouse_btn = Signal(str, bool)
    hotkey = Signal(str)

    def __init__(self, cfg, clicker):
        super().__init__()
        self.cfg = cfg
        self.clicker = clicker
        self.clicks = collections.deque(maxlen=300)
        self.capture_cb = None
        self._kb = None
        self.mods = set()

    def cps(self):
        now = time.perf_counter()
        return sum(1 for t in list(self.clicks) if now - t <= 1.0)

    def begin_capture(self, cb):
        self.capture_cb = cb

    def start(self):
        try:
            from pynput import mouse, keyboard
        except Exception as e:
            print("pynput unavailable:", e)
            return
        self._kb = keyboard

        def mfilter(msg, data):  # injected (our own) clicks: show them, never treat them as the user's
            if msg == 0x200:  # mouse movement: nothing to do
                return False
            if data.flags & 1:
                if msg == 0x201:
                    self.clicks.append(time.perf_counter())
                if msg in (0x201, 0x202):
                    ui(lambda: self.mouse_btn.emit("left", msg == 0x201))
                elif msg in (0x204, 0x205):
                    ui(lambda: self.mouse_btn.emit("right", msg == 0x204))
                return False
            return True

        def on_click(x, y, button, pressed):
            name = "left" if button == mouse.Button.left else "right" if button == mouse.Button.right else None
            if not name:
                return
            if pressed and name == "left":
                self.clicks.append(time.perf_counter())
            self.clicker.on_real(name, pressed)
            ui(lambda: self.mouse_btn.emit(name, pressed))

        def on_press(k):
            if isinstance(k, keyboard.Key):
                name = k.name
            else:
                name = (getattr(k, "char", None) or str(k)).lower()
            mod = name.split("_")[0] if name.split("_")[0] in ("alt", "ctrl", "shift") else None
            if mod:
                self.mods.add(mod)
                if self.capture_cb:
                    return
            elif self.mods:
                name = "+".join(m for m in ("ctrl", "alt", "shift") if m in self.mods) + "+" + name
            if self.capture_cb:
                cb, self.capture_cb = self.capture_cb, None
                ui(lambda: cb(name))
                return
            ui(lambda: self.hotkey.emit(name))

        def on_release(k):
            n = k.name.split("_")[0] if isinstance(k, keyboard.Key) else ""
            self.mods.discard(n)

        kw = {"win32_event_filter": mfilter} if IS_WIN else {}
        self._ml = mouse.Listener(on_click=on_click, **kw)
        self._kl = keyboard.Listener(on_press=on_press, on_release=on_release)
        self._ml.daemon = self._kl.daemon = True
        self._ml.start()
        self._kl.start()


# --------------------------------------------------------------------------- watcher

class Watcher(QObject):
    snapshot = Signal(object)
    ready = Signal(str)
    learned = Signal(str)
    state = Signal(bool)
    message = Signal(str)

    def __init__(self, cfg, moves, stats, speaker):
        super().__init__()
        self.cfg, self.moves, self.stats, self.speaker = cfg, moves, stats, speaker
        self.running = False
        self.active = {}
        self.unk = collections.Counter()

    def start(self):
        if self.running:
            return
        reg = self.cfg.data["region"]
        if not reg or reg[2] < 20 or reg[3] < 20:
            self.message.emit("Set the cooldown area first (Cooldown area page).")
            return
        self.running = True
        self.active.clear()
        self.unk.clear()
        self.stats.begin()
        self.state.emit(True)
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        if not self.running:
            return
        self.running = False
        self.stats.end()
        self.state.emit(False)
        self.snapshot.emit([])

    def _run(self):
        import mss
        try:
            if IS_WIN:  # let the game have the CPU first
                k32 = ctypes.windll.kernel32
                k32.GetCurrentThread.restype = ctypes.c_void_p
                k32.SetThreadPriority(ctypes.c_void_p(k32.GetCurrentThread()), -1)
            with mss.mss() as sct:
                while self.running:
                    t0 = time.perf_counter()
                    s = self.cfg.data["settings"]
                    reg = self.cfg.data["region"]
                    if not game_focused():  # tabbed out: no screen reading, countdowns carry on
                        now = time.time()
                        for x in self.active.values():
                            x["last"] = now
                        self._process([], now)
                        time.sleep(0.25)
                        continue
                    shot_t = time.time()
                    img = prep(grab_region(sct, reg), s["upscale"])
                    rows = parse_rows(OCREngine.read(img), s["upscale"])
                    self._process(rows, shot_t)
                    spent = time.perf_counter() - t0
                    time.sleep(max(1.0 / s["scan_hz"] - spent, spent * 2))
        except Exception as e:
            ui(lambda: self.message.emit(f"Watcher stopped: {e}"))
            ui(self.stop)

    def _process(self, rows, t):
        s = self.cfg.data["settings"]
        seen, unknown_now = {}, set()
        for r in rows:
            name = self.moves.canonical(r["name"], s["match"])
            if name is None:
                key = r["name"].lower()
                if s["autolearn"] and len(key) >= 4 and r["rem"] is not None:
                    unknown_now.add(key)
                    self.unk[key] += 1
                    if self.unk[key] >= 3:
                        if self.moves.add(r["name"]):
                            n = r["name"]
                            ui(lambda: self.learned.emit(n))
                        name = r["name"]
                if name is None:
                    continue
            seen[name] = r["rem"]
        for k in list(self.unk):
            if k not in unknown_now:
                del self.unk[k]

        v = self.cfg.data["voice"]
        for name, rem in seen.items():
            a = self.active.get(name)
            if a is None:
                self.active[name] = dict(name=name, last=t, rem=rem, rem_t=t, total=rem or 0.0, warned=False)
                self.stats.record(name)
            else:
                a["last"] = t
                if rem is not None:
                    if a.get("done") and rem > 1.5:  # used again
                        a.update(done=False, warned=False, total=rem)
                        self.stats.record(name)
                    a["rem"], a["rem_t"] = rem, t
                    a["total"] = max(a["total"], rem)
        for name, a in list(self.active.items()):
            gone = name not in seen and t - a["last"] > s["grace"]
            over = a["rem"] is not None and a["rem"] - (t - a["rem_t"]) <= 0
            if (gone or over) and not a.get("done"):
                a["done"] = True
                self.speaker.say(name)
                ui(lambda n=name: self.ready.emit(n))
            if gone:
                del self.active[name]
            elif v["headsup"] and not a["warned"] and a["rem"] is not None:
                est = a["rem"] - (t - a["rem_t"])
                if 0 < est <= v["headsup"]:
                    a["warned"] = True
                    self.speaker.say(f"{name} in {v['headsup']}")
        snap = [dict(a) for a in self.active.values() if not a.get("done")]
        ui(lambda: self.snapshot.emit(snap))


# --------------------------------------------------------------------------- drawing helpers

def qcol(c, alpha=None):
    col = QtGui.QColor(c)
    if alpha is not None:
        col.setAlphaF(alpha)
    return col


def keys_metrics(k):
    s, sp, pad = k["size"], k["spacing"], 6
    ch = int(s * 0.42) if k["show_cps"] else 0
    w = 2 * s + sp + pad * 2
    h = s + (ch + 6 if k["show_cps"] else 0) + pad * 2
    return w, h, s, sp, pad, ch


def draw_keys(p, k, pressed, cps):
    w, h, s, sp, pad, ch = keys_metrics(k)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    rad = min(k["round"], s / 2)
    for i, (lab, pr) in enumerate((("M1", pressed.get("left")), ("M2", pressed.get("right")))):
        r = QRectF(pad + i * (s + sp), pad, s, s)
        p.setBrush(qcol(k["pressed"] if pr else k["key"]))
        p.setPen(QtGui.QPen(qcol(k["border"]), 1.5))
        p.drawRoundedRect(r, rad, rad)
        f = QtGui.QFont("Segoe UI")
        f.setBold(True)
        f.setPixelSize(max(8, int(s * 0.3)))
        p.setFont(f)
        p.setPen(qcol(k["ptext"] if pr else k["text"]))
        p.drawText(r, Qt.AlignCenter, lab)
    if k["show_cps"]:
        r = QRectF(pad + s * 0.12, pad + s + 6, 2 * s + sp - s * 0.24, ch)
        p.setBrush(qcol(k["key"], 0.95))
        p.setPen(QtGui.QPen(qcol(k["border"]), 1))
        p.drawRoundedRect(r, ch / 2, ch / 2)
        f = QtGui.QFont("Segoe UI")
        f.setBold(True)
        f.setPixelSize(max(8, int(ch * 0.5)))
        p.setFont(f)
        p.setPen(qcol(k["text"]))
        p.drawText(r, Qt.AlignCenter, f"{cps} CPS")


def timers_size(n, scale):
    return int(260 * scale), int((n * 38 + 14) * scale)


def draw_timers(p, rows, k, scale):
    """rows: [(name, remaining, total)], k: the timer settings"""
    w, h = timers_size(len(rows), scale)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(qcol(k["card"], 0.92))
    r = k["round"] * scale
    p.drawRoundedRect(QRectF(0, 0, w, h), r, r)
    f = QtGui.QFont("Segoe UI")
    f.setBold(True)
    f.setPixelSize(max(8, int(13 * scale)))
    p.setFont(f)
    for i, (name, rem, total) in enumerate(rows):
        y = (7 + i * 38) * scale
        p.setPen(qcol(k["name"]))
        p.drawText(QRectF(14 * scale, y, w - 80 * scale, 20 * scale), Qt.AlignVCenter | Qt.AlignLeft, name)
        p.setPen(qcol(k["time"]))
        p.drawText(QRectF(w - 64 * scale, y, 50 * scale, 20 * scale), Qt.AlignVCenter | Qt.AlignRight,
                   f"{rem:.1f}s" if rem is not None else "…")
        p.setPen(Qt.NoPen)
        bw, bh, by = w - 28 * scale, 6 * scale, y + 23 * scale
        p.setBrush(qcol(k["bar"]))
        p.drawRoundedRect(QRectF(14 * scale, by, bw, bh), bh / 2, bh / 2)
        if rem is not None and total:
            frac = max(0.0, min(1.0, rem / total))
            p.setBrush(qcol(k["name"]))
            p.drawRoundedRect(QRectF(14 * scale, by, max(bh, bw * frac), bh), bh / 2, bh / 2)


DEMO_ROWS = [("Twin Flame Dragons", 12), ("Fireball", 8), ("Kunai Throw", 5)]


def demo_rows():
    out = []
    for name, total in DEMO_ROWS:
        rem = total - ((time.time() * 0.8) % total)
        out.append((name, rem, total))
    return out


# --------------------------------------------------------------------------- overlays

class Overlay(QtWidgets.QWidget):
    def __init__(self, ctx, key):
        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
        super().__init__(None, flags)
        self.ctx, self.key = ctx, key
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowFlag(Qt.WindowTransparentForInput, True)
        self.move_mode = False
        self._off = None
        self.resize_to_content()
        pos = ctx.cfg.data[key]["pos"]
        self.move(pos[0], pos[1])
        self.tick = QTimer(self)
        self.tick.timeout.connect(self._tick)
        self.last_look = None
        self.tick.start(100)

    def state(self):
        return None

    def content_size(self):
        return 10, 10

    def resize_to_content(self):
        w, h = self.content_size()
        if self.size() != QtCore.QSize(w, h):
            self.setFixedSize(w, h)

    def _tick(self):
        if not self.isVisible():
            return
        look = repr((self.state(), self.ctx.cfg.data[self.key], self.move_mode))
        if look != self.last_look:  # redraw only when something changed
            self.last_look = look
            self.resize_to_content()
            self.update()

    def set_move_mode(self, on):
        self.move_mode = on
        vis = self.isVisible()
        self.setWindowFlag(Qt.WindowTransparentForInput, not on)
        if vis or on:
            self.show()

    def paint_content(self, p):
        pass

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        self.paint_content(p)
        if self.move_mode:
            p.setBrush(Qt.NoBrush)
            pen = QtGui.QPen(QtGui.QColor("white"), 1.2, Qt.DashLine)
            p.setPen(pen)
            p.drawRect(QRect(0, 0, self.width() - 1, self.height() - 1))
            f = QtGui.QFont("Segoe UI")
            f.setPixelSize(10)
            p.setFont(f)
            tag = QRect(0, -0, 74, 14)
            p.fillRect(tag, QtGui.QColor(255, 255, 255, 235))
            p.setPen(QtGui.QColor("#111"))
            p.drawText(tag, Qt.AlignCenter, "Drag to move")

    def mousePressEvent(self, e):
        if self.move_mode and e.button() == Qt.LeftButton:
            self._off = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._off is not None:
            self.move(e.globalPosition().toPoint() - self._off)

    def mouseReleaseEvent(self, e):
        if self._off is not None:
            self._off = None
            self.ctx.cfg.data[self.key]["pos"] = [self.x(), self.y()]
            self.ctx.cfg.save()


class KeyOverlay(Overlay):
    def __init__(self, ctx):
        self.pressed = {}
        super().__init__(ctx, "keys")
        self.tick.setInterval(50)

    def state(self):
        return sorted(self.pressed.items()), self.ctx.hub.cps()

    def content_size(self):
        w, h, *_ = keys_metrics(self.ctx.cfg.data["keys"])
        return int(w), int(h)

    def paint_content(self, p):
        draw_keys(p, self.ctx.cfg.data["keys"], self.pressed, self.ctx.hub.cps())


class TimerOverlay(Overlay):
    def __init__(self, ctx):
        self.rows = []
        super().__init__(ctx, "timer")

    def state(self):
        return [(n, None if r is None else round(r, 1)) for n, r, _ in self._rows_now()]

    def _rows_now(self):
        t = self.ctx.cfg.data["timer"]
        if not self.rows and self.move_mode:
            return demo_rows()[: t["max"]]
        now = time.time()
        out = []
        for a in self.rows[: t["max"]]:
            rem = None if a["rem"] is None else max(0.0, a["rem"] - (now - a["rem_t"]))
            out.append((a["name"], rem, a["total"]))
        return out

    def content_size(self):
        n = max(1, len(self._rows_now()))
        return timers_size(n, self.ctx.cfg.data["timer"]["size"] / 100.0)

    def paint_content(self, p):
        rows = self._rows_now()
        if rows:
            draw_timers(p, rows, self.ctx.cfg.data["timer"], self.ctx.cfg.data["timer"]["size"] / 100.0)

    def _tick(self):
        op = self.ctx.cfg.data["timer"]["opacity"] / 100.0
        if abs(self.windowOpacity() - op) > 0.01:
            self.setWindowOpacity(op)
        super()._tick()


class KillOverlay(Overlay):
    def __init__(self, ctx):
        super().__init__(ctx, "kills")

    def state(self):
        return self.ctx.kills.counts()

    def content_size(self):
        return 190, 40 + 26 * 4

    def paint_content(self, p):
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.content_size()
        p.setPen(Qt.NoPen)
        p.setBrush(qcol(self.ctx.cfg.data["timer"]["card"], 0.92))
        p.drawRoundedRect(QRectF(0, 0, w, h), 14, 14)
        f = QtGui.QFont("Segoe UI")
        f.setPixelSize(10)
        f.setBold(True)
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 1.5)
        p.setFont(f)
        p.setPen(qcol("#9a9aa5"))
        p.drawText(QRectF(14, 8, w - 28, 18), Qt.AlignVCenter, "KILLS TODAY")
        f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 0)
        f.setPixelSize(13)
        p.setFont(f)
        for i, (name, n) in enumerate(zip(KILL_NAMES, self.ctx.kills.counts())):
            y = 32 + i * 26
            p.setPen(Qt.NoPen)
            p.setBrush(qcol(KILL_COLORS[i]))
            p.drawEllipse(QRectF(14, y + 8, 8, 8))
            p.setPen(qcol("#ededf0"))
            p.drawText(QRectF(30, y, w - 70, 24), Qt.AlignVCenter, name)
            p.drawText(QRectF(w - 50, y, 36, 24), Qt.AlignVCenter | Qt.AlignRight, str(n))


class OverlayManager(QObject):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.keys, self.timers, self.kills = KeyOverlay(ctx), TimerOverlay(ctx), KillOverlay(ctx)
        self.moving = False
        self.suspended = False
        self.t = QTimer(self)
        self.t.timeout.connect(self.tick)
        self.t.start(250)

    def tick(self):
        focus = game_focused() or own_focused()
        for ov, key in ((self.keys, "keys"), (self.timers, "timer"), (self.kills, "kills")):
            c = self.ctx.cfg.data[key]
            want = (not self.suspended) and c["show"] and (self.moving or not c["only_roblox"] or focus)
            if key == "timer" and not self.moving and not ov.rows:
                want = False
            if want and not ov.isVisible():
                ov.show()
            elif not want and ov.isVisible():
                ov.hide()

    def set_moving(self, on):
        self.moving = on
        self.keys.set_move_mode(on)
        self.timers.set_move_mode(on)
        self.kills.set_move_mode(on)
        self.tick()

    def close(self):
        self.keys.close()
        self.timers.close()
        self.kills.close()


# --------------------------------------------------------------------------- tiny widget kit

class Switch(QtWidgets.QAbstractButton):
    def __init__(self, checked=False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(40, 22)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(qcol(THEME["accent"] if self.isChecked() else THEME["border"]))
        p.drawRoundedRect(self.rect(), 11, 11)
        x = 20 if self.isChecked() else 2
        p.setBrush(QtGui.QColor("#ffffff"))
        p.drawEllipse(QRectF(x, 2, 18, 18))


class Segmented(QtWidgets.QFrame):
    def __init__(self, options, current, cb):
        super().__init__()
        self.setObjectName("seg")
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.group = QtWidgets.QButtonGroup(self)
        self.group.setExclusive(True)
        self.btns = {}
        for o in options:
            b = QtWidgets.QPushButton(str(o))
            b.setCheckable(True)
            b.setProperty("seg", True)
            b.setCursor(Qt.PointingHandCursor)
            b.setChecked(o == current)
            b.clicked.connect(lambda _=False, o=o: cb(o))
            self.group.addButton(b)
            lay.addWidget(b)
            self.btns[o] = b

    def set(self, o):
        if o in self.btns:
            self.btns[o].setChecked(True)


class SliderRow(QtWidgets.QWidget):
    def __init__(self, label, lo, hi, val, fmt, cb):
        super().__init__()
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel(label))
        top.addStretch()
        self.val = QtWidgets.QLabel(fmt(val))
        self.val.setObjectName("muted")
        top.addWidget(self.val)
        v.addLayout(top)
        self.s = QtWidgets.QSlider(Qt.Horizontal)
        self.s.setRange(lo, hi)
        self.s.setValue(val)
        self.s.valueChanged.connect(lambda x: (self.val.setText(fmt(x)), cb(x)))
        v.addWidget(self.s)


class SwitchRow(QtWidgets.QWidget):
    def __init__(self, label, sub, checked, cb):
        super().__init__()
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        v = QtWidgets.QVBoxLayout()
        v.setSpacing(1)
        v.addWidget(QtWidgets.QLabel(label))
        if sub:
            s = QtWidgets.QLabel(sub)
            s.setObjectName("muted")
            s.setWordWrap(True)
            v.addWidget(s)
        h.addLayout(v, 1)
        self.sw = Switch(checked)
        self.sw.toggled.connect(cb)
        h.addWidget(self.sw)


class ColorButton(QtWidgets.QPushButton):
    def __init__(self, label, color, cb):
        super().__init__()
        self.label, self.color, self.cb = label, color, cb
        self.clicked.connect(self.pick)
        self.setCursor(Qt.PointingHandCursor)
        self.refresh()

    def refresh(self):
        pm = QtGui.QPixmap(16, 16)
        pm.fill(qcol(self.color))
        self.setIcon(QtGui.QIcon(pm))
        self.setText(f"  {self.label}   {self.color.upper()}")
        self.setStyleSheet("text-align:left;")

    def set_color(self, c):
        self.color = c
        self.refresh()

    def pick(self):
        c = QtWidgets.QColorDialog.getColor(qcol(self.color), self, "Pick a color")
        if c.isValid():
            self.color = c.name()
            self.refresh()
            self.cb(self.color)


class KeyBindButton(QtWidgets.QPushButton):
    def __init__(self, hub, get, setter, suffix=""):
        super().__init__()
        self.hub, self.get, self.setter, self.suffix = hub, get, setter, suffix
        self.clicked.connect(self.begin)
        self.refresh()

    def refresh(self):
        self.setText(self.get().upper() + self.suffix)

    def begin(self):
        self.setText("Press a key…  (Esc cancels)")

        def got(name):
            if name != "esc":
                self.setter(name)
            self.refresh()
        self.hub.begin_capture(got)


def make_card(title=None, sub=None):
    f = QtWidgets.QFrame()
    f.setObjectName("card")
    l = QtWidgets.QVBoxLayout(f)
    l.setContentsMargins(18, 16, 18, 16)
    l.setSpacing(12)
    if title:
        t = QtWidgets.QLabel(title)
        t.setObjectName("cardtitle")
        l.addWidget(t)
    if sub:
        s = QtWidgets.QLabel(sub)
        s.setObjectName("muted")
        s.setWordWrap(True)
        l.addWidget(s)
    return f, l


def label(text, name=None, wrap=False):
    l = QtWidgets.QLabel(text)
    if name:
        l.setObjectName(name)
    l.setWordWrap(wrap)
    return l


class Page(QtWidgets.QScrollArea):
    def __init__(self, title, sub):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        inner = QtWidgets.QWidget()
        self.setWidget(inner)
        self.root = QtWidgets.QVBoxLayout(inner)
        self.root.setContentsMargins(28, 24, 28, 24)
        self.root.setSpacing(16)
        head = QtWidgets.QHBoxLayout()
        left = QtWidgets.QVBoxLayout()
        left.setSpacing(2)
        left.addWidget(label(title, "h1"))
        left.addWidget(label(sub, "muted", True))
        head.addLayout(left, 1)
        self.actions = QtWidgets.QHBoxLayout()
        head.addLayout(self.actions)
        self.root.addLayout(head)

    def finish(self):
        self.root.addStretch()

    def on_show(self):
        pass


class PreviewBox(QtWidgets.QWidget):
    def __init__(self, painter_fn, height=190):
        super().__init__()
        self.fn = painter_fn
        self.setMinimumHeight(height)
        self.t = QTimer(self)
        self.t.timeout.connect(self.update)
        self.t.start(60)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        g = QtGui.QLinearGradient(0, 0, self.width(), self.height())
        g.setColorAt(0, qcol(THEME["panel2"]))
        g.setColorAt(1, qcol(THEME["bg"]))
        p.setBrush(g)
        p.setPen(QtGui.QPen(qcol(THEME["border"])))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 10, 10)
        self.fn(p, self)


# --------------------------------------------------------------------------- region picker

class RegionPicker(QtWidgets.QWidget):
    picked = Signal(tuple)
    cancelled = Signal()

    def __init__(self, qimg, origin):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setWindowIcon(app_icon())
        self.img, self.origin = qimg, origin
        self.a = self.b = None
        self.setCursor(Qt.CrossCursor)

    def target(self):
        iw, ih = self.img.width(), self.img.height()
        sc = min(self.width() / iw, self.height() / ih)
        w, h = iw * sc, ih * sc
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), sc

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor("black"))
        tr, _ = self.target()
        p.drawImage(tr, self.img)
        p.fillRect(self.rect(), QtGui.QColor(0, 0, 0, 110))
        if self.a and self.b:
            r = QRect(self.a, self.b).normalized()
            p.drawImage(QRectF(r), self.img, self._src(r))
            p.setPen(QtGui.QPen(qcol(THEME["accent"]), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)
        p.setPen(QtGui.QColor("white"))
        p.drawText(20, 30, "Drag a box around your cooldown list.  Esc to cancel.")

    def _src(self, r):
        tr, sc = self.target()
        return QRectF((r.x() - tr.x()) / sc, (r.y() - tr.y()) / sc, r.width() / sc, r.height() / sc)

    def mousePressEvent(self, e):
        self.a = self.b = e.position().toPoint()

    def mouseMoveEvent(self, e):
        self.b = e.position().toPoint()
        self.update()

    def mouseReleaseEvent(self, e):
        self.b = e.position().toPoint()
        r = QRect(self.a, self.b).normalized()
        self.close()
        if r.width() > 15 and r.height() > 15:
            s = self._src(r)
            self.picked.emit((int(self.origin[0] + s.x()), int(self.origin[1] + s.y()), int(s.width()), int(s.height())))
        else:
            self.cancelled.emit()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()
            self.cancelled.emit()


# --------------------------------------------------------------------------- pages

class OverviewPage(Page):
    def __init__(self, ctx):
        super().__init__("Overview", "Start watching, then play. Kairo calls out each move the moment it's ready.")
        self.ctx, self.snap = ctx, []
        self.move_btn = QtWidgets.QPushButton("Move overlays on screen")
        self.move_btn.clicked.connect(self.toggle_move)
        self.actions.addWidget(self.move_btn)
        card, l = make_card()
        row = QtWidgets.QHBoxLayout()
        left = QtWidgets.QVBoxLayout()
        self.status = label("Paused", "bigstatus")
        self.info = label("", "muted", True)
        left.addWidget(self.status)
        left.addWidget(self.info)
        row.addLayout(left, 1)
        self.go = QtWidgets.QPushButton("Start watching")
        self.go.setObjectName("primary")
        self.go.clicked.connect(ctx.toggle_watch)
        row.addWidget(self.go)
        l.addLayout(row)
        self.warn = label("", "warn", True)
        l.addWidget(self.warn)
        self.root.addWidget(card)
        tiles = QtWidgets.QHBoxLayout()
        tiles.setSpacing(16)
        self.tiles = []
        for title in ("Moves known", "On cooldown", "Session time"):
            c, cl = make_card()
            cl.addWidget(label(title, "muted"))
            self.tiles.append(label("0", "stat"))
            cl.addWidget(self.tiles[-1])
            tiles.addWidget(c)
        self.root.addLayout(tiles)
        c, cl = make_card("Live cooldowns")
        cl.addWidget(PreviewBox(self.paint_live, 340))
        self.last = label("", "muted", True)
        cl.addWidget(self.last)
        self.root.addWidget(c)
        self.finish()

    def paint_live(self, p, w):
        now = time.time()
        rows = [(a["name"], None if a["rem"] is None else max(0, a["rem"] - (now - a["rem_t"])), a["total"])
                for a in self.snap][:8]
        if not rows:
            p.setPen(qcol(THEME["muted"]))
            p.drawText(w.rect(), Qt.AlignCenter, "Nothing on cooldown")
            return
        k = self.ctx.cfg.data["timer"]
        tw, th = timers_size(len(rows), 1.2)
        p.translate((w.width() - tw) / 2, (w.height() - th) / 2)
        draw_timers(p, rows, k, 1.2)

    def toggle_move(self):
        on = not self.ctx.overlays.moving
        self.ctx.set_moving(on)

    def refresh(self, watching):
        self.status.setText("● Watching" if watching else "● Paused")
        self.status.setStyleSheet(f"color:{THEME['accent'] if watching else '#fbbf24'};")
        self.go.setText("Stop watching" if watching else "Start watching")
        reg = self.ctx.cfg.data["region"]
        self.info.setText(("Cooldown area set: %d × %d. " % (reg[2], reg[3]) if reg else "No cooldown area yet. ") +
                          f"{len(self.ctx.moves.names)} moves known. Start/stop with "
                          f"{self.ctx.cfg.data['settings']['watch_key'].upper()}.")
        self.move_btn.setText("Done moving" if self.ctx.overlays.moving else "Move overlays on screen")
        self.warn.setText(self.overlap_warning())

    def overlap_warning(self):
        reg = self.ctx.cfg.data["region"]
        if not reg:
            return ""
        r = QRect(reg[0], reg[1], reg[2], reg[3])
        for ov, key in ((self.ctx.overlays.timers, "timer"), (self.ctx.overlays.keys, "keys")):
            if self.ctx.cfg.data[key]["show"] and r.intersects(QRect(ov.x(), ov.y(), ov.width(), ov.height())):
                return "⚠ An overlay sits on top of your cooldown area, so Kairo may read its own text. Drag it elsewhere."
        return ""

    def set_now(self, snap):
        self.snap = snap
        self.tiles[0].setText(str(len(self.ctx.moves.names)))
        self.tiles[1].setText(str(len(snap)))
        self.tiles[2].setText(fmt_hm(self.ctx.stats.session_seconds()))
        self.update()

    def on_show(self):
        self.refresh(self.ctx.watcher.running)
        self.set_now(self.snap)


class AreaPage(Page):
    def __init__(self, ctx):
        super().__init__("Cooldown area", "Show Kairo where your cooldowns appear. Once per resolution.")
        self.ctx = ctx
        self.picker = None
        b1 = QtWidgets.QPushButton("Test reading")
        b2 = QtWidgets.QPushButton("Draw it myself")
        b3 = QtWidgets.QPushButton("Find automatically")
        b3.setObjectName("primary")
        b1.clicked.connect(self.test)
        b2.clicked.connect(self.draw)
        b3.clicked.connect(self.find)
        for b in (b1, b2, b3):
            self.actions.addWidget(b)
        row = QtWidgets.QHBoxLayout()
        card, l = make_card("Current area", "Kairo only reads inside this box.")
        self.view = QtWidgets.QLabel("Run a test to see what Kairo sees")
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumHeight(190)
        self.view.setObjectName("viewbox")
        l.addWidget(self.view)
        self.parsed = label("", "muted", True)
        l.addWidget(self.parsed)
        self.meta = label("", "muted")
        l.addWidget(self.meta)
        self.status = label("", "warn", True)
        l.addWidget(self.status)
        row.addWidget(card, 3)
        card2, l2 = make_card("How it works")
        for i, (t, d) in enumerate([
            ("Find automatically", "You get 5 seconds to switch to Roblox. Use a move so its cooldown is on screen and Kairo finds the list."),
            ("Check the box", "Make it taller if your list gets longer. If it can't find it, drag a box yourself."),
            ("Test, then play", "Test reading shows what comes out. Then press Start watching on the Overview.")]):
            l2.addWidget(label(f"{i + 1}.  {t}", "cardtitle"))
            l2.addWidget(label(d, "muted", True))
        row.addWidget(card2, 2)
        self.root.addLayout(row)
        self.finish()

    def on_show(self):
        reg = self.ctx.cfg.data["region"]
        if reg:
            self.meta.setText(f"Size {reg[2]} × {reg[3]}    Position {reg[0]}, {reg[1]}    {self.screen_name(reg)}")
        else:
            self.meta.setText("Not set yet.")

    @staticmethod
    def screen_name(reg):
        try:
            import mss
            with mss.mss() as sct:
                cx, cy = reg[0] + reg[2] // 2, reg[1] + reg[3] // 2
                for i, m in enumerate(sct.monitors[1:], 1):
                    if m["left"] <= cx < m["left"] + m["width"] and m["top"] <= cy < m["top"] + m["height"]:
                        return "Main monitor" if i == 1 else f"Monitor {i}"
        except Exception:
            pass
        return ""

    def set_region(self, reg):
        self.ctx.cfg.data["region"] = list(reg)
        self.ctx.cfg.save()
        self.on_show()
        self.test()

    # -- test
    def test(self):
        reg = self.ctx.cfg.data["region"]
        if not reg:
            self.status.setText("Set the area first.")
            return
        self.status.setText("Reading…")
        s = self.ctx.cfg.data["settings"]

        def work():
            try:
                import mss
                with mss.mss() as sct:
                    img = grab_region(sct, reg)
                rows = parse_rows(OCREngine.read(prep(img, s["upscale"])), s["upscale"])
                lines = []
                for r in rows:
                    c = self.ctx.moves.canonical(r["name"], s["match"])
                    t = "" if r["rem"] is None else f"  {r['rem']}s"
                    lines.append(f"{r['name']}{t}   →  " + (c if c else "unknown move"))
                ui(lambda: self.show_test(img, lines))
            except Exception as e:
                ui(lambda: self.status.setText(f"Couldn't read: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def show_test(self, img, lines):
        h, w = img.shape[:2]
        qi = QtGui.QImage(img.data, w, h, 3 * w, QtGui.QImage.Format_BGR888).copy()
        self.view.setPixmap(QtGui.QPixmap.fromImage(qi).scaled(self.view.width() - 8, 260, Qt.KeepAspectRatio,
                                                               Qt.SmoothTransformation))
        self.parsed.setText("\n".join(lines) if lines else "No text found. Use a move first so a cooldown is showing.")
        self.status.setText("")

    # -- draw myself
    def grab_all(self):
        import mss
        with mss.mss() as sct:
            m = sct.monitors[0]
            shot = sct.grab(m)
        qi = QtGui.QImage(shot.bgra, shot.width, shot.height, QtGui.QImage.Format_RGB32).copy()
        return qi, (m["left"], m["top"])

    def draw(self):
        self.ctx.main.showMinimized()
        self.ctx.overlays.suspended = True
        self.ctx.overlays.tick()
        QTimer.singleShot(450, self._draw2)

    def _draw2(self):
        qi, origin = self.grab_all()
        self.picker = RegionPicker(qi, origin)
        self.picker.picked.connect(self._picked)
        self.picker.cancelled.connect(self._restore)
        self.picker.showFullScreen()

    def _picked(self, reg):
        self._restore()
        self.set_region(reg)

    def _restore(self):
        self.ctx.overlays.suspended = False
        self.ctx.main.showNormal()
        self.ctx.main.activateWindow()

    # -- find automatically
    def find(self):
        self.count = 5
        self.ctx.main.showMinimized()
        self.ctx.overlays.suspended = True
        self.ctx.overlays.tick()
        self.status.setText("Switch to Roblox and use a move…  5")
        self.t = QTimer(self)
        self.t.timeout.connect(self._count)
        self.t.start(1000)

    def _count(self):
        self.count -= 1
        if self.count > 0:
            self.status.setText(f"Switch to Roblox and use a move…  {self.count}")
            return
        self.t.stop()
        s = self.ctx.cfg.data["settings"]

        def work():
            try:
                import mss
                with mss.mss() as sct:
                    m = sct.monitors[0]
                    img = np.ascontiguousarray(np.array(sct.grab(m))[:, :, :3])
                rows = parse_rows(OCREngine.read(img))
                known = [r for r in rows if r["rem"] is not None and self.ctx.moves.canonical(r["name"], 0.8)]
                reg = None
                if known:
                    x0 = min(r["box"][0] for r in known) - 14
                    y0 = min(r["box"][1] for r in known) - 14
                    x1 = max(r["box"][2] for r in known) + 14
                    y1 = max(r["box"][3] for r in known) + 150  # room for a longer list
                    x0, y0 = max(0, x0), max(0, y0)
                    x1, y1 = min(img.shape[1], x1), min(img.shape[0], y1)
                    reg = (int(m["left"] + x0), int(m["top"] + y0), int(x1 - x0), int(y1 - y0))
                ui(lambda: self._found(reg))
            except Exception as e:
                ui(lambda: self._found(None, str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _found(self, reg, err=""):
        self.ctx.overlays.suspended = False
        self.ctx.main.showNormal()
        self.ctx.main.activateWindow()
        if reg:
            self.status.setText("Found it. Check the box below.")
            self.set_region(reg)
        else:
            self.status.setText(err or "Couldn't find a cooldown list. Use a move right when the timer starts, "
                                       "or use “Draw it myself”.")


class VoicePage(Page):
    def __init__(self, ctx):
        super().__init__("Voice", "Choose who calls out your moves, and how fast.")
        self.ctx = ctx
        v = ctx.cfg.data["voice"]
        pv = QtWidgets.QPushButton("Preview")
        pv.setObjectName("primary")
        pv.clicked.connect(lambda: ctx.speaker.say("Water Dragon"))
        self.actions.addWidget(pv)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(16)
        self.vcard, self.vl = make_card("Voices", "Built into Windows. Add more in Windows Settings → Time & language → Speech.")
        self.group = QtWidgets.QButtonGroup(self)
        row.addWidget(self.vcard, 3)
        right = QtWidgets.QVBoxLayout()
        c1, l1 = make_card()
        l1.addWidget(SliderRow("Speed", -10, 10, v["speed"], lambda x: f"{x:+d}", lambda x: self.setv("speed", x)))
        right.addWidget(c1)
        c2, l2 = make_card()
        l2.addWidget(SliderRow("Volume", 0, 100, v["volume"], lambda x: f"{x}%", lambda x: self.setv("volume", x)))
        right.addWidget(c2)
        c3, l3 = make_card("Heads-up warning", "Off: only says when a move is ready.")
        names = ["Off", "2s", "3s", "5s"]
        cur = "Off" if not v["headsup"] else f"{v['headsup']}s"
        l3.addWidget(Segmented(names, cur, lambda o: self.setv("headsup", 0 if o == "Off" else int(o[:-1]))))
        right.addWidget(c3)
        c4, l4 = make_card()
        l4.addWidget(SwitchRow("Beep instead of speaking", "A short tone instead of the move's name.",
                               v["beep"], lambda b: self.setv("beep", b)))
        right.addWidget(c4)
        row.addLayout(right, 2)
        self.root.addLayout(row)
        self.finish()
        self.built = False

    def setv(self, k, val):
        self.ctx.cfg.data["voice"][k] = val
        self.ctx.cfg.save()

    def on_show(self):
        if self.built or not self.ctx.speaker.ready.is_set():
            return
        self.built = True
        cur = self.ctx.cfg.data["voice"]["id"]
        voices = self.ctx.speaker.voices
        if not voices:
            self.vl.addWidget(label("No Windows voices found" + (f": {self.ctx.speaker.error}" if self.ctx.speaker.error else "."),
                                    "warn", True))
            return
        for i, (vid, name) in enumerate(voices):
            rb = QtWidgets.QRadioButton(name.replace("Microsoft ", ""))
            rb.setChecked(vid == cur or (not cur and i == 0))
            rb.toggled.connect(lambda on, vid=vid: on and self.setv("id", vid))
            self.group.addButton(rb)
            self.vl.addWidget(rb)
        self.vl.addStretch()


class MovesPage(Page):
    def __init__(self, ctx):
        super().__init__("Moves", "Misread names are matched to this list, so Kairo always says them right.")
        self.ctx = ctx
        card, l = make_card("Your moves", "New moves are added automatically when Kairo reads them clearly on your cooldown list.")
        self.count = label("", "muted")
        l.addWidget(self.count)
        row = QtWidgets.QHBoxLayout()
        self.inp = QtWidgets.QLineEdit()
        self.inp.setPlaceholderText("Add a move, e.g. Twin Flame Dragons  (separate several with commas)")
        self.inp.returnPressed.connect(self.add)
        b = QtWidgets.QPushButton("Add")
        b.clicked.connect(self.add)
        row.addWidget(self.inp, 1)
        row.addWidget(b)
        l.addLayout(row)
        self.filter = QtWidgets.QLineEdit()
        self.filter.setPlaceholderText("Search moves…")
        self.filter.textChanged.connect(self.rebuild)
        l.addWidget(self.filter)
        self.list = QtWidgets.QVBoxLayout()
        self.list.setSpacing(2)
        l.addLayout(self.list)
        self.root.addWidget(card)
        self.finish()
        self.rebuild()

    def add(self):
        for n in re.split(r"[,\n]", self.inp.text()):
            if n.strip():
                self.ctx.moves.add(n)
        self.inp.clear()
        self.rebuild()

    def rebuild(self):
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.deleteLater()
        q = self.filter.text().lower()
        names = [m for m in self.ctx.moves.names if q in m.lower()]
        self.count.setText(f"{len(self.ctx.moves.names)} moves")
        for n in names:
            r = QtWidgets.QFrame()
            r.setObjectName("row")
            h = QtWidgets.QHBoxLayout(r)
            h.setContentsMargins(8, 4, 8, 4)
            t = QtWidgets.QPushButton("🔊")
            t.setFixedWidth(34)
            t.clicked.connect(lambda _=False, n=n: self.ctx.speaker.say(n))
            x = QtWidgets.QPushButton("✕")
            x.setFixedWidth(34)
            x.clicked.connect(lambda _=False, n=n: (self.ctx.moves.remove(n), self.rebuild()))
            h.addWidget(t)
            h.addWidget(QtWidgets.QLabel(n), 1)
            h.addWidget(x)
            self.list.addWidget(r)

    def on_show(self):
        self.rebuild()


class BarRow(QtWidgets.QWidget):
    def __init__(self, name, val, mx):
        super().__init__()
        self.name, self.val, self.mx = name, val, max(1, mx)
        self.setFixedHeight(26)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(qcol(THEME["text"]))
        p.drawText(QRect(0, 0, 170, 26), Qt.AlignVCenter, self.name)
        bar = QRectF(175, 10, self.width() - 175 - 50, 6)
        p.setPen(Qt.NoPen)
        p.setBrush(qcol(THEME["border"]))
        p.drawRoundedRect(bar, 3, 3)
        p.setBrush(qcol(THEME["accent"]))
        p.drawRoundedRect(QRectF(bar.x(), bar.y(), bar.width() * self.val / self.mx, 6), 3, 3)
        p.setPen(qcol(THEME["muted"]))
        p.drawText(QRect(self.width() - 44, 0, 44, 26), Qt.AlignVCenter | Qt.AlignRight, str(self.val))


class KillChart(QtWidgets.QWidget):
    def __init__(self, kills):
        super().__init__()
        self.kills = kills
        self.setMinimumHeight(190)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        days = self.kills.last_days(14)
        mx = max([sum(v) for _, v in days] + [1])
        bw, base, top = self.width() / len(days), self.height() - 24, 8
        f = QtGui.QFont("Segoe UI")
        f.setPixelSize(11)
        p.setFont(f)
        for i, (lab, v) in enumerate(days):
            x, y, wid = i * bw + bw * 0.18, base, bw * 0.64
            p.setPen(Qt.NoPen)
            for j, c in enumerate(v):
                if c:
                    hh = (base - top) * c / mx
                    y -= hh
                    p.setBrush(qcol(KILL_COLORS[j]))
                    p.drawRoundedRect(QRectF(x, y, wid, hh), 3, 3)
            if not sum(v):
                p.setBrush(qcol(THEME["border"]))
                p.drawRect(QRectF(x, base - 2, wid, 2))
            p.setPen(qcol(THEME["text"] if i == len(days) - 1 else THEME["muted"]))
            p.drawText(QRectF(i * bw, base + 5, bw, 16), Qt.AlignCenter, lab)


class KillPage(Page):
    def __init__(self, ctx):
        super().__init__("Kill tracker", "Count your Bloodlines kills. Press a hotkey in-game, or use the buttons.")
        self.ctx, self.k = ctx, ctx.cfg.data["kills"]
        undo = QtWidgets.QPushButton("Undo last")
        undo.clicked.connect(lambda: self.act(None))
        self.actions.addWidget(undo)
        self.actions.addWidget(QtWidgets.QLabel("Show on screen"))
        sw = Switch(self.k["show"])
        sw.toggled.connect(lambda v: self.put("show", v))
        self.actions.addWidget(sw)
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(14)
        self.nums = []
        for i, name in enumerate(KILL_NAMES):
            c, l = make_card()
            l.addWidget(QtWidgets.QLabel(f'<span style="color:{KILL_COLORS[i]}">●</span>  {name}'))
            row = QtWidgets.QHBoxLayout()
            n = label("0", "stat")
            self.nums.append(n)
            row.addWidget(n, 1)
            for txt, d in (("−", -1), ("+", 1)):
                b = QtWidgets.QPushButton(txt)
                b.setFixedSize(34, 34)
                plus = d > 0
                b.setStyleSheet(
                    "QPushButton { padding:0px; font-size:20px; font-weight:700; border-radius:9px; "
                    f"background:{'#f4f4f5' if plus else THEME['panel2']}; "
                    f"color:{'#111' if plus else THEME['text']}; "
                    f"border:1px solid {'#f4f4f5' if plus else THEME['border']}; }}"
                    f"QPushButton:hover {{ background:{'#ffffff' if plus else THEME['border']}; }}")
                b.clicked.connect(lambda _=False, i=i, d=d: self.act(i, d))
                row.addWidget(b)
            l.addLayout(row)
            self.hk = getattr(self, "hk", [])
            self.hk.append(label("", "muted"))
            l.addWidget(self.hk[-1])
            top.addWidget(c)
        c, l = make_card()
        l.addWidget(label("Today's total", "muted"))
        self.total = label("0", "stat")
        l.addWidget(self.total)
        top.addWidget(c)
        self.root.addLayout(top)
        bottom = QtWidgets.QHBoxLayout()
        bottom.setSpacing(14)
        c, l = make_card("Kills per day", "Last 14 days")
        self.chart = KillChart(ctx.kills)
        l.addWidget(self.chart)
        self.sum = label("", "muted", True)
        l.addWidget(self.sum)
        bottom.addWidget(c, 3)
        c2, l2 = make_card("Hotkeys", "Work while you're in Roblox. Click one, then press the new keys.")
        for i, name in enumerate(KILL_NAMES):
            l2.addLayout(self.keyrow(f"{name} +1", lambda i=i: self.k["keys"][i], lambda n, i=i: self.setkey(i, n)))
        l2.addLayout(self.keyrow("Undo last kill", lambda: self.k["undo"], lambda n: self.put("undo", n)))
        l2.addWidget(SwitchRow("Say it out loud", 'Says "Jonin, 4" when you press a kill hotkey.', self.k["speak"],
                               lambda v: self.put("speak", v)))
        l2.addWidget(SwitchRow("Only while Roblox is active", "Hides the on-screen counter when you tab out.",
                               self.k["only_roblox"], lambda v: self.put("only_roblox", v)))
        rp = QtWidgets.QPushButton("Reset counter position")
        rp.clicked.connect(self.reset_pos)
        l2.addWidget(rp)
        bottom.addWidget(c2, 2)
        self.root.addLayout(bottom)
        self.finish()
        self.refresh()

    def keyrow(self, text, get, setter):
        r = QtWidgets.QHBoxLayout()
        r.addWidget(QtWidgets.QLabel(text), 1)
        r.addWidget(KeyBindButton(self.ctx.hub, get, setter))
        return r

    def put(self, key, v):
        self.k[key] = v
        self.ctx.cfg.save()
        self.refresh()

    def setkey(self, i, name):
        self.k["keys"][i] = name
        self.ctx.cfg.save()
        self.refresh()

    def reset_pos(self):
        self.k["pos"] = [60, 380]
        self.ctx.overlays.kills.move(60, 380)
        self.ctx.cfg.save()

    def act(self, i, d=1, speak=False):
        if i is None:
            self.ctx.kills.undo()
        else:
            self.ctx.kills.add(i, d)
            if speak and self.k["speak"]:
                self.ctx.speaker.say(f"{KILL_NAMES[i]}, {self.ctx.kills.counts()[i]}")
        self.refresh()

    def refresh(self):
        c = self.ctx.kills.counts()
        for i, n in enumerate(self.nums):
            n.setText(str(c[i]))
            self.hk[i].setText("Hotkey  " + self.k["keys"][i].upper())
        self.total.setText(str(sum(c)))
        self.sum.setText("All-time: " + str(self.ctx.kills.all_time()))
        self.chart.update()

    def on_show(self):
        self.refresh()


class StatsPage(Page):
    def __init__(self, ctx):
        super().__init__("Stats", "What Kairo has called out for you.")
        self.ctx = ctx
        self.alltime = False
        rs = QtWidgets.QPushButton("Reset all-time")
        rs.clicked.connect(self.reset)
        self.actions.addWidget(rs)
        self.grid = QtWidgets.QHBoxLayout()
        self.cards = []
        for _ in range(4):
            c, l = make_card()
            a, b, d = label("", "muted"), label("", "stat"), label("", "muted")
            for w in (a, b, d):
                l.addWidget(w)
            self.cards.append((a, b, d))
            self.grid.addWidget(c)
        self.root.addLayout(self.grid)
        card, l = make_card("By move")
        l.addWidget(Segmented(["This session", "All-time"], "This session", self.switch))
        self.bars = QtWidgets.QVBoxLayout()
        l.addLayout(self.bars)
        self.root.addWidget(card)
        self.finish()
        self.t = QTimer(self)
        self.t.timeout.connect(self.refresh)
        self.t.start(1000)

    def switch(self, o):
        self.alltime = o == "All-time"
        self.refresh()

    def reset(self):
        if QtWidgets.QMessageBox.question(self, "Reset", "Reset all-time stats?") == QtWidgets.QMessageBox.Yes:
            self.ctx.stats.reset_all()
            self.refresh()

    def refresh(self):
        if not self.isVisible():
            return
        st, d = self.ctx.stats, self.ctx.stats.store.data
        secs = d["seconds"] + st.session_seconds()
        top = st.s_moves.most_common(1)
        vals = [("Called out this session", str(st.s_total), f"{st.session_seconds() // 60}m watching"),
                ("Most used this session", top[0][0] if top else "—", f"{top[0][1]} times" if top else ""),
                ("Called out all-time", str(d["total"] + 0), f"{d['sessions']} sessions"),
                ("Time watching all-time", fmt_hm(secs), f"Since {d['since']}")]
        for (a, b, c), (x, y, z) in zip(self.cards, vals):
            a.setText(x); b.setText(y); c.setText(z)
        data = dict(d["moves"]) if self.alltime else dict(st.s_moves)
        while self.bars.count():
            w = self.bars.takeAt(0).widget()
            if w:
                w.deleteLater()
        items = sorted(data.items(), key=lambda kv: -kv[1])[:20]
        for n, v in items:
            self.bars.addWidget(BarRow(n, v, items[0][1]))
        if not items:
            self.bars.addWidget(label("Nothing called out yet.", "muted"))

    def on_show(self):
        self.refresh()


class ClickerPage(Page):
    def __init__(self, ctx):
        super().__init__("Auto clicker", "Hold M1 and Kairo keeps clicking. Let go and it stops. Quick taps stay normal clicks.")
        self.ctx = ctx
        c = ctx.cfg.data["clicker"]
        self.key = KeyBindButton(ctx.hub, lambda: c["toggle_key"], self.setkey, "  turns it on / off")
        self.actions.addWidget(self.key)
        self.master = Switch(c["enabled"])
        self.master.toggled.connect(lambda b: self.set("enabled", b))
        self.actions.addWidget(self.master)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(16)
        card, l = make_card("Speed")
        self.big = label(f"{c['cps']}", "huge")
        l.addWidget(self.big)
        l.addWidget(label("clicks per second", "muted"))
        sl = QtWidgets.QSlider(Qt.Horizontal)
        sl.setRange(1, 30)
        sl.setValue(c["cps"])
        sl.valueChanged.connect(lambda v: (self.big.setText(str(v)), self.set("cps", v)))
        l.addWidget(sl)
        l.addWidget(label("Wind-up  (how fast it reaches full speed)", None))
        l.addWidget(Segmented(list(WINDUP), c["windup"], lambda o: self.set("windup", o)))
        l.addWidget(label("Mode", None))
        l.addWidget(Segmented(["Hold", "Toggle"], c["mode"], lambda o: self.set("mode", o)))
        l.addWidget(label("Hold: clicks while M1 is down.  Toggle: tap M1 to start, tap again to stop.", "muted", True))
        l.addWidget(SwitchRow("Also auto-click M2", "Right mouse button works the same way.", c["m2"], lambda b: self.set("m2", b)))
        l.addWidget(SwitchRow("Only in Roblox", "Never clicks in Discord, your browser or anywhere else.", c["only_roblox"],
                              lambda b: self.set("only_roblox", b)))
        row.addWidget(card, 3)
        card2, l2 = make_card("Live", "Hold M1 in Roblox to try it.")
        self.live = label("0", "huge")
        l2.addWidget(self.live)
        l2.addWidget(label("clicks in the last second", "muted"))
        self.state = label("", "muted")
        l2.addWidget(self.state)
        l2.addStretch()
        row.addWidget(card2, 2)
        self.root.addLayout(row)
        self.finish()
        t = QTimer(self)
        t.timeout.connect(self.tick)
        t.start(120)

    def set(self, k, v):
        self.ctx.cfg.data["clicker"][k] = v
        self.ctx.cfg.save()

    def setkey(self, name):
        self.set("toggle_key", name)

    def tick(self):
        if self.isVisible():
            self.live.setText(str(self.ctx.hub.cps()))
            self.state.setText("On" if self.ctx.cfg.data["clicker"]["enabled"] else "Off")


class KeysPage(Page):
    def __init__(self, ctx):
        super().__init__("Key display", "Show M1 and M2 on screen while you play. Great for clips and streams.")
        self.ctx = ctx
        k = ctx.cfg.data["keys"]
        self.move_btn = QtWidgets.QPushButton("Move on screen")
        self.move_btn.clicked.connect(self.toggle_move)
        self.actions.addWidget(self.move_btn)
        sw = Switch(k["show"])
        sw.toggled.connect(lambda b: self.set("show", b))
        self.actions.addWidget(label("Show on screen"))
        self.actions.addWidget(sw)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(16)
        left = QtWidgets.QVBoxLayout()
        card, l = make_card("Preview", "Click or right-click the box to test.")
        self.pressed = {}
        self.pv = PreviewBox(self.paint_preview, 200)
        self.pv.mousePressEvent = lambda e: self._press(e, True)
        self.pv.mouseReleaseEvent = lambda e: self._press(e, False)
        l.addWidget(self.pv)
        left.addWidget(card)
        c2, l2 = make_card()
        l2.addWidget(SwitchRow("Show clicks per second", "A small counter under the keys.", k["show_cps"], lambda b: self.set("show_cps", b)))
        l2.addWidget(SwitchRow("Only while Roblox is active", "Hides the display when you tab out.", k["only_roblox"],
                               lambda b: self.set("only_roblox", b)))
        left.addWidget(c2)
        row.addLayout(left, 3)
        card3, l3 = make_card("Style")
        l3.addWidget(label("Presets", "muted"))
        pr = QtWidgets.QHBoxLayout()
        for n, vals in KEY_PRESETS.items():
            b = QtWidgets.QPushButton(n)
            b.clicked.connect(lambda _=False, vals=vals: self.preset(vals))
            pr.addWidget(b)
        l3.addLayout(pr)
        l3.addWidget(label("Colors", "muted"))
        self.cbs = {}
        for key, lab in (("key", "Key"), ("pressed", "Pressed"), ("text", "Text"), ("ptext", "Pressed text"),
                         ("border", "Border")):
            cb = ColorButton(lab, k[key], lambda c, key=key: self.set(key, c))
            self.cbs[key] = cb
            l3.addWidget(cb)
        l3.addWidget(SliderRow("Size", 30, 100, k["size"], lambda x: f"{x} px", lambda x: self.set("size", x)))
        l3.addWidget(SliderRow("Roundness", 0, 40, k["round"], lambda x: f"{x} px", lambda x: self.set("round", x)))
        l3.addWidget(SliderRow("Spacing", 0, 30, k["spacing"], lambda x: f"{x} px", lambda x: self.set("spacing", x)))
        row.addWidget(card3, 2)
        self.root.addLayout(row)
        self.finish()

    def _press(self, e, down):
        self.pressed["left" if e.button() == Qt.LeftButton else "right"] = down
        self.pv.update()

    def paint_preview(self, p, w):
        k = self.ctx.cfg.data["keys"]
        kw, kh, *_ = keys_metrics(k)
        p.save()
        p.translate((w.width() - kw) / 2, (w.height() - kh) / 2)
        draw_keys(p, k, self.pressed, self.ctx.hub.cps() or 7)
        p.restore()

    def set(self, key, v):
        self.ctx.cfg.data["keys"][key] = v
        self.ctx.cfg.save()

    def preset(self, vals):
        self.ctx.cfg.data["keys"].update(vals)
        self.ctx.cfg.save()
        for key, cb in self.cbs.items():
            cb.set_color(vals[key])

    def toggle_move(self):
        self.ctx.set_moving(not self.ctx.overlays.moving)

    def on_show(self):
        self.move_btn.setText("Done moving" if self.ctx.overlays.moving else "Move on screen")


class TimerPage(Page):
    def __init__(self, ctx):
        super().__init__("Timer overlay", "Your live cooldowns on screen while you play, for when the sound's off or you're streaming.")
        self.ctx = ctx
        t = ctx.cfg.data["timer"]
        self.move_btn = QtWidgets.QPushButton("Move on screen")
        self.move_btn.clicked.connect(lambda: ctx.set_moving(not ctx.overlays.moving))
        self.actions.addWidget(self.move_btn)
        sw = Switch(t["show"])
        sw.toggled.connect(lambda b: self.set("show", b))
        self.actions.addWidget(label("Show on screen"))
        self.actions.addWidget(sw)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(16)
        card, l = make_card("Preview", "Pick your own cooldown colors under Style.")
        self.pv = PreviewBox(self.paint_preview, 220)
        l.addWidget(self.pv)
        row.addWidget(card, 3)
        card2, l2 = make_card("Style")
        l2.addWidget(SliderRow("Size", 60, 160, t["size"], lambda x: f"{x}%", lambda x: self.set("size", x)))
        l2.addWidget(SliderRow("Opacity", 30, 100, t["opacity"], lambda x: f"{x}%", lambda x: self.set("opacity", x)))
        l2.addWidget(SliderRow("Most timers at once", 1, 12, t["max"], lambda x: str(x), lambda x: self.set("max", x)))
        l2.addWidget(SwitchRow("Only while Roblox is active", "Hides the timers when you tab out.", t["only_roblox"],
                               lambda b: self.set("only_roblox", b)))
        for key, text in (("name", "Move name and line"), ("time", "Seconds"), ("card", "Background"), ("bar", "Empty line")):
            l2.addWidget(ColorButton(text, t[key], lambda c, key=key: self.set(key, c)))
        l2.addWidget(SliderRow("Roundness", 0, 24, t["round"], lambda x: f"{x} px", lambda x: self.set("round", x)))
        row.addWidget(card2, 2)
        self.root.addLayout(row)
        self.finish()

    def paint_preview(self, p, w):
        rows = demo_rows()
        sc = self.ctx.cfg.data["timer"]["size"] / 100.0
        tw, th = timers_size(len(rows), sc)
        p.save()
        p.translate((w.width() - tw) / 2, (w.height() - th) / 2)
        draw_timers(p, rows, self.ctx.cfg.data["timer"], sc)
        p.restore()

    def set(self, k, v):
        self.ctx.cfg.data["timer"][k] = v
        self.ctx.cfg.save()

    def on_show(self):
        self.move_btn.setText("Done moving" if self.ctx.overlays.moving else "Move on screen")


class SettingsPage(Page):
    def __init__(self, ctx):
        super().__init__("Settings", "Look, hotkeys and how Kairo reads the screen.")
        self.ctx = ctx
        s = ctx.cfg.data["settings"]
        c1, l1 = make_card("Appearance")
        l1.addWidget(label("Theme", "muted"))
        l1.addWidget(Segmented(list(THEMES), s["theme"], lambda o: self.set("theme", o, True)))
        l1.addWidget(label("Accent color", "muted"))
        row = QtWidgets.QHBoxLayout()
        for a in ACCENTS:
            b = QtWidgets.QPushButton()
            b.setFixedSize(28, 28)
            b.setStyleSheet(f"background:{a}; border-radius:14px; border:2px solid transparent;")
            b.clicked.connect(lambda _=False, a=a: self.set("accent", a, True))
            row.addWidget(b)
        cust = ColorButton("Custom", s["accent"], lambda c: self.set("accent", c, True))
        row.addWidget(cust)
        row.addStretch()
        l1.addLayout(row)
        self.root.addWidget(c1)
        c2, l2 = make_card("Hotkeys")
        h = QtWidgets.QHBoxLayout()
        h.addWidget(label("Start / stop watching"))
        h.addStretch()
        h.addWidget(KeyBindButton(ctx.hub, lambda: s["watch_key"], lambda n: self.set("watch_key", n)))
        l2.addLayout(h)
        l2.addWidget(label("The auto clicker key is set on the Auto clicker page. Avoid keys Roblox uses (Space, WASD…).",
                           "muted", True))
        self.root.addWidget(c2)
        c3, l3 = make_card("Reading")
        l3.addWidget(SliderRow("Scans per second", 2, 15, s["scan_hz"], lambda x: str(x), lambda x: self.set("scan_hz", x)))
        l3.addWidget(label("Sharpen text (upscale)", "muted"))
        l3.addWidget(Segmented(["1x", "2x", "3x"], f"{s['upscale']}x", lambda o: self.set("upscale", int(o[0]))))
        l3.addWidget(SliderRow("Name matching strictness", 60, 95, int(s["match"] * 100), lambda x: f"{x}%",
                               lambda x: self.set("match", x / 100.0)))
        l3.addWidget(SliderRow("Ready delay (hides flicker)", 20, 150, int(s["grace"] * 100), lambda x: f"{x / 100:.2f}s",
                               lambda x: self.set("grace", x / 100.0)))
        l3.addWidget(SwitchRow("Learn new moves automatically", "Adds a move once it's read the same way 3 scans in a row.",
                               s["autolearn"], lambda b: self.set("autolearn", b)))
        l3.addWidget(SwitchRow("Start watching when Kairo opens", None, s["start_watching"],
                               lambda b: self.set("start_watching", b)))
        l3.addWidget(SwitchRow("Keep running in the tray when closed", "The X hides Kairo near your clock instead of quitting it.",
                               s["tray"], lambda b: self.set("tray", b)))
        self.root.addWidget(c3)
        c4, l4 = make_card("Data")
        upd = QtWidgets.QPushButton("Check for updates  (Kairo " + VERSION + ")")
        upd.clicked.connect(lambda: self.ctx.main.check_update(True))
        l4.addWidget(upd)
        b = QtWidgets.QPushButton("Open data folder")
        b.clicked.connect(lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(DATA_DIR)))
        l4.addWidget(b)
        self.root.addWidget(c4)
        self.finish()

    def set(self, k, v, theme=False):
        self.ctx.cfg.data["settings"][k] = v
        self.ctx.cfg.save()
        if theme:
            apply_theme(self.ctx.cfg)


# --------------------------------------------------------------------------- theme

def build_qss():
    t = THEME
    return f"""
    QWidget {{ background:{t['bg']}; color:{t['text']}; font-family:'Segoe UI'; font-size:13px; }}
    QLabel, QRadioButton, QCheckBox {{ background:transparent; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ background:{t['bg']}; }}
    QFrame#card {{ background:{t['panel']}; border:1px solid {t['border']}; border-radius:16px; }}
    QFrame#card QLabel, QFrame#card QRadioButton {{ background:transparent; }}
    QFrame#row {{ background:{t['panel2']}; border-radius:8px; }}
    QFrame#row QLabel {{ background:transparent; }}
    QFrame#seg {{ background:{t['panel2']}; border:1px solid {t['border']}; border-radius:9px; }}
    QFrame#nav {{ background:{t['panel']}; border-right:1px solid {t['border']}; }}
    QLabel#h1 {{ font-size:24px; font-weight:700; }}
    QLabel#muted {{ color:{t['muted']}; }}
    QLabel#cardtitle {{ font-weight:600; font-size:14px; }}
    QLabel#huge {{ font-size:44px; font-weight:700; }}
    QLabel#stat {{ font-size:22px; font-weight:700; }}
    QLabel#bigstatus {{ font-size:20px; font-weight:700; }}
    QLabel#warn {{ color:#fbbf24; }}
    QLabel#viewbox {{ background:{t['bg']}; border:1px dashed {t['border']}; border-radius:8px; color:{t['muted']}; }}
    QPushButton {{ background:{t['panel2']}; border:1px solid {t['border']}; border-radius:8px; padding:7px 14px; }}
    QPushButton:hover {{ border-color:{t['accent']}; }}
    QPushButton#primary {{ background:{t['accent']}; color:#06130d; border:none; font-weight:600; }}
    QPushButton[seg="true"] {{ background:transparent; border:none; border-radius:6px; padding:6px 14px; color:{t['muted']}; }}
    QPushButton[seg="true"]:checked {{ background:{t['accent']}; color:#06130d; font-weight:600; }}
    QLineEdit {{ background:{t['panel2']}; border:1px solid {t['border']}; border-radius:8px; padding:8px 10px; }}
    QLineEdit:focus {{ border-color:{t['accent']}; }}
    QSlider::groove:horizontal {{ height:4px; background:{t['border']}; border-radius:2px; }}
    QSlider::sub-page:horizontal {{ background:{t['accent']}; border-radius:2px; }}
    QSlider::handle:horizontal {{ background:{t['accent']}; width:14px; height:14px; margin:-5px 0; border-radius:7px; }}
    QListWidget#navlist {{ background:transparent; border:none; outline:0; }}
    QScrollBar:vertical {{ background:transparent; width:10px; }}
    QScrollBar::handle:vertical {{ background:{t['border']}; border-radius:5px; min-height:30px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height:0; }}
    QRadioButton::indicator {{ width:14px; height:14px; }}
    QFrame#card {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {t['panel2']}, stop:0.6 {t['panel']}); }}
    QLabel#h1 {{ font-size:28px; }}
    QLabel#stat {{ font-size:30px; color:{t['accent']}; }}
    QLabel#cardtitle {{ font-size:15px; }}
    QPushButton {{ padding:9px 16px; border-radius:10px; }}
    """


def apply_theme(cfg):
    s = cfg.data["settings"]
    THEME.clear()
    THEME.update(THEMES.get(s["theme"], THEMES["Midnight"]))
    THEME["accent"] = s["accent"]
    app = QtWidgets.QApplication.instance()
    app.setStyleSheet(build_qss())
    for w in app.allWidgets():
        w.update()


# --------------------------------------------------------------------------- main window

class Ctx:
    pass


class NavDelegate(QtWidgets.QStyledItemDelegate):
    """Sidebar rows: section headers, icon + name, and a small badge."""
    def __init__(self, ctx, parent):
        super().__init__(parent)
        self.ctx = ctx

    def sizeHint(self, opt, idx):
        return QtCore.QSize(190, 38 if idx.data(Qt.UserRole) is not None else 34)

    def paint(self, p, opt, idx):
        p.save()
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        name, r = idx.data(), QRectF(opt.rect).adjusted(2, 2, -2, -2)
        f = QtGui.QFont("Segoe UI")
        if idx.data(Qt.UserRole) is None:
            f.setPixelSize(10)
            f.setBold(True)
            f.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 2)
            p.setFont(f)
            p.setPen(qcol(THEME["muted"]))
            p.drawText(r.adjusted(10, 6, 0, 0), Qt.AlignVCenter, name)
            p.restore()
            return
        sel = bool(opt.state & QtWidgets.QStyle.State_Selected)
        if sel or opt.state & QtWidgets.QStyle.State_MouseOver:
            p.setPen(QtGui.QPen(qcol(THEME["border"]), 1))
            p.setBrush(qcol(THEME["panel2"]))
            p.drawRoundedRect(r, 10, 10)
        ink = qcol(THEME["accent"] if sel else THEME["muted"])
        self.icon(p, name, r.x() + 12, r.center().y() - 8, ink)
        f.setPixelSize(13)
        f.setBold(sel)
        p.setFont(f)
        p.setPen(qcol(THEME["text"] if sel else THEME["muted"]))
        p.drawText(r.adjusted(40, 0, 0, 0), Qt.AlignVCenter, name)
        key = {"Auto clicker": ("clicker", "enabled"), "Key display": ("keys", "show"),
               "Timer overlay": ("timer", "show")}.get(name)
        badge, on = "", False
        if key:
            on = self.ctx.cfg.data[key[0]][key[1]]
            badge = "On" if on else "Off"
        elif name == "Moves":
            badge = str(len(self.ctx.moves.names))
        if badge:
            b = QRectF(r.right() - 40, r.center().y() - 9, 32, 18)
            col = qcol("#6ee7b7" if on else THEME["muted"])
            p.setPen(QtGui.QPen(qcol(THEME["border"]), 1))
            p.setBrush(qcol(THEME["bg"]))
            p.drawRoundedRect(b, 6, 6)
            f.setPixelSize(11)
            p.setFont(f)
            p.setPen(col)
            p.drawText(b, Qt.AlignCenter, badge)
        p.restore()

    @staticmethod
    def icon(p, name, x, y, col):
        p.save()
        p.translate(x, y)
        p.setPen(QtGui.QPen(col, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        line = lambda a, b, c, d: p.drawLine(QtCore.QLineF(a, b, c, d))
        box = lambda a, b, w, h: p.drawRoundedRect(QRectF(a, b, w, h), 2, 2)
        if name == "Overview":
            for a, b in ((1, 1), (9, 1), (1, 9), (9, 9)):
                box(a, b, 6, 6)
        elif name == "Cooldown area":
            for a, b, dx, dy in ((1, 1, 1, 1), (15, 1, -1, 1), (1, 15, 1, -1), (15, 15, -1, -1)):
                line(a, b, a + 4 * dx, b)
                line(a, b, a, b + 4 * dy)
        elif name == "Voice":
            for a, h in ((2, 4), (6, 10), (10, 14), (14, 6)):
                line(a, 8 - h / 2, a, 8 + h / 2)
        elif name == "Moves":
            for b in (3, 8, 13):
                line(1, b, 2, b)
                line(6, b, 15, b)
        elif name == "Stats":
            for a, b in ((3, 9), (8, 2), (13, 6)):
                line(a, 15, a, b)
        elif name == "Auto clicker":
            p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(*q) for q in ((3, 1), (14, 8), (8, 9), (6, 15))]))
        elif name == "Kill tracker":
            p.drawEllipse(QRectF(2, 2, 12, 12))
            line(8, 0, 8, 5)
            line(8, 11, 8, 16)
            line(0, 8, 5, 8)
            line(11, 8, 16, 8)
        elif name == "Key display":
            box(3, 1, 10, 14)
            line(8, 3, 8, 7)
        elif name == "Timer overlay":
            p.drawEllipse(QRectF(1, 1, 14, 14))
            line(8, 4, 8, 8)
            line(8, 8, 11, 10)
        else:
            for b, a in ((3, 11), (8, 5), (13, 9)):
                line(1, b, 15, b)
                p.drawEllipse(QRectF(a - 2, b - 2, 4, 4))
        p.restore()


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        ctx.main = self
        self.setWindowTitle("Kairo — cooldown watcher")
        self.setWindowIcon(app_icon())
        self.quitting, self.told = False, False
        self.check_update = lambda manual=False: None
        self.tray = QtWidgets.QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("Kairo")
        menu = QtWidgets.QMenu()
        menu.addAction("Open Kairo", self.bring_back)
        menu.addAction("Start / stop watching", ctx.toggle_watch)
        menu.addAction("Check for updates", lambda: self.check_update(True))
        menu.addSeparator()
        menu.addAction("Quit Kairo", self.quit_for_real)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: r in (QtWidgets.QSystemTrayIcon.Trigger,
                                                    QtWidgets.QSystemTrayIcon.DoubleClick) and self.bring_back())
        self.tray.show()
        self.resize(1040, 720)
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        h = QtWidgets.QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        nav = QtWidgets.QFrame()
        nav.setObjectName("nav")
        nav.setFixedWidth(236)
        nl = QtWidgets.QVBoxLayout(nav)
        nl.setContentsMargins(10, 16, 10, 12)
        head_box = QtWidgets.QFrame()
        head_box.setObjectName("card")
        brand = QtWidgets.QHBoxLayout(head_box)
        brand.setContentsMargins(10, 8, 10, 8)
        logo = QtWidgets.QLabel()
        logo.setPixmap(app_icon().pixmap(44, 44))
        logo.setFixedSize(44, 44)
        brand.addWidget(logo)
        names = QtWidgets.QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label("Kairo", "h1"))
        names.addWidget(label("Cooldown watcher", "muted"))
        brand.addLayout(names)
        brand.addStretch()
        nl.addWidget(head_box)
        nl.addSpacing(10)
        self.navlist = QtWidgets.QListWidget()
        self.navlist.setObjectName("navlist")
        nl.addWidget(self.navlist, 1)
        self.navlist.setMouseTracking(True)
        self.navlist.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.navlist.setItemDelegate(NavDelegate(ctx, self.navlist))
        self.badges = QTimer(self)
        self.badges.timeout.connect(self.navlist.viewport().update)
        self.badges.start(500)
        self.status = label("● Paused", "muted")
        foot = QtWidgets.QFrame()
        foot.setObjectName("card")
        fl = QtWidgets.QVBoxLayout(foot)
        fl.setContentsMargins(12, 8, 12, 8)
        fl.setSpacing(0)
        fl.addWidget(self.status)
        fl.addWidget(label("Kairo " + VERSION, "muted"))
        nl.addWidget(foot)
        self.go = QtWidgets.QPushButton("Start watching")
        self.go.setObjectName("primary")
        self.go.clicked.connect(ctx.toggle_watch)
        nl.addWidget(self.go)
        nl.setSpacing(6)
        h.addWidget(nav)
        self.stack = QtWidgets.QStackedWidget()
        h.addWidget(self.stack, 1)

        self.pages = {}
        for name, cls in (("Overview", OverviewPage), ("Cooldown area", AreaPage), ("Voice", VoicePage),
                          ("Moves", MovesPage), ("Stats", StatsPage), ("Kill tracker", KillPage), ("Auto clicker", ClickerPage),
                          ("Key display", KeysPage), ("Timer overlay", TimerPage), ("Settings", SettingsPage)):
            ctx.pages = self.pages
            page = cls(ctx)
            self.pages[name] = page
            self.stack.addWidget(page)
            head = {"Overview": "WORKSPACE", "Auto clicker": "TOOLS"}.get(name)
            if head:
                h_item = QtWidgets.QListWidgetItem(head)
                h_item.setFlags(Qt.NoItemFlags)
                self.navlist.addItem(h_item)
            item = QtWidgets.QListWidgetItem(name)
            item.setData(Qt.UserRole, self.stack.count() - 1)
            self.navlist.addItem(item)
        for name, page in self.pages.items():
            b = QtWidgets.QPushButton("Reset page")
            b.clicked.connect(lambda _=False, n=name: self.reset(n))
            page.actions.addWidget(b)
        every = QtWidgets.QPushButton("Reset everything")
        every.clicked.connect(lambda _=False: self.reset(None))
        self.pages["Settings"].actions.addWidget(every)
        self.navlist.currentItemChanged.connect(
            lambda i, _: i and i.data(Qt.UserRole) is not None and self.stack.setCurrentIndex(i.data(Qt.UserRole)))
        self.stack.currentChanged.connect(lambda i: self.stack.widget(i).on_show())
        self.navlist.setCurrentRow(1)
        self.pages["Overview"].on_show()

    def reset(self, page):
        """Put one page (or everything, page=None) back to how it started, then restart."""
        what = {"Overview": "where the overlays sit on screen", "Cooldown area": "the cooldown area",
                "Moves": "your move list, including learned moves", "Kill tracker": "the kill tracker settings and all kill counts", "Stats": "all your stats"}.get(
                    page, f"the {page} settings" if page else "ALL settings, moves and stats")
        yes = QtWidgets.QMessageBox.Yes
        if QtWidgets.QMessageBox.question(
                self, "Kairo", f"Reset {what}? This can't be undone. Kairo will restart.",
                yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No) != yes:
            return
        ctx = self.ctx
        ctx.watcher.stop()
        data = ctx.cfg.data
        keys = {"Cooldown area": "region", "Voice": "voice", "Auto clicker": "clicker",
                "Key display": "keys", "Kill tracker": "kills", "Timer overlay": "timer", "Settings": "settings"}
        for k in DEFAULTS if page is None else [keys[page]] if page in keys else []:
            data[k] = copy.deepcopy(DEFAULTS[k])
        if page == "Overview":
            for k in ("keys", "timer"):
                data[k]["pos"] = list(DEFAULTS[k]["pos"])
        if page in (None, "Moves"):
            ctx.moves.store.data = {"moves": list(SEED_MOVES), "seed": 2}
            ctx.moves.store.save()
        if page in (None, "Kill tracker"):
            ctx.kills.store.data = {"days": {}, "log": []}
            ctx.kills.store.save()
        if page in (None, "Stats"):
            ctx.stats.store.data = {"total": 0, "sessions": 0, "seconds": 0,
                                    "since": time.strftime("%b %d"), "moves": {}}
            ctx.stats.store.save()
        import subprocess
        again = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)]
        ctx.shutdown()  # saves the settings
        subprocess.Popen(again, env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))

    def set_watch_ui(self, on):
        self.status.setText("● Watching" if on else "● Paused")
        self.status.setStyleSheet(f"color:{THEME['accent'] if on else '#fbbf24'};")
        self.go.setText("Stop watching" if on else "Start watching")
        self.pages["Overview"].refresh(on)

    def bring_back(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_for_real(self):
        self.quitting = True
        self.close()

    def closeEvent(self, e):
        if (not self.quitting and self.ctx.cfg.data["settings"]["tray"]
                and QtWidgets.QSystemTrayIcon.isSystemTrayAvailable()):
            e.ignore()
            self.hide()
            if not self.told:
                self.told = True
                self.tray.showMessage("Kairo", "Still running here. Right-click the icon to quit.",
                                      QtWidgets.QSystemTrayIcon.Information, 3000)
            return
        self.ctx.shutdown()
        e.accept()


VERSION = "1.0"          # raise this every time you publish an update
UPDATE_REPO = ""         # your GitHub "username/repository", e.g. "sam/kairo-releases"


def check_for_update(win):
    """Returns a function that asks GitHub for the newest release and tells the user. Needs the built exe."""
    import hashlib, subprocess, urllib.request
    exe = sys.executable
    old, new = exe + ".old", exe + ".new"
    told = set()
    num = lambda v: [int(x) for x in v.lstrip("vV").split(".")]
    if getattr(sys, "frozen", False):
        try:
            os.remove(old)
        except OSError:
            pass

    def install(asset):
        try:
            with urllib.request.urlopen(asset["browser_download_url"], timeout=120) as r:
                data = r.read()
            want = asset.get("digest") or ""
            if len(data) != asset["size"] or (want and want != "sha256:" + hashlib.sha256(data).hexdigest()):
                raise ValueError("the download was damaged")
            with open(new, "wb") as f:
                f.write(data)
            os.replace(exe, old)  # Windows lets a running exe be renamed
            try:
                os.replace(new, exe)
            except OSError:
                os.replace(old, exe)
                raise
            subprocess.Popen([exe], env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
            ui(win.ctx.shutdown)
        except Exception as e:
            ui(lambda m=str(e): QtWidgets.QMessageBox.warning(win, "Kairo", "Update failed: " + m))

    def offer(tag, asset, notes):
        box = QtWidgets.QMessageBox(win)
        box.setWindowTitle("Kairo update")
        box.setText(f"Version {tag} is out (you have {VERSION}). Update now?")
        if notes:
            box.setInformativeText("What's new:\n" + notes[:600])
        box.setStandardButtons(QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
        box.button(QtWidgets.QMessageBox.Yes).setText("Update now")
        box.button(QtWidgets.QMessageBox.No).setText("Later")
        if box.exec() == QtWidgets.QMessageBox.Yes:
            threading.Thread(target=install, args=(asset,), daemon=True).start()

    def announce(tag, asset, notes):
        if win.isVisible():
            offer(tag, asset, notes)
        else:  # Kairo is in the tray: tell them there, and open the question when they click it
            win.pending = (tag, asset, notes)
            win.tray.showMessage("Kairo update", f"Version {tag} is out. Click here to update.",
                                 QtWidgets.QSystemTrayIcon.Information, 10000)

    win.pending = None
    win.tray.messageClicked.connect(lambda: win.pending and offer(*win.pending))

    def say(text):
        ui(lambda: QtWidgets.QMessageBox.information(win, "Kairo", text))

    def look(manual=False):
        if not UPDATE_REPO or not getattr(sys, "frozen", False):
            if manual:
                say("Updates only work in the built Kairo.exe, and need UPDATE_REPO set in kairo.py.")
            return

        def work():
            try:
                url = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
                with urllib.request.urlopen(url, timeout=10) as r:
                    rel = json.load(r)
                tag = rel["tag_name"]
                asset = next(a for a in rel["assets"] if a["name"] == "Kairo.exe")
                if num(tag) > num(VERSION):
                    if manual or tag not in told:
                        told.add(tag)
                        ui(lambda: announce(tag, asset, rel.get("body") or ""))
                elif manual:
                    say(f"You're up to date (version {VERSION}).")
            except Exception as e:
                print("update check failed:", e)
                if manual:
                    say("Couldn't check for updates right now.")
        threading.Thread(target=work, daemon=True).start()

    QTimer.singleShot(4000, look)
    win.update_timer = QTimer(win)
    win.update_timer.timeout.connect(look)
    win.update_timer.start(30 * 60 * 1000)  # and again every 30 minutes while Kairo stays open
    return look


def main():
    global BRIDGE
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    if IS_WIN:  # so Windows shows our icon on the taskbar instead of Python's
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Kairo.CooldownWatcher")
        except Exception:
            pass
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    BRIDGE = Bridge()

    ctx = Ctx()
    ctx.cfg = Store("config.json", DEFAULTS)
    ctx.moves, ctx.stats, ctx.kills = Moves(), Stats(), Kills()
    apply_theme(ctx.cfg)

    ctx.speaker = Speaker(ctx.cfg)
    ctx.speaker.start()
    ctx.clicker = AutoClicker(ctx.cfg)
    ctx.clicker.start()
    ctx.hub = InputHub(ctx.cfg, ctx.clicker)
    ctx.watcher = Watcher(ctx.cfg, ctx.moves, ctx.stats, ctx.speaker)
    ctx.overlays = OverlayManager(ctx)

    def toggle_watch():
        if ctx.watcher.running:
            ctx.watcher.stop()
        else:
            ctx.watcher.start()

    def set_moving(on):
        ctx.overlays.set_moving(on)
        for n in ("Overview", "Key display", "Timer overlay"):
            ctx.pages[n].on_show()

    def shutdown():
        ctx.watcher.stop()
        ctx.stats.end()
        ctx.cfg.save()
        ctx.overlays.close()
        app.quit()

    ctx.toggle_watch, ctx.set_moving, ctx.shutdown = toggle_watch, set_moving, shutdown

    win = MainWindow(ctx)
    ctx.hub.start()

    def on_state(on):
        win.set_watch_ui(on)

    def on_snapshot(snap):
        ctx.overlays.timers.rows = snap
        win.pages["Overview"].set_now(snap)

    def on_ready(name):
        win.pages["Overview"].last.setText(f"Last call: {name}")

    def on_learned(name):
        win.pages["Overview"].last.setText(f"Learned a new move: {name}")
        win.pages["Moves"].rebuild()

    def on_message(msg):
        win.pages["Overview"].warn.setText(msg)
        win.pages["Cooldown area"].status.setText(msg)

    def on_mouse(btn, pressed):
        ctx.overlays.keys.pressed[btn] = pressed

    def on_hotkey(name):
        s, c, kk = ctx.cfg.data["settings"], ctx.cfg.data["clicker"], ctx.cfg.data["kills"]
        if (game_focused() or own_focused()) and (name in kk["keys"] or name == kk["undo"]):
            win.pages["Kill tracker"].act(None if name == kk["undo"] else kk["keys"].index(name), speak=True)
        elif name == s["watch_key"]:
            toggle_watch()
        elif name == c["toggle_key"]:
            c["enabled"] = not c["enabled"]
            ctx.cfg.save()
            sw = win.pages["Auto clicker"].master
            sw.blockSignals(True)
            sw.setChecked(c["enabled"])
            sw.blockSignals(False)

    ctx.watcher.state.connect(on_state)
    ctx.watcher.snapshot.connect(on_snapshot)
    ctx.watcher.ready.connect(on_ready)
    ctx.watcher.learned.connect(on_learned)
    ctx.watcher.message.connect(on_message)
    ctx.hub.mouse_btn.connect(on_mouse)
    ctx.hub.hotkey.connect(on_hotkey)

    st = ctx.cfg.data["settings"]
    if not st.get("ui2"):  # one-time switch to the new look
        st.update(theme="Carbon", accent="#a78bfa", ui2=True)
        ctx.cfg.save()
        apply_theme(ctx.cfg)
    if not st.get("lean"):  # one-time: move old saved settings to the low-FPS-cost ones
        st.update(scan_hz=4, upscale=1, grace=0.45, lean=True)
        ctx.cfg.save()
    win.show()
    win.check_update = check_for_update(win)
    if ctx.cfg.data["settings"]["start_watching"]:
        QTimer.singleShot(800, ctx.watcher.start)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
