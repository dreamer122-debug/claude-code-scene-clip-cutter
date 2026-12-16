---
name: scene-clip-cutter
description: "Cut ONE long video into non-overlapping 10-30 s clips, one after another, along its scene changes, drop blurry or shaky seconds, keep source resolution and audio. Use for 'cut this video into clips', 'split into 10-30 second clips', 'chop this video', 'make b-roll clips from this file'."
---

# Scene clip cutter

Cuts one long video into clips of 10-30 s (configurable), one after another in source order. Clips are split at every scene change the detector finds and never overlap. Detection is picture-based: strong changes always count, and weaker ones count when they are a single jump in an otherwise calm second (a hard cut between two dark shots). A cut can still be missed, so the result needs a look; a small gap (about 0.4 s) is left at every cut, and blurry or shaky seconds are left out. Resolution and frame rate of the source are kept; audio is kept unless `--mute`.

Needs: Python 3.9+, `ffmpeg` and `ffprobe` (5.1 or newer) in PATH. No pip packages.

## Steps

1. **Ask only what is missing**: the video path. Output folder defaults to `<video name>_clips` next to the source.
2. **Plan first** (fast, exports nothing):
   ```bash
   python <this skill folder>/scripts/cut_scenes.py "<video>" "<out_dir>" --plan-only
   ```
   Read the summary: number of scene cuts (and how many were "quiet cuts"), seconds dropped, number of clips, min/max length, share of the source kept, then the clip list.
3. **Judge the plan before exporting.** Typical fixes:
   - 0 clips, or less than half of the source kept: usually the shots are shorter than `--min`. In both cases the plan prints a line starting with `# !` with the typical and the longest shot length, and a suggested setting when the shots are the reason; set `--min` below the typical shot length (fast-cut footage with 2-4 s shots needs something like `--min 2 --max 6 --target 3`).
   - A clip contains a hard cut: the cut scored below the threshold, which happens between two similar-looking shots inside a busy passage, and with jump cuts inside lively handheld footage. Lower `--cut-thr` to 6 and plan again.
   - Too many tiny scenes on busy footage: raise `--cut-thr` to 12-15.
   - Good footage is being dropped as "shaky": raise `--mot-floor`, or use `--no-quality` to cut along scenes only.
4. **Export** by running the same command without `--plan-only`.
5. **Verify and report**: clips are named `<source name>_clip_001_MMSS-MMSS.mp4`, so several videos can share one output folder. Read `00_clip_index.tsv` in the output folder (source, no, file, start, end, length), confirm every length is inside the requested range, and extract the first, middle and last frame of every clip (or of at least five clips when there are many) to check that no clip jumps to another scene. Tell the user how many clips, the total kept, and the settings used.

## Options

| Option | Default | Meaning |
|---|---|---|
| `--min` / `--max` / `--target` | 10 / 30 / 18 | clip length in seconds |
| `--cut-thr` | 9 | scene-change sensitivity, lower = more cuts |
| `--soft-thr` | 4 | scores from this value up to `--cut-thr` also count as a cut when they are one isolated jump in a calm second and the picture really changes; `0` turns this off |
| `--mot-floor` / `--blur-floor` | 25 / 8 | shake and blur ceilings, lower = stricter |
| `--no-quality` | off | keep everything, only cut along scenes |
| `--mute` | off | drop the audio |
| `--vcodec`, `--crf` | libx264, 18 | or a hardware encoder: `h264_videotoolbox` (Mac), `h264_nvenc` (NVIDIA) |
| `--work <dir>` | temp, removed afterwards | keep the measurement files and `cutlist.tsv` |

Environment: `BROLL_THREADS=4` limits ffmpeg threads, `BROLL_NICE=1` runs ffmpeg at low priority.

## Limits - say these to the user when relevant

- Scene detection compares pictures. A hard cut between two very similar shots, or a jump cut inside lively handheld footage, can be missed at the default threshold; dissolves and fades are not detected as cuts.
- Clips are re-encoded (frame-accurate cuts need it). CRF 18 is visually close to the source but not lossless.
- Scenes shorter than `--min` are dropped, not padded, so the clips do not cover every second of the source.
- Running the same video again into the same folder replaces clips that get the same name; clips of other videos are left alone.
- The source file is never modified.
