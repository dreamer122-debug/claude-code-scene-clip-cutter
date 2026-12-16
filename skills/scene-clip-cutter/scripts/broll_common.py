#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared helpers for the B-roll & Footage Toolkit scripts.

Every skill folder carries its own copy of this file, so each skill works on
its own. Standard library only.

Environment switches (optional, read by every script):
  BROLL_THREADS=4   limit ffmpeg to N threads (default: let ffmpeg decide)
  BROLL_NICE=1      run ffmpeg at low CPU priority (keeps the computer usable)
"""
import collections
import json
import math
import os
import re
import shutil
import subprocess
import sys

VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mts", ".m2ts", ".webm")


def die(msg, code=1):
    print("ERROR: " + msg, file=sys.stderr)
    sys.exit(code)


def tool(name):
    path = shutil.which(name)
    if not path:
        die(name + " was not found in PATH. Install ffmpeg (it ships with ffprobe) "
            "and open a new terminal.")
    return path


def thread_args():
    """['-threads', N] when BROLL_THREADS is set, else []."""
    n = os.environ.get("BROLL_THREADS", "").strip()
    return ["-threads", n] if n.isdigit() and int(n) > 0 else []


def filter_thread_args():
    n = os.environ.get("BROLL_THREADS", "").strip()
    return ["-filter_threads", n] if n.isdigit() and int(n) > 0 else []


def _priority_kwargs():
    if os.environ.get("BROLL_NICE", "").strip() not in ("1", "true", "yes"):
        return {}
    if os.name == "nt":
        return {"creationflags": 0x00004000}  # BELOW_NORMAL_PRIORITY_CLASS
    return {"preexec_fn": lambda: os.nice(10)}


def run(cmd, **kw):
    """subprocess.run with the optional low-priority switch applied."""
    kw.update(_priority_kwargs())
    return subprocess.run(cmd, **kw)


def popen(cmd, **kw):
    kw.update(_priority_kwargs())
    return subprocess.Popen(cmd, **kw)


def ffmpeg_base():
    return [tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin"]


def probe(path):
    """Return dict: width, height, fps, rotation, duration, has_audio, portrait."""
    out = subprocess.run(
        [tool("ffprobe"), "-v", "error",
         "-show_entries",
         "stream=codec_type,width,height,r_frame_rate:stream_side_data=rotation:"
         "stream_tags=rotate:format=duration",
         "-of", "json", path],
        capture_output=True, text=True).stdout
    try:
        j = json.loads(out)
    except Exception:
        j = {}
    info = {"width": 0, "height": 0, "fps": 0.0, "rotation": 0,
            "duration": 0.0, "has_audio": False, "portrait": False, "ok": False}
    try:
        info["duration"] = float(j.get("format", {}).get("duration", 0) or 0)
    except Exception:
        pass
    for st in j.get("streams", []):
        if st.get("codec_type") == "audio":
            info["has_audio"] = True
        elif st.get("codec_type") == "video" and not info["ok"]:
            try:
                info["width"] = int(st["width"])
                info["height"] = int(st["height"])
                n, d = (st.get("r_frame_rate") or "0/1").split("/")
                info["fps"] = float(n) / float(d) if float(d) else 0.0
            except Exception:
                continue
            rot = 0
            for sd in st.get("side_data_list", []) or []:
                if "rotation" in sd:
                    try:
                        rot = int(float(sd["rotation"]))
                    except Exception:
                        pass
            if not rot:
                try:
                    rot = int(float((st.get("tags") or {}).get("rotate", 0)))
                except Exception:
                    rot = 0
            info["rotation"] = rot
            info["ok"] = True
    w, h, r = info["width"], info["height"], abs(info["rotation"]) % 180
    info["portrait"] = bool((h > w and r == 0) or (w > h and r == 90))
    return info


def list_videos(folder, recursive=False):
    out = []
    if recursive:
        for dp, _dn, fn in os.walk(folder):
            for f in fn:
                if f.lower().endswith(VIDEO_EXTS) and not f.startswith("._"):
                    out.append(os.path.join(dp, f))
    else:
        for f in os.listdir(folder):
            p = os.path.join(folder, f)
            if (os.path.isfile(p) and f.lower().endswith(VIDEO_EXTS)
                    and not f.startswith("._")):
                out.append(p)
    return sorted(out)


# ---------------------------------------------------------------- analysis
def analyze(video, metrics_path, width=640, fps=15, tcap=None):
    """Measure blur, frame-to-frame motion and scene-change score per frame.

    Writes ffmpeg 'metadata=print' output to metrics_path and returns the
    number of frames measured. Runs on a small copy of the picture, so it is
    much faster than real time on most footage.
    """
    metrics_path = os.path.abspath(metrics_path)
    work = os.path.dirname(metrics_path)
    os.makedirs(work, exist_ok=True)
    name = os.path.basename(metrics_path)
    if os.path.exists(metrics_path):
        os.remove(metrics_path)
    cmd = ffmpeg_base() + thread_args()
    if tcap:
        cmd += ["-t", str(tcap)]
    cmd += ["-i", os.path.abspath(video), "-an"] + filter_thread_args() + [
        "-vf", "scale=%d:-2,fps=%s,blurdetect,scdet=threshold=0,"
               "metadata=print:file=%s" % (width, fps, name),
        "-f", "null", "-"]
    # cwd = work folder, so the filter gets a plain file name (no drive colon
    # or spaces to escape on Windows).
    r = run(cmd, cwd=work, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(metrics_path):
        die("ffmpeg analysis failed for %s\n%s\n(needs an ffmpeg build with the "
            "blurdetect and scdet filters, ffmpeg 5.1 or newer)" % (video, r.stderr.strip()))
    n = 0
    with open(metrics_path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.startswith("frame:"):
                n += 1
    return n


def parse_metrics(metrics_path):
    """Return (frames, scores): frames = [(t, blur, mafd)], scores = [(t, scd_score)]."""
    frames, scores = [], []
    t = blur = mafd = None
    with open(metrics_path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if line.startswith("frame:"):
                if t is not None and blur is not None and mafd is not None:
                    frames.append((t, blur, mafd))
                m = re.search(r"pts_time:([\d.]+)", line)
                t = float(m.group(1)) if m else None
                blur = mafd = None
            elif line.startswith("lavfi.blur="):
                try:
                    blur = float(line.split("=")[1])
                except Exception:
                    blur = None
            elif line.startswith("lavfi.scd.mafd="):
                try:
                    mafd = float(line.split("=")[1])
                except Exception:
                    mafd = 0.0
            elif line.startswith("lavfi.scd.score="):
                try:
                    s = float(line.split("=")[1])
                except Exception:
                    s = 0.0
                if t is not None:
                    scores.append((t, s))
    if t is not None and blur is not None and mafd is not None:
        frames.append((t, blur, mafd))
    return frames, scores


def pct(sorted_arr, q):
    return sorted_arr[min(len(sorted_arr) - 1, int(q * len(sorted_arr)))]


def scene_cuts(scores, cut_thr, min_gap=1.0):
    cuts, last = [], -9.0
    for tt, s in sorted(scores):
        if s >= cut_thr and tt - last > min_gap:
            cuts.append(round(tt, 2))
            last = tt
    return cuts


def frame_similarity(video, t_before, t_after, w=32, h=18):
    """Compare two moments of a video on tiny grey pictures.

    Returns the correlation (-1..1; near 1 = same picture, also when one is
    darker), or None when either picture is flat (black, one colour) or cannot
    be read. Pure Python, no numpy.
    """
    pics = []
    for t in (t_before, t_after):
        cmd = ffmpeg_base() + ["-ss", "%.3f" % max(0.0, t), "-i", video, "-frames:v", "1",
                               "-vf", "scale=%d:%d:flags=area,format=gray" % (w, h),
                               "-f", "rawvideo", "-"]
        r = run(cmd, capture_output=True)
        if r.returncode != 0 or len(r.stdout) < w * h:
            return None
        pics.append(list(r.stdout[:w * h]))
    a, b = pics
    n = float(len(a))
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va < n * 4 or vb < n * 4:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def scene_cuts_quiet(video, frames, scores, cut_thr, soft_thr=4.0, ratio=6.0,
                     same_pic=0.6, min_gap=1.0):
    """Scene cuts, including hard cuts that score below cut_thr.

    A cut between two dark or low-contrast shots can score 4-9, the same range
    as hand movement in lively footage. What tells them apart is the
    neighbourhood: a real cut is one isolated jump in an otherwise calm second.
    So a score in [soft_thr, cut_thr) counts as a cut when it is at least
    `ratio` times the median frame difference of the 2 s around it AND the
    pictures just before and after are not the same picture (which rules out
    the first frame of a fade and blinking titles).
    Returns (cuts, n_soft): the sorted cut times and how many came from the
    soft rule.
    """
    strong = set(scene_cuts(scores, cut_thr, min_gap))
    ts = [(t, m) for (t, _b, m) in frames]
    cand = []
    for tt, s in sorted(scores):
        if not (soft_thr <= s < cut_thr):
            continue
        near = sorted(m for (t, m) in ts if 0.1 < abs(t - tt) <= 1.0)
        if not near:
            continue
        med = max(0.3, near[len(near) // 2])
        if s >= ratio * med:
            cand.append((tt, s))
    cuts = sorted(strong)
    soft = 0
    for tt, s in cand:
        if any(abs(tt - c) <= min_gap for c in cuts):
            continue
        sim = frame_similarity(video, tt - 0.12, tt + 0.05)
        if sim is not None and sim >= same_pic:
            continue
        cuts.append(round(tt, 2))
        cuts.sort()
        soft += 1
    return cuts, soft


def per_second(frames, total, motion_quantile=0.9):
    """Per-second median blur and motion quantile. Missing seconds copy the previous one."""
    bins = collections.defaultdict(list)
    for (tt, b, mf) in frames:
        bins[int(tt)].append((b, mf))
    max_sec = int(math.floor(total))
    sblur, smot = {}, {}
    for s in range(max_sec + 1):
        vs = bins.get(s)
        if not vs:
            sblur[s] = sblur.get(s - 1, 5.0)
            smot[s] = smot.get(s - 1, 5.0)
            continue
        bl = sorted(v[0] for v in vs)
        mo = sorted(v[1] for v in vs)
        sblur[s] = bl[len(bl) // 2]
        smot[s] = mo[min(len(mo) - 1, int(motion_quantile * len(mo)))]
    return sblur, smot, max_sec


def bad_seconds(sblur, smot, max_sec, blur_pct=0.97, blur_mult=1.5, blur_floor=8.0,
                mot_pct=0.98, mot_floor=25.0):
    """Seconds that are unusually blurry or shaky compared with the rest of the file."""
    ab = sorted(sblur.values())
    am = sorted(smot.values())
    blur_thr = max(pct(ab, blur_pct), pct(ab, 0.5) * blur_mult, blur_floor)
    mot_thr = max(pct(am, mot_pct), mot_floor)
    bad = set()
    for s in range(max_sec + 1):
        if sblur[s] > blur_thr or smot[s] > mot_thr:
            bad.add(s)
    return bad, blur_thr, mot_thr, pct(ab, 0.5)


# ---------------------------------------------------------------- encoding
def encoder_args(vcodec, height, crf=18, preset="medium"):
    """Video encoder arguments.

    libx264 / libx265 use constant quality (crf). Any other encoder name
    (h264_videotoolbox, h264_nvenc, hevc_videotoolbox ...) gets a bitrate
    picked from the frame height.
    """
    if vcodec in ("libx264", "libx265"):
        return ["-c:v", vcodec, "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p"]
    if height >= 2000:
        bv, mx = "55M", "65M"
    elif height >= 1300:
        bv, mx = "40M", "48M"
    else:
        bv, mx = "24M", "28M"
    return ["-c:v", vcodec, "-b:v", bv, "-maxrate", mx, "-bufsize", mx, "-pix_fmt", "yuv420p"]


def rate_str(fps, factor=1.0):
    """Frame rate as an exact fraction string for ffmpeg ('25', '45/2', '30000/1001')."""
    from fractions import Fraction
    if not fps or fps <= 0:
        return None
    fr = None
    for num, den in ((24000, 1001), (30000, 1001), (60000, 1001), (120000, 1001)):
        if abs(fps - num / den) < 0.01:
            fr = Fraction(num, den)
    if fr is None:
        fr = Fraction(fps).limit_denominator(1000)
    fr = fr * Fraction(str(factor)).limit_denominator(1000)
    return str(fr.numerator) if fr.denominator == 1 else "%d/%d" % (fr.numerator, fr.denominator)


def safe_stem(path, limit=40):
    """File name without extension, reduced to characters that are safe in a clip name.

    Accented letters keep their base letter (a name such as "canh quay" written
    with Vietnamese accents becomes "canh-quay"), everything else becomes a dash.
    """
    import re
    import unicodedata
    stem = os.path.splitext(os.path.basename(path))[0]
    stem = stem.replace(u"\u0111", "d").replace(u"\u0110", "D")
    stem = "".join(c for c in unicodedata.normalize("NFKD", stem) if not unicodedata.combining(c))
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-._")
    return (stem or "source")[:limit]


def merge_index(index_path, header, source, rows):
    """Write the clip index, keeping the rows that belong to OTHER source files.

    header: list of column names, the first one must be 'source'.
    rows:   list of lists; row[0] is the source name.
    An index written by the other cutting tool (different columns) is not
    thrown away: the columns are merged and a missing value stays empty.
    Rows of the same source written by the other tool are kept as well.
    Returns the number of rows kept from the old index.
    """
    kept, cols = [], list(header)
    if os.path.isfile(index_path):
        with open(index_path, encoding="utf-8") as f:
            lines = [ln.rstrip("\r\n") for ln in f]
        if lines and lines[0].split("\t")[:1] == ["source"]:
            old = lines[0].split("\t")
            foreign = [c for c in old if c not in cols]
            new_names = set(str(r[header.index("file")]) for r in rows) if "file" in header else set()
            for ln in lines[1:]:
                if not ln:
                    continue
                d = dict(zip(old, ln.split("\t")))
                mine = d.get("source") == source and _index_row_tool(d) == _index_header_tool(header)
                if mine or d.get("file") in new_names:
                    continue
                kept.append(d)
            cols = cols + foreign
    with open(index_path, "w", encoding="utf-8") as f:
        f.write("\t".join(cols) + "\n")
        for d in kept:
            f.write("\t".join(d.get(c, "") for c in cols) + "\n")
        for r in rows:
            d = dict(zip(header, [str(x) for x in r]))
            f.write("\t".join(d.get(c, "") for c in cols) + "\n")
    return len(kept)


def _index_header_tool(header):
    return "chop" if "output_len_s" in header else "scene"


def _index_row_tool(d):
    return "chop" if d.get("output_len_s") else "scene"


def drop_index_rows(index_path, names):
    """Remove the rows of the given clip file names from a clip index. Returns rows removed."""
    if not os.path.isfile(index_path):
        return 0
    with open(index_path, encoding="utf-8") as f:
        lines = [ln.rstrip("\r\n") for ln in f]
    if not lines or "file" not in lines[0].split("\t"):
        return 0
    k = lines[0].split("\t").index("file")
    names = set(names)
    out = [lines[0]]
    gone = 0
    for ln in lines[1:]:
        p = ln.split("\t")
        if len(p) > k and p[k] in names:
            gone += 1
        elif ln:
            out.append(ln)
    if gone:
        with open(index_path, "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
    return gone


def mmss(x):
    x = int(x)
    return "%02d%02d" % (x // 60, x % 60)


def grab_frame(video, t, out_jpg, width=640, quality=4):
    """Save one frame at second t as a JPEG scaled to `width`. Returns True on success."""
    cmd = ffmpeg_base() + ["-y", "-ss", "%.2f" % max(0.0, t), "-i", video,
                           "-frames:v", "1", "-update", "1",
                           "-vf", "scale=%d:-2" % width, "-q:v", str(quality), out_jpg]
    r = run(cmd, capture_output=True, text=True)
    return r.returncode == 0 and os.path.exists(out_jpg)


def load_font(size):
    """A readable TrueType font if one is installed, else Pillow's built-in font."""
    from PIL import ImageFont
    candidates = [
        "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()
