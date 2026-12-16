# Scene Clip Cutter: a Claude Code skill that splits long videos into clips

![Scene Clip Cutter: long video in, clean clips out](assets/cover.png)

Give it one long video. It finds the scene changes with ffmpeg, leaves out blurry and shaky seconds, and exports clips that never overlap, at source resolution and with audio. It runs on your machine: no account, no upload, no API key.

It is a [Claude Code](https://claude.com/claude-code) skill, and the Python script also works on its own from a terminal.

## Quick start

You need Python 3.9+ and `ffmpeg` / `ffprobe` 5.1+ in your PATH (Windows: `winget install ffmpeg`, macOS: `brew install ffmpeg`). There are no pip packages to install.

**macOS / Linux**

```bash
git clone https://github.com/dreamer122-debug/claude-code-scene-clip-cutter.git
mkdir -p ~/.claude/skills
cp -R claude-code-scene-clip-cutter/skills/scene-clip-cutter ~/.claude/skills/
```

**Windows PowerShell**

```powershell
git clone https://github.com/dreamer122-debug/claude-code-scene-clip-cutter.git
New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
Copy-Item -Recurse -Force claude-code-scene-clip-cutter\skills\scene-clip-cutter "$HOME\.claude\skills\"
```

Start a new Claude Code session and ask:

```
Cut market-walk.mp4 into clips of 8 to 20 seconds. Show me the plan first.
```

## Without Claude Code

```bash
cd claude-code-scene-clip-cutter
python skills/scene-clip-cutter/scripts/cut_scenes.py long.mp4 out --plan-only   # print the cut list only
python skills/scene-clip-cutter/scripts/cut_scenes.py long.mp4 out               # export the clips
```

On macOS and Linux the command is usually `python3`. This is the plan for a 39-second test video made of three shots:

```
# Scene cuts      : 2 (score >= 9: 2; quiet cuts, score 4-9 alone in a calm second: 0)
# Seconds dropped (blurry/shaky): 0
# Clips 10-30s      : 3
# Kept: 38s / 39s (98%) | length min=11.9 max=13.7 mean=12.7s
     1      0.00 -    11.88 s  (11.9s)
     2     12.30 -    24.88 s  (12.6s)
     3     25.30 -    39.00 s  (13.7s)
```

The export also writes `00_clip_index.tsv` with the start, end and length of every clip.

## Options you will actually use

| Option | Default | Use it when |
|---|---|---|
| `--min` `--max` `--target` | 10 / 30 / 18 | You want other clip lengths. Fast-cut footage: `--min 2 --max 6 --target 3` |
| `--cut-thr` | 9 | A cut was missed: try 6. Too many cuts: try 12 to 15 |
| `--no-quality` | off | You want to keep blurry and shaky seconds too |
| `--mute` | off | You want clips without sound |

Run the script with `-h` for the full list.

## Limits

- Detection compares pictures. A cut between two very similar shots can be missed, and fades and dissolves are not treated as cuts.
- Shots shorter than `--min` are dropped, so the clips do not cover every second of the source.
- Clips are re-encoded at CRF 18: visually close to the source, not lossless. The source file is never changed.
- Tested on Windows 11. Written as plain Python + ffmpeg for macOS and Linux, not tested there yet. Reports from those systems are welcome in Issues.

## More skills for footage

I also sell a [B-roll & Footage Toolkit](https://bravesong1.gumroad.com/l/broll-footage-toolkit) (10 USD). It contains this skill plus four more: keep only steady-camera parts, sort clips into folders, grade a whole folder to one look, and assemble a finished film with music. This repository works on its own without it.

## Licence

Free to use on unlimited projects, including paid client work. You may modify it and fork it on GitHub. You may not sell it. Full text in [LICENSE.txt](LICENSE.txt).
