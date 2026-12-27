"""Checks for iPod Tool. No iPod needed: they build a small pretend one.

Run:  python -m unittest
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from unittest import mock

from mutagen.id3 import TALB, TIT2, TPE1, TRCK
from mutagen.wave import WAVE

import ipod_tool as app


def make_song(path, title=None, artist=None, album=None, track=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * 8000)
    if title:
        f = WAVE(path)
        f.add_tags()
        for frame, value in ((TIT2, title), (TPE1, artist), (TALB, album), (TRCK, track)):
            if value:
                f.tags.add(frame(encoding=3, text=str(value)))
        f.save()


def wait_for(check, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.ipod = os.path.join(self.tmp, "ipod")
        self.music = os.path.join(self.ipod, "iPod_Control", "Music", "F00")
        self.out = os.path.join(self.tmp, "out")
        make_song(os.path.join(self.music, "AAAA.wav"), "First Song", "The Testers", "Demo: One", "1/2")
        make_song(os.path.join(self.music, "BBBB.wav"), "Second Song", "The Testers", "Demo: One", "2/2")
        make_song(os.path.join(self.music, "CCCC.wav"))
        for name, value in (("IPOD_FOLDER", self.ipod),
                            ("CACHE_FILE", os.path.join(self.tmp, "cache.json"))):
            p = mock.patch.object(app, name, value)
            p.start()
            self.addCleanup(p.stop)
        app.job.clear()
        app.job["running"] = False
        app.scan["state"] = "idle"
        app.cancel_flag.clear()

    def scan(self):
        app.start_scan()
        wait_for(lambda: app.scan["state"] != "scanning")

    def export(self, **body):
        body = {"ids": [t["id"] for t in app.tracks], "dest": self.out, "gen": app.scan["gen"], **body}
        err = app.start_export(body)
        if not err:
            wait_for(lambda: app.job.get("finished"))
        return err

    def files(self):
        return sorted(os.path.relpath(os.path.join(d, n), self.out).replace(os.sep, "/")
                      for d, _, names in os.walk(self.out) for n in names)


class Scanning(Base):
    def test_reads_tags(self):
        self.scan()
        self.assertEqual(app.scan["state"], "ready")
        first = next(t for t in app.tracks if t["title"] == "First Song")
        self.assertEqual((first["artist"], first["album"], first["track"]), ("The Testers", "Demo: One", 1))
        self.assertIn("CCCC", [t["title"] for t in app.tracks])

    def test_no_ipod(self):
        app.IPOD_FOLDER = os.path.join(self.tmp, "nothing")
        self.scan()
        self.assertEqual(app.scan["state"], "no_ipod")

    def test_unplugged_while_scanning_does_not_get_stuck(self):
        unplugged = self.ipod + " unplugged"
        real = app.read_tags

        def unplug(path):
            with app.lock:
                if os.path.isdir(self.ipod):
                    os.rename(self.ipod, unplugged)
            return real(path)

        with mock.patch.object(app, "read_tags", side_effect=unplug):
            self.scan()
        self.assertEqual(app.scan["state"], "error")
        os.rename(unplugged, self.ipod)
        self.scan()
        self.assertEqual(app.scan["state"], "ready")

    def test_unreadable_song_is_tried_again_next_time(self):
        with mock.patch.object(app.mutagen, "File", side_effect=OSError("bad read")):
            self.scan()
        self.scan()
        self.assertIn("First Song", [t["title"] for t in app.tracks])


    def test_one_damaged_tag_does_not_stop_the_rest(self):
        real = app.mutagen.File

        def damaged(path, *a, **k):
            f = real(path, *a, **k)
            if path.endswith("CCCC.wav"):
                f.info.length = float("nan")
            return f

        with mock.patch.object(app.mutagen, "File", side_effect=damaged):
            self.scan()
        self.assertEqual((app.scan["state"], len(app.tracks)), ("ready", 3))

    def test_unreadable_folder_is_reported(self):
        real = os.scandir

        def scandir(path):
            if str(path).endswith("F00"):
                raise PermissionError("damaged folder")
            return real(path)

        with mock.patch.object(app.os, "scandir", side_effect=scandir):
            self.scan()
        self.assertEqual(app.scan["unreadable"], 1)

    def test_m4p_is_always_protected(self):
        path = os.path.join(self.music, "EEEE.m4p")
        with open(path, "wb") as fh:
            fh.write(b"not really a song")
        self.assertTrue(app.read_tags(path)["protected"])


class Exporting(Base):
    def twins(self):
        """Two different songs that want the same file name."""
        shutil.rmtree(self.music)
        make_song(os.path.join(self.music, "AAAA.wav"), "Same", "Twins", "Pair", "1")
        make_song(os.path.join(self.music, "BBBB.wav"), "Same", "Twins", "Pair", "1")
        with open(os.path.join(self.music, "BBBB.wav"), "r+b") as fh:
            fh.seek(8000)
            fh.write(b"\x11" * 200)  # same size, different sound
        self.scan()

    def outputs(self):
        found = []
        for d, _, names in os.walk(self.out):
            for n in names:
                with open(os.path.join(d, n), "rb") as fh:
                    found.append(fh.read())
        return found

    def test_same_named_songs_exported_separately_are_both_kept(self):
        self.twins()
        for ids in ([1], [0], [0, 1]):
            self.export(ids=ids)
        self.assertEqual(self.files(), ["Twins/Pair/01 Same (2).wav", "Twins/Pair/01 Same.wav"])
        self.assertEqual(len(set(self.outputs())), 2)
        self.assertEqual(app.job["skipped"], 2)

    @unittest.skipUnless(app.FFMPEG, "needs ffmpeg")
    def test_same_named_songs_converted_separately_are_both_kept(self):
        self.twins()
        for ids in ([1], [0], [0, 1]):
            self.export(ids=ids, mp3=True)
        self.assertEqual(self.files(), ["Twins/Pair/01 Same (2).mp3", "Twins/Pair/01 Same.mp3"])
        self.assertEqual((app.job["skipped"], app.job["errors"]), (2, []))

    def test_never_replaces_a_file_it_did_not_make(self):
        self.scan()
        mine = os.path.join(self.out, "The Testers", "Demo_ One", "01 First Song.wav")
        os.makedirs(os.path.dirname(mine))
        with open(mine, "w") as fh:
            fh.write("mine")
        self.export()
        with open(mine) as fh:
            self.assertEqual(fh.read(), "mine")

    def test_old_selection_is_refused_after_a_rescan(self):
        self.scan()
        old = app.scan["gen"]
        self.scan()
        self.assertIn("changed", self.export(gen=old))

    def test_rescan_waits_for_the_export(self):
        self.scan()
        app.job["running"] = True
        app.start_scan()
        self.assertEqual(app.scan["state"], "ready")

    def test_unwritable_destination_is_refused_up_front(self):
        self.scan()
        with mock.patch.object(app.os, "mkdir", side_effect=PermissionError("denied")):
            self.assertTrue(self.export(dest=self.tmp))

    def test_deep_folder_stays_within_the_windows_limit(self):
        make_song(os.path.join(self.music, "LLLL.wav"), "T" * 200, "A" * 200, "B" * 200)
        self.scan()
        dest = os.path.join(self.tmp, "d" * (150 - len(self.tmp)))
        for item in app.build_plan(app.tracks, dest, False, app.tracks):
            self.assertLessEqual(len(item["base"]) + len(" (99).aiff.part"), 250)
        self.assertIn("too long", self.export(dest=os.path.join(self.tmp, "x" * 90, "y" * 90, "z" * 40)))

    def test_full_drive_stops_a_conversion(self):
        self.scan()
        with mock.patch.object(app, "FFMPEG", "ffmpeg"), \
                mock.patch.object(app, "convert_to_mp3", side_effect=RuntimeError("No space left on device")):
            self.export(mp3=True)
        self.assertIn("full", app.job["stopped"])

    @unittest.skipUnless(app.FFMPEG, "needs ffmpeg")
    def test_cancel_stops_a_conversion_part_way(self):
        with wave.open(os.path.join(self.tmp, "long.wav"), "wb") as w:
            w.setparams((1, 2, 8000, 0, "NONE", ""))
            w.writeframes(b"\0\0" * 8000 * 60)
        real = subprocess.Popen

        def real_time(args, **kw):  # -re makes ffmpeg take the full minute
            return real([args[0], "-re", *args[1:]] if args[0] == app.FFMPEG else args, **kw)

        threading.Timer(1, app.cancel_flag.set).start()
        start = time.time()
        with mock.patch.object(app.subprocess, "Popen", side_effect=real_time), \
                self.assertRaises(app.Cancelled):
            app.convert_to_mp3({"path": os.path.join(self.tmp, "long.wav"), "dur": 60, "size": 1},
                               os.path.join(self.tmp, "o.mp3"))
        self.assertLess(time.time() - start, 5)

    def test_copies_into_artist_and_album_folders(self):
        self.scan()
        self.assertIsNone(self.export())
        self.assertEqual(self.files(), ["The Testers/Demo_ One/01 First Song.wav",
                                        "The Testers/Demo_ One/02 Second Song.wav",
                                        "Unknown Artist/Unknown Album/CCCC.wav"])
        self.export()
        self.assertEqual((app.job["copied"], app.job["skipped"]), (0, 3))

    def test_never_writes_to_an_ipod(self):
        self.scan()
        other = os.path.join(self.tmp, "second ipod")
        os.makedirs(os.path.join(other, "iPod_Control", "Music"))
        for dest in (self.ipod, os.path.join(self.ipod, "new", "folder"), os.path.join(other, "songs")):
            self.assertIn("iPod", self.export(dest=dest) or "")
            self.assertFalse(os.path.exists(os.path.join(dest, "The Testers")))

    def test_bad_destinations(self):
        self.scan()
        for dest in ("", "just a name"):
            self.assertTrue(self.export(dest=dest))

    def test_unplugged_while_copying_stops_with_one_message(self):
        self.scan()
        shutil.rmtree(self.ipod)
        self.export()
        self.assertIn("iPod", app.job["stopped"])
        self.assertEqual(app.job["errors"], [])

    def test_protected_song_explains_itself(self):
        self.scan()
        with mock.patch.object(app, "FFMPEG", "ffmpeg"):
            for t in app.tracks:
                t["protected"] = True
            self.export(mp3=True)
        self.assertEqual(len(app.job["errors"]), 3)
        self.assertIn("copy-protected", app.job["errors"][0])

    def test_awkward_names(self):
        self.assertEqual(app.clean("AC/DC", 60), "AC_DC")
        self.assertEqual(app.clean("con", 60), "_con")
        self.assertEqual(app.clean("...", 60), "_")
        self.assertEqual(app.clean("Aux. 1", 60), "_Aux. 1")
        self.assertEqual(app.clean("Confetti", 60), "Confetti")

    @unittest.skipUnless(app.FFMPEG, "needs ffmpeg")
    def test_mp3_keeps_tags_and_cover(self):
        song = os.path.join(self.music, "DDDD.m4a")
        cover = os.path.join(self.tmp, "cover.jpg")
        run = lambda *a: subprocess.run([app.FFMPEG, "-v", "error", "-y", *a], check=True)
        run("-f", "lavfi", "-i", "color=red:s=64x64", "-frames:v", "1", cover)
        run("-f", "lavfi", "-i", "sine=d=1", "-i", cover, "-map", "0:a", "-map", "1:v", "-c:a", "aac",
            "-c:v", "copy", "-disposition:v", "attached_pic", "-metadata", "title=With Cover",
            "-metadata", "artist=Someone Else", song)
        self.scan()
        self.assertIsNone(self.export(mp3=True))
        self.assertEqual(app.job["errors"], [])
        self.assertEqual({os.path.splitext(n)[1] for n in self.files()}, {".mp3"})
        out = app.mutagen.File(os.path.join(self.out, "Someone Else", "Unknown Album", "With Cover.mp3"))
        self.assertEqual(str(out.tags["TIT2"]), "With Cover")
        self.assertEqual(len(out.tags.getall("APIC")), 1)


class Web(Base):
    def setUp(self):
        super().setUp()
        self.server = app.make_server()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def get(self, path, **headers):
        with urllib.request.urlopen(urllib.request.Request(self.url + path, headers=headers)) as r:
            return r.status, r.read()

    def test_second_copy_gets_its_own_port(self):
        second = app.make_server()
        self.addCleanup(second.server_close)
        self.assertNotEqual(second.server_port, self.server.server_port)

    def test_page_and_library(self):
        self.scan()
        self.assertIn(b"iPod Tool", self.get("/")[1])
        lib = json.loads(self.get("/api/library")[1])["tracks"]
        self.assertEqual(len(lib), 3)
        self.assertNotIn("path", lib[0])

    def test_playing_part_of_a_song(self):
        self.scan()
        status, data = self.get("/api/stream?id=0", Range="bytes=0-3")
        self.assertEqual((status, data), (206, b"RIFF"))

    def test_other_websites_are_refused(self):
        for headers in ({"Origin": "http://example.com"}, {"Host": "example.com"}):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.get("/api/library", **headers)
            self.assertEqual(e.exception.code, 403)
            e.exception.close()

    def post(self, path, data, kind="application/json"):
        req = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": kind})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status
        except urllib.error.HTTPError as e:
            e.close()
            return e.code

    def test_odd_requests_are_refused(self):
        self.assertEqual(self.post("/api/cancel", b"{}"), 200)
        self.assertEqual(self.post("/api/export", b"[]"), 400)
        self.assertEqual(self.post("/api/export", b"nonsense"), 400)
        self.assertEqual(self.post("/api/export", b"{}", "text/plain"), 400)
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.get("/api/status", **{"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(e.exception.code, 403)
        e.exception.close()

    def test_page_cannot_be_framed(self):
        with urllib.request.urlopen(self.url + "/") as r:
            self.assertEqual(r.headers["X-Frame-Options"], "DENY")

    def test_knows_when_it_is_already_running(self):
        with mock.patch.object(app, "PORT", self.server.server_port):
            self.assertEqual(app.already_running(), self.url + "/")

    def test_finds_an_ipod_plugged_in_later(self):
        app.IPOD_FOLDER = os.path.join(self.tmp, "nothing")
        self.scan()
        app.IPOD_FOLDER = self.ipod
        self.get("/api/status")
        wait_for(lambda: app.scan["state"] == "ready")


if __name__ == "__main__":
    unittest.main()
