# Songhaul handoff

Updated: 2026-12-27
Status: Completed

## What this is
Formerly iPod Tool; its folder on the owner's computer is still `Labs/ipodTool`. A small Windows tool that opens in the browser to browse the music on a classic iPod and copy it to a flash drive or folder, converting to MP3 if wanted. It only reads from the iPod.

## Where it stands
Finished, and public at https://github.com/d-waters/songhaul since 27 December 2026. The final polish fixed the bugs below, and added a README, an MIT licence, automatic tests and a launcher that sets itself up on a new computer.

- Fixed: clicking an album showed no songs; column headings were piled up; unplugging the iPod while it was being read left the tool stuck; two copies shared one port; tags on WAV and AIFF songs were ignored.
- Added: covers are kept in MP3s; the iPod is noticed when plugged in; it refuses to copy onto any iPod; `--ipod FOLDER` for a backup copy.
- Reviewed by Codex (Astra) and Gemini (Neon) before release. Their worst find is fixed: two different songs with the same name could overwrite each other on the flash drive. Files already there are now never replaced.
- Checked on Windows and Linux with a pretend iPod. The owner has used the tool to take the music off a real iPod; that was probably before the final polish. It has not been tried on a Mac.
- The saved music list (library_cache.json) is deliberately kept out of git and was never in its history.

## Next steps
1. Nothing planned. If a real iPod is at hand again, a quick copy and convert would confirm the polished version.

## Waiting for the owner
1. Deleting the old private GitHub project, `ipod-tool-old`.

## How to run and check it
- Double-click `Start Songhaul.bat` (needs Python; it installs the rest in `.venv`), or run `python songhaul.py`.
- MP3 conversion needs ffmpeg installed.
- Tests: `python -m unittest` (a few seconds, no iPod needed).
