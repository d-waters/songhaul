# Songhaul

Get your music off an old iPod. Plug it in, browse it by artist, album or song, tick what you want, and copy it to a flash drive or a folder, with proper names and folders instead of the iPod's scrambled ones. It can also convert songs to MP3 for car stereos and players that don't understand Apple's files.

![The song list with four songs ticked, ready to export as MP3](docs/screenshot.png)

Songhaul is part of [AudioHaul](https://audiohaul.com/), a set of free audio tools that run in your browser.

- **Your iPod is only read, never changed.** The tool also refuses to copy onto an iPod.
- **No iTunes needed.** It runs on your own computer, in your browser. Your music is never uploaded.
- **Listen first.** Press play next to a song to check it's the one you want.
- **Safe to repeat.** Songs already copied are skipped, so you can stop and carry on later. Files that are already there are never replaced.

## What works

| | |
|---|---|
| **iPods** | Ones that show up as a drive: iPod classic and earlier full-size models, mini, nano and shuffle |
| **Not supported** | iPod touch, iPhone and iPad, which don't show their music as a drive |
| **Computer** | Windows 10 or 11. For Mac and Linux, see [below](#mac-and-linux) |

## Get started on Windows

1. Install [Python](https://www.python.org/downloads/) 3.10 or newer.
2. Download this project (**Code → Download ZIP**), then right-click the ZIP file and choose **Extract All**.
3. If iTunes is installed, stop it syncing before you plug the iPod in, because syncing with a different library can erase it. In iTunes, go to **Edit → Preferences → Devices** and tick **Prevent iPods, iPhones, and iPads from syncing automatically**. If you use Apple's newer Apple Devices app, check that it won't sync the iPod either.
4. Plug in the iPod and double-click **`Start Songhaul.bat`**. The first start takes a minute to set itself up. If Windows says it protected your PC, that's because the file was downloaded: choose **More info → Run anyway**.
5. Your browser opens with your music. Tick what you want, choose where to copy it, and press **Export**.

Leave the black window open while you use the tool, and close it when you're done. **Then eject the iPod in File Explorer (right-click → Eject) before you unplug it**, and the flash drive too. Pulling out an iPod that's still busy can damage the music on it.

### Converting to MP3

This needs the free program [ffmpeg](https://ffmpeg.org/). Open the Start menu, type `PowerShell`, open it and run this. Then close the tool and start it again:

```
winget install Gyan.FFmpeg
```

Rather not install anything? Copy the originals, then turn them into MP3s in your browser with the [AudioHaul converter](https://audiohaul.com/). The files stay on your computer.

Titles and artists are kept, and nearly always the cover picture. Songs that are already MP3 are copied as they are. Converting loses a little quality, so leave it off unless something won't play the originals.

## If something goes wrong

**The iPod isn't found.** It has to appear as a drive in File Explorer. If it doesn't, try another cable or port, or put it in disk mode. On most click-wheel iPods, hold Menu and Select until the Apple logo appears, then hold Select and Play/Pause until it says disk mode. Apple has [the steps for each model](https://support.apple.com/101325).

**Windows says the iPod needs to be formatted.** Say no: formatting erases it. The iPod was probably set up on a Mac, and Windows can't read those. Use a Mac or Linux computer instead.

**A song is marked "protected".** It was bought from iTunes before 2009 with copy protection. It can't be converted, so untick **Convert to MP3** to copy it. The copy only plays where your Apple account is authorised. This tool doesn't remove copy protection.

**A song has a strange four-letter name.** No title could be read from the file, so the iPod's own file name is used. This is common with WAV files.

Playlists, ratings and play counts aren't copied.

## Mac and Linux

The tool can't find an iPod or list drives by itself here, so you tell it where the iPod is and type the destination folder on the page. The automatic tests pass on Linux; it hasn't been tried on a Mac.

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python songhaul.py --ipod /path/to/ipod
```

`--ipod` also works on Windows, for example with a backup copy of an iPod. The folder must contain `iPod_Control`, which is usually hidden.

## For developers

One Python file (`songhaul.py`), one page (`ui.html`) and one library ([mutagen](https://mutagen.readthedocs.io/)). The page is served only to your own computer. Run the tests, which build a small pretend iPod, with:

```
python -m unittest
```

## Licence

[MIT](LICENSE). Please use it for music you have the right to copy. Not connected with or endorsed by Apple; iPod and iTunes are Apple's trademarks.
