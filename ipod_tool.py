"""iPod Tool - browse the music on a classic iPod and copy it to a flash drive.

Run:  python ipod_tool.py     (then use the page that opens in your browser)

Options:
  --ipod FOLDER   use this folder instead of looking for an iPod; it must hold
                  an "iPod_Control" folder (handy for a backup copy of an iPod)
  --no-browser    don't open the page automatically

The iPod is only ever read from. Nothing on it is changed.
"""
import argparse
import ctypes
import errno
import json
import os
import re
import shutil
import string
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

try:
    import mutagen
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4
except ImportError:
    sys.exit("Missing the 'mutagen' library. Install it with:  python -m pip install mutagen")

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_FILE = os.path.join(HERE, "library_cache.json")
UI_FILE = os.path.join(HERE, "ui.html")
PORT = 8777
AUDIO_EXTS = {".m4a", ".mp3", ".m4b", ".m4p", ".aac", ".wav", ".aif", ".aiff"}
MIME = {".m4a": "audio/mp4", ".m4b": "audio/mp4", ".m4p": "audio/mp4", ".mp3": "audio/mpeg",
        ".aac": "audio/aac", ".wav": "audio/wav", ".aif": "audio/aiff", ".aiff": "audio/aiff"}
FFMPEG = shutil.which("ffmpeg")
IPOD_FOLDER = None  # set by --ipod

lock = threading.Lock()
export_lock = threading.Lock()  # held while an export is being set up
pick_lock = threading.Lock()  # held while choosing a file name
scan = {"state": "idle", "done": 0, "total": 0, "ipod": None, "label": "", "unreadable": 0,
        "gen": 0}  # gen goes up with every scan, so an old page can't ask for the wrong songs
tracks = []  # server-side track dicts (include 'path')
job = {"running": False}
export_thread = None
cancel_flag = threading.Event()


# ---------------------------------------------------------------- drives

def has_music(folder):
    return os.path.isdir(os.path.join(folder, "iPod_Control", "Music"))


def find_ipod():
    if IPOD_FOLDER:
        if not has_music(IPOD_FOLDER):
            return None
        return {"root": IPOD_FOLDER, "label": os.path.basename(IPOD_FOLDER)}
    return next((d for d in list_drives() if d["ipod"]), None)


def on_an_ipod(path):
    """True if path is an iPod, or anywhere inside one."""
    path = os.path.realpath(path)
    while True:
        if has_music(path):
            return True
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent


def list_drives():
    if sys.platform != "win32":
        return []
    k = ctypes.windll.kernel32
    k.SetErrorMode(1)  # no "insert disk" popups for empty card readers
    out = []
    windows_drive = os.environ.get("SystemDrive", "C:").upper()
    mask = k.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        if not (mask >> i) & 1:
            continue
        root = f"{letter}:\\"
        dtype = k.GetDriveTypeW(root)
        if dtype not in (2, 3):  # removable, fixed
            continue
        label = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        if not k.GetVolumeInformationW(root, label, 261, None, None, None, fs, 261):
            continue
        try:
            usage = shutil.disk_usage(root)
        except OSError:
            continue
        out.append({
            "root": root, "label": label.value, "fs": fs.value, "removable": dtype == 2,
            # on the Windows drive, suggest the Music folder rather than the top of C:
            "folder": (os.path.join(os.path.expanduser("~"), "Music", "iPod")
                       if root[:2] == windows_drive else root),
            "free": usage.free, "total": usage.total,
            "ipod": has_music(root),
        })
    return out


# ---------------------------------------------------------------- scanning

def read_tags(path):
    meta = {"title": "", "artist": "", "album_artist": "", "album": "", "track": 0, "disc": 0,
            "year": "", "genre": "", "dur": 0, "comp": False,
            "protected": path.lower().endswith(".m4p")}
    try:
        fill_tags(meta, path)
    except Exception:  # a damaged file: keep what was read, and carry on with the rest
        pass
    return meta


def fill_tags(meta, path):
    f = mutagen.File(path)
    if f is None:
        return
    meta["dur"] = round(getattr(f.info, "length", 0) or 0)

    def num(v):
        m = re.match(r"\d+", str(v))
        return int(m.group()) if m else 0

    if isinstance(f, MP4):
        t = f.tags or {}

        def s(key):
            v = t.get(key)
            return str(v[0]).strip() if v else ""

        meta.update(title=s("\xa9nam"), artist=s("\xa9ART"), album_artist=s("aART"),
                    album=s("\xa9alb"), year=s("\xa9day")[:4], genre=s("\xa9gen"))
        if t.get("trkn"):
            meta["track"] = int(t["trkn"][0][0] or 0)
        if t.get("disk"):
            meta["disc"] = int(t["disk"][0][0] or 0)
        meta["comp"] = bool(t.get("cpil", False))
        if str(getattr(f.info, "codec", "")).startswith("drm"):
            meta["protected"] = True
    elif isinstance(f.tags, ID3):  # MP3, and tagged WAV and AIFF
        def s(key):
            frame = f.tags.get(key)
            text = getattr(frame, "text", None)
            return str(text[0]).strip() if text else ""

        genres = getattr(f.tags.get("TCON"), "genres", None)
        meta.update(title=s("TIT2"), artist=s("TPE1"), album_artist=s("TPE2"), album=s("TALB"),
                    year=s("TDRC")[:4], genre=genres[0] if genres else "",
                    track=num(s("TRCK")), disc=num(s("TPOS")), comp=s("TCMP") == "1")
    elif f.tags:  # anything else, as "Title", "Artist" and so on
        def s(key):
            v = f.tags.get(key)
            return str(v[0]).strip() if v else ""

        meta.update(title=s("title"), artist=s("artist"), album=s("album"), year=s("year")[:4],
                    genre=s("genre"), track=num(s("track")))


def run_scan():
    """Read the iPod's songs. Whatever goes wrong, never leave the state on "scanning"."""
    try:
        read_ipod()
    except Exception as exc:
        print(f"Reading the iPod failed: {exc}", file=sys.stderr)
        with lock:
            tracks.clear()
            scan["state"] = "error"


def read_ipod():
    global tracks
    ipod = find_ipod()
    if not ipod:
        with lock:
            tracks = []
            scan.update(state="no_ipod", done=0, total=0, ipod=None, label="")
        return
    root = ipod["root"]
    music = os.path.join(root, "iPod_Control", "Music")
    files, bad_folders = [], []
    for dirpath, _dirs, names in os.walk(music, onerror=bad_folders.append):
        for n in names:
            if os.path.splitext(n)[1].lower() in AUDIO_EXTS and not n.startswith("._"):
                files.append(os.path.join(dirpath, n))
    files.sort()
    with lock:
        scan.update(state="scanning", done=0, total=len(files), ipod=root, label=ipod["label"],
                    unreadable=len(bad_folders))

    try:
        with open(CACHE_FILE, encoding="utf-8") as fh:
            cache = json.load(fh)
    except (OSError, ValueError):
        cache = {}

    def one(path):
        try:
            st = os.stat(path)
        except OSError:
            if not os.path.isdir(music):
                raise  # unplugged
            with lock:  # one damaged file shouldn't stop the rest
                scan["done"] += 1
                scan["unreadable"] += 1
            return None
        rel = os.path.relpath(path, root)
        hit = cache.get(rel)
        # no duration means the last read failed, so try those again
        if (hit and hit.get("size") == st.st_size and hit.get("mtime") == int(st.st_mtime)
                and hit["meta"].get("dur")):
            meta = hit["meta"]
        else:
            meta = read_tags(path)
        with lock:
            scan["done"] += 1
        return rel, st.st_size, int(st.st_mtime), meta

    with ThreadPoolExecutor(4) as pool:
        results = [r for r in pool.map(one, files) if r]
    if not os.path.isdir(music):
        raise OSError("the iPod was unplugged")

    new_cache, out = {}, []
    for rel, size, mtime, meta in results:
        new_cache[rel] = {"size": size, "mtime": mtime, "meta": meta}
        path = os.path.join(root, rel)
        artist = meta["artist"] or meta["album_artist"] or "Unknown Artist"
        if meta["album_artist"]:
            group = meta["album_artist"]
        elif meta["comp"]:
            group = "Various Artists"
        else:
            group = artist
        out.append({
            "id": len(out), "path": path, "ext": os.path.splitext(path)[1].lower(), "size": size,
            "title": meta["title"] or os.path.splitext(os.path.basename(path))[0],
            "artist": artist, "group": group, "album": meta["album"] or "Unknown Album",
            "track": meta["track"], "disc": meta["disc"], "year": meta["year"],
            "genre": meta["genre"], "dur": meta["dur"], "protected": meta.get("protected", False),
        })
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as fh:
            json.dump(new_cache, fh)
    except OSError:
        pass
    with lock:
        tracks = out
        scan["gen"] += 1
        scan["state"] = "ready"


def start_scan():
    with lock:
        if scan["state"] == "scanning" or job.get("running"):
            return
        scan["state"] = "scanning"
        scan["done"] = scan["total"] = 0
    threading.Thread(target=run_scan, daemon=True).start()


# ---------------------------------------------------------------- exporting

def clean(name, limit):
    """Make a string safe as a FAT32/Windows file or folder name."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")[:limit].strip(" .")
    if not name or re.match(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\.|$)", name):
        name = "_" + name
    return name


def name_limits(dest):
    """How long folder and song names may be, so that whole paths stay inside
    the 260 characters Windows allows. None if dest leaves too little room."""
    room = 250 - len(dest) - len("\\\\\\ (99).aiff.part")
    folder = min(60, room // 4)
    return (folder, min(90, room - 2 * folder)) if folder >= 12 else None


def build_plan(chosen, dest, to_mp3, library):
    folder_limit, song_limit = name_limits(dest)
    multi_disc = {(t["group"], t["album"]) for t in library if t["disc"] > 1}
    chosen = sorted(chosen, key=lambda t: (t["group"].lower(), t["album"].lower(), t["disc"],
                                           t["track"], t["title"].lower()))
    plan = []
    for t in chosen:
        prefix = ""
        if t["track"]:
            prefix = f"{t['track']:02d} "
            if (t["group"], t["album"]) in multi_disc:
                prefix = f"{max(t['disc'], 1)}-{prefix}"
        convert = to_mp3 and t["ext"] != ".mp3"
        plan.append({
            "t": t, "convert": convert, "ext": ".mp3" if convert else t["ext"],
            "base": os.path.join(dest, clean(t["group"], folder_limit), clean(t["album"], folder_limit),
                                 clean(prefix + t["title"], song_limit)),
        })
    return plan


class Cancelled(Exception):
    pass


def source_id(t):
    """Written into each converted MP3, to recognise it next time."""
    return f"{os.path.basename(t['path'])} {t['size']}"


def is_copy_of(target, item):
    """True if target is this very song from an earlier export, not just one with the same name."""
    t = item["t"]
    try:
        if item["convert"]:
            return str(ID3(target).get("TXXX:ipod-tool-source")) == source_id(t)
        if os.path.getsize(target) != t["size"]:
            return False
        with open(target, "rb") as a, open(t["path"], "rb") as b:
            for quarter in range(4):  # a few samples are enough, and quick even over USB
                a.seek(t["size"] * quarter // 4)
                b.seek(t["size"] * quarter // 4)
                if a.read(65536) != b.read(65536):
                    return False
            return True
    except mutagen.MutagenError:
        return False


def pick_target(item, taken):
    """Choose a file name. Never one that's in use by something else.
    Returns (path, already copied)."""
    n = 1
    with pick_lock:
        while True:
            target = item["base"] + (f" ({n})" if n > 1 else "") + item["ext"]
            n += 1
            if target.lower() in taken:
                continue
            copied = os.path.exists(target)
            if copied and not is_copy_of(target, item):
                continue
            taken.add(target.lower())
            return target, copied


def stop_ffmpeg(p):
    if sys.platform == "win32":
        # ffmpeg may be a small launcher (Chocolatey's is), so stop what it started too
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    p.kill()
    p.communicate()


def convert_to_mp3(t, target):
    base = [FFMPEG, "-nostdin", "-v", "error", "-y", "-i", t["path"], "-map", "0:a:0"]
    mp3 = ["-c:a", "libmp3lame", "-q:a", "2", "-map_metadata", "0",
           "-metadata", f"ipod-tool-source={source_id(t)}", "-id3v2_version", "3", "-f", "mp3", target]
    give_up = time.monotonic() + max(600, t["dur"])
    # keep the cover picture; if it's one MP3 can't hold, go without
    for cover in (["-map", "0:v?", "-c:v", "copy"], []):
        p = subprocess.Popen(base + cover + mp3, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             text=True, errors="replace",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        while True:
            try:
                err = p.communicate(timeout=0.2)[1].strip()
                break
            except subprocess.TimeoutExpired:
                if cancel_flag.is_set() or time.monotonic() > give_up:
                    stop_ffmpeg(p)
                    if cancel_flag.is_set():
                        raise Cancelled from None
                    raise RuntimeError("converting it took too long") from None
        if p.returncode == 0:
            return
        if "no space left" in err.lower():
            break
    raise RuntimeError(err or "ffmpeg failed")


def why_stop(exc, dest, ipod):
    """A problem that would fail every remaining song too, in plain words."""
    if ipod and not os.path.isdir(ipod):
        return "The iPod was unplugged."
    if not os.path.isdir(dest):
        return "The destination drive was unplugged."
    if (getattr(exc, "errno", None) == errno.ENOSPC or getattr(exc, "winerror", None) == 112
            or "no space left" in str(exc).lower()):
        return "The destination drive is full."
    return None


def run_export(plan, dest, ipod):
    taken = set()

    def do_one(item):
        if cancel_flag.is_set():
            return
        t, tmp = item["t"], None
        with lock:
            job["current"] = f"{t['artist']} - {t['title']}"
        try:
            if item["convert"] and t["protected"]:
                raise RuntimeError("copy-protected iTunes purchase, so it can't be converted. "
                                   "Untick Convert to MP3 to copy it as it is.")
            folder = os.path.dirname(item["base"])
            if on_an_ipod(folder):
                raise RuntimeError("its folder there leads back to an iPod")
            os.makedirs(folder, exist_ok=True)
            target, copied = pick_target(item, taken)
            if copied:
                with lock:
                    job["skipped"] += 1
                return
            tmp = target + ".part"
            if item["convert"]:
                convert_to_mp3(t, tmp)
            else:
                shutil.copyfile(t["path"], tmp)
            os.rename(tmp, target)
            with lock:
                job["copied"] += 1
        except Exception as exc:  # keep going; report at the end
            stop = why_stop(exc, dest, ipod)
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            with lock:
                if stop:
                    job["stopped"] = stop
                    cancel_flag.set()
                elif not isinstance(exc, Cancelled):
                    reason = (str(exc).splitlines() or ["unknown problem"])[-1]
                    job["errors"].append(f"{t['artist']} - {t['title']}: {reason}")
        finally:
            with lock:
                job["done"] += 1
                job["bytesDone"] += t["size"]

    workers = min(4, os.cpu_count() or 2) if any(i["convert"] for i in plan) else 1
    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(do_one, plan))
    with lock:
        job.update(running=False, finished=True, cancelled=cancel_flag.is_set(), current="")


def start_export(body):
    global export_thread
    ids = [i for i in body.get("ids") or [] if isinstance(i, int)]
    dest = str(body.get("dest") or "").strip().strip('"')
    if re.fullmatch(r"[A-Za-z]:", dest):
        dest += "\\"
    to_mp3 = bool(body.get("mp3"))
    if not ids:
        return "No songs selected."
    if not dest or not os.path.isabs(dest):
        return "Pick a destination drive or type a full folder path (like E:\\)."
    with lock:
        if job.get("running"):
            return "An export is already running."
        if scan["state"] != "ready" or body.get("gen") != scan["gen"]:
            return "The list of songs has changed. Reload this page and choose again."
        ipod, library = scan["ipod"], tracks
    dest = os.path.abspath(dest)
    if on_an_ipod(dest):
        return "That's on an iPod. Pick a flash drive or a folder on this computer instead."
    if to_mp3 and not FFMPEG:
        return "MP3 conversion needs ffmpeg, which isn't installed."
    if not name_limits(dest):
        return "That folder's path is too long for Windows. Pick one closer to the top of the drive."
    try:
        os.makedirs(dest, exist_ok=True)
        free = shutil.disk_usage(dest).free
        probe = os.path.join(dest, f"ipod-tool-test-{os.getpid()}")
        os.mkdir(probe)  # find out now, not once per song, if it's write-protected
        os.rmdir(probe)
    except OSError as exc:
        return f"Can't save there: {exc.strerror or exc}. Try another drive or folder."
    chosen = [library[i] for i in sorted(set(ids)) if 0 <= i < len(library)]
    plan = build_plan(chosen, dest, to_mp3, library)
    need = 0
    for item in plan:
        if os.path.exists(item["base"] + item["ext"]):
            continue
        # converted MP3s (VBR ~190 kbps) are estimated from duration
        need += (item["t"]["dur"] * 26000 if item["convert"] else 0) or item["t"]["size"]
    if need > free:
        return (f"Not enough room: needs about {need / 1e9:.1f} GB but only "
                f"{free / 1e9:.1f} GB is free there.")
    cancel_flag.clear()
    with lock:
        job.clear()
        job.update(running=True, finished=False, cancelled=False, done=0, total=len(plan),
                   bytesDone=0, bytesTotal=sum(i["t"]["size"] for i in plan), copied=0,
                   skipped=0, errors=[], stopped=None, current="", dest=dest, mp3=to_mp3)
    export_thread = threading.Thread(target=run_export, args=(plan, dest, ipod), daemon=True)
    export_thread.start()
    return None


# ---------------------------------------------------------------- web server

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def allowed(self):
        host = self.headers.get("Host", "")
        if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"):
            return False
        # other websites open in the same browser mustn't reach the songs
        if self.path != "/" and self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
            return False
        origin = self.headers.get("Origin")
        return not origin or urlparse(origin).netloc == host

    def send_json(self, obj, code=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.allowed():
            return self.send_error(403)
        url = urlparse(self.path)
        if url.path == "/":
            with open(UI_FILE, "rb") as fh:
                data = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        elif url.path == "/api/status":
            if scan["state"] == "no_ipod" and find_ipod():
                start_scan()
            with lock:
                status = {"scan": dict(scan), "job": {**job, "errors": list(job.get("errors", []))},
                          "ffmpeg": bool(FFMPEG)}
            self.send_json(status)
        elif url.path == "/api/library":
            with lock:
                lib = {"gen": scan["gen"],
                       "tracks": [{k: v for k, v in t.items() if k != "path"} for t in tracks]}
            self.send_json(lib)
        elif url.path == "/api/drives":
            self.send_json([d for d in list_drives() if not d["ipod"]])
        elif url.path == "/api/stream":
            self.stream(parse_qs(url.query))
        else:
            self.send_error(404)

    def stream(self, query):
        try:
            with lock:
                t = tracks[int(query["id"][0])]
            size = os.path.getsize(t["path"])
        except (KeyError, ValueError, IndexError, OSError):
            return self.send_error(404)
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            else:
                start = max(0, size - int(m.group(2)))
            if start > end:
                return self.send_error(416)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", MIME.get(t["ext"], "application/octet-stream"))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with open(t["path"], "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionError, OSError):
            pass

    def do_POST(self):
        if not self.allowed():
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 10_000_000 or self.headers.get_content_type() != "application/json":
                raise ValueError
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.send_error(400)
        if self.path == "/api/export":
            with export_lock:
                err = start_export(body)
            self.send_json({"ok": not err, "error": err})
        elif self.path == "/api/cancel":
            cancel_flag.set()
            self.send_json({"ok": True})
        elif self.path == "/api/rescan":
            start_scan()
            self.send_json({"ok": True})
        else:
            self.send_error(404)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Windows would otherwise let two copies of the tool share one port
    allow_reuse_address = sys.platform != "win32"


def already_running():
    """The address of a copy that's already open, if there is one."""
    url = f"http://127.0.0.1:{PORT}/"
    try:
        with urllib.request.urlopen(url, timeout=2) as reply:
            return url if b"<title>iPod Tool</title>" in reply.read(2000) else None
    except (OSError, ValueError):
        return None


def make_server():
    for port in range(PORT, PORT + 10):
        try:
            return Server(("127.0.0.1", port), Handler)
        except OSError:
            continue
    sys.exit("Couldn't find a free port to run on.")


def main():
    global IPOD_FOLDER
    parser = argparse.ArgumentParser(description="Browse the music on a classic iPod and copy it off.")
    parser.add_argument("--ipod", metavar="FOLDER",
                        help='use this folder (it must hold "iPod_Control") instead of looking for an iPod')
    parser.add_argument("--no-browser", action="store_true", help="don't open the page automatically")
    args = parser.parse_args()
    if on_an_ipod(HERE):
        sys.exit("The tool is on the iPod itself. Move it to a folder on this computer and start it there.")
    running = already_running()
    if running:
        print(f"iPod Tool is already open at {running}")
        if not args.no_browser:
            webbrowser.open(running)
        return
    if args.ipod:
        IPOD_FOLDER = os.path.abspath(args.ipod)
        if not has_music(IPOD_FOLDER):
            parser.error(f"there is no iPod_Control\\Music folder in {IPOD_FOLDER}")

    server = make_server()
    start_scan()
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"iPod Tool is running at {url}\nLeave this window open while you use it. Press Ctrl+C to quit.")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        cancel_flag.set()
        if export_thread:  # let the song being copied finish
            export_thread.join(30)
        print("\nBye!")


if __name__ == "__main__":
    main()
