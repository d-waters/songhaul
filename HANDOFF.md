# Songhaul handoff

Updated: 2026-12-27
Status: Completed

## What this is
Formerly iPod Tool; its folder on the owner's computer is still `Labs/ipodTool`. A small Windows tool that opens in the browser to browse the music on a classic iPod and copy it to a flash drive or folder, converting to MP3 if wanted. It only reads from the iPod.

## Where it stands
Finished and ready to be made public once the owner says so. The final polish fixed the bugs below, and added a README, an MIT licence, automatic tests and a launcher that sets itself up on a new computer.

- Fixed: clicking an album showed no songs; column headings were piled up; unplugging the iPod while it was being read left the tool stuck; two copies shared one port; tags on WAV and AIFF songs were ignored.
- Added: covers are kept in MP3s; the iPod is noticed when plugged in; it refuses to copy onto any iPod; `--ipod FOLDER` for a backup copy.
- Reviewed by Codex (Astra) and Gemini (Neon) before release. Their worst find is fixed: two different songs with the same name could overwrite each other on the flash drive. Files already there are now never replaced.
- Checked on Windows and Linux with a pretend iPod. The polished version has not been tried with a real iPod, or on a Mac.
- The saved music list (library_cache.json) is deliberately kept out of git and was never in its history.

## Next steps
1. Try it once with a real iPod: read it, play a song, copy an album, convert an album.

## Waiting for the owner
1. Making the GitHub project public. It was started afresh on 27 December with one clean commit.
2. Deleting the old private GitHub project, `ipod-tool-old`. Its history is also saved in `work/backup/` on the owner's computer.

## How to run and check it
- Double-click `Start Songhaul.bat` (needs Python; it installs the rest in `.venv`), or run `python songhaul.py`.
- MP3 conversion needs ffmpeg installed.
- Tests: `python -m unittest` (a few seconds, no iPod needed).
