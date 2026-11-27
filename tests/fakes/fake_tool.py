"""Fake ffmpeg / ffprobe used by the test-suite.

The test fixtures create placeholder ``ffmpeg.exe`` / ``ffprobe.exe`` files and redirect their
launches to ``python fake_tool.py <args>`` (see conftest._redirect_fake_tools). The tool to emulate
is chosen from the placeholder's file name (TEMPO_FAKE_EXE env var).

"Video" files used in tests are plain JSON documents describing how the fake tools must behave
for that file (see ``DEFAULT_SPEC``). A file that is not valid JSON makes ffprobe fail (like a
corrupt video file would).

The fake ffmpeg writes a JSON document to the output file::

    {"fake_ffmpeg": true, "args": [...], "inputs": [...], "tempo": 1.8, "filters": "...",
     "complete": true}

so tests can inspect exactly how ffmpeg was invoked. While "encoding", the output file holds a
partial (incomplete) document, so a killed / failed run leaves a recognisable partial file behind
(``"complete"`` is missing). Progress is written to stdout in ``-progress pipe:1`` format.

Subtitle extraction (``-map 0:s:N <out>`` without ``-progress``) writes ``subs[N]["content"]``.
"""
import json
import os
import re
import sys
import time

DEFAULT_SPEC = {
    "duration": 4.0,        # seconds reported by ffprobe
    "height": 720,          # video stream height reported by ffprobe
    "fps": "25/1",          # video stream r_frame_rate reported by ffprobe
    "subs": [],             # subtitle streams: {"codec", "language", "title", "default", "forced", "content"}
    "probe_fail": False,    # ffprobe exits with code 1
    "probe_duration": None, # raw string reported as duration (e.g. "N/A"); overrides "duration"
    "probe_delay": 0,       # seconds ffprobe sleeps before reporting (to test slow scans)
    "exit_code": 0,         # ffmpeg exit code
    "steps": 4,             # number of progress blocks ffmpeg prints
    "step_delay": 0.01,     # delay (seconds) between progress blocks
    "hang": 0,              # seconds to sleep after progress, before finishing (to test killing)
    "stderr_hex": None,     # raw bytes (hex) written to stderr before progress (e.g. invalid UTF-8)
    "stdout_hex": None,     # raw bytes (hex) written to stdout before progress
    "no_output": False,     # ffmpeg does not create the output file
    "extract_fail": False,  # subtitle extraction fails
    "chapters": [],         # [[start, end, title or null], ...] reported by ffprobe -show_chapters
}

# ffmpeg options that do NOT take a value. Every other "-xxx" option consumes the next argument.
FLAGS_WITHOUT_VALUE = {
    "-vn", "-sn", "-dn", "-an", "-y", "-n", "-hide_banner", "-stats", "-nostats", "-nostdin",
    "-show_streams", "-show_format", "-show_chapters",
}


def load_spec(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            spec = json.load(f)
        if not isinstance(spec, dict):
            return None
    except Exception:
        return None
    merged = dict(DEFAULT_SPEC)
    merged.update(spec)
    return merged


def parse_args(argv):
    """Returns (options dict(list of values), list of positional args)."""
    opts = {}
    positional = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("-") and len(a) > 1:
            if a in FLAGS_WITHOUT_VALUE or i + 1 >= len(argv):
                opts.setdefault(a, []).append(True)
                i += 1
            else:
                opts.setdefault(a, []).append(argv[i + 1])
                i += 2
        else:
            positional.append(a)
            i += 1
    return opts, positional


def write_err(text):
    sys.stderr.buffer.write(text.encode("utf-8"))  # Like ffmpeg: UTF-8, whatever the code page
    sys.stderr.buffer.flush()


def write_out(text):
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()


def write_raw_err(spec):
    """Writes the spec's raw stderr bytes (if any)."""
    if spec["stderr_hex"]:
        sys.stderr.buffer.write(bytes.fromhex(spec["stderr_hex"]) + b"\n")
        sys.stderr.buffer.flush()


def fmt_chapter_time(t):
    """ffprobe-style chapter time; strings (e.g. "N/A") are reported unchanged."""
    return t if isinstance(t, str) else f"{float(t):.6f}"


def ffprobe(argv):
    opts, positional = parse_args(argv)
    if not positional:
        write_err("fake ffprobe: no input\n")
        return 1
    src = positional[-1]
    spec = load_spec(src)
    if spec is None:
        write_err(f"{src}: Invalid data found when processing input\n")
        return 1
    if spec["probe_delay"]:
        time.sleep(float(spec["probe_delay"]))
    if spec["probe_fail"]:
        write_raw_err(spec)
        write_err(f"{src}: fake probe failure\n")
        return 1
    if "s" in opts.get("-select_streams", []):  # Subtitle stream listing
        streams = []
        for n, sub in enumerate(spec["subs"]):
            streams.append({
                "index": n + 2, "codec_name": sub.get("codec", "subrip"), "codec_type": "subtitle",
                "tags": {"language": sub.get("language", "und"), "title": sub.get("title", "")},
                "disposition": {"default": sub.get("default", 0), "forced": sub.get("forced", 0)},
            })
        write_out(json.dumps({"streams": streams}, ensure_ascii=False))
        return 0
    duration = spec["probe_duration"] if spec["probe_duration"] is not None else f"{float(spec['duration']):.6f}"
    result = {"format": {"duration": duration}, "streams": [
        {"codec_type": "video", "width": spec["height"] * 16 // 9, "height": spec["height"],
         "r_frame_rate": spec["fps"]},
        {"codec_type": "audio"},
    ]}
    if "-show_chapters" in opts:
        result["chapters"] = [
            {"id": i, "time_base": "1/1000", "start_time": fmt_chapter_time(c[0]), "end_time": fmt_chapter_time(c[1]),
             **({"tags": {"title": c[2]}} if c[2] is not None else {})}
            for i, c in enumerate(spec["chapters"])]
    write_out(json.dumps(result, ensure_ascii=False))
    return 0


def extract_subtitle(spec, sub_map, dst):
    n = int(sub_map.split(":")[-1])
    if spec["extract_fail"] or n >= len(spec["subs"]):
        write_raw_err(spec)
        write_err(f"fake ffmpeg: cannot extract subtitle stream {n}\n")
        return 1
    with open(dst, "w", encoding="utf-8") as f:
        f.write(spec["subs"][n].get("content", ""))
    return 0


def ffmpeg(argv):
    opts, positional = parse_args(argv)
    inputs = opts.get("-i") or []
    if not inputs or not positional:
        write_err("fake ffmpeg: missing input or output\n")
        return 1
    src = inputs[0]
    dst = positional[-1]
    spec = load_spec(src)
    if spec is None:
        write_err(f"{src}: Invalid data found when processing input\n")
        return 1

    maps = opts.get("-map", [])
    if "-progress" not in opts and any(re.fullmatch(r"0:s:\d+", m) for m in maps):
        return extract_subtitle(spec, next(m for m in maps if re.fullmatch(r"0:s:\d+", m)), dst)

    filters = ",".join(str(v) for k in ("-filter:a", "-af", "-filter_complex") for v in opts.get(k, []))
    tempo = 1.0
    for factor in re.findall(r"atempo=([0-9.eE+-]+)", filters):
        if not 0.5 <= float(factor) <= 100.0:  # like real ffmpeg: atempo accepts [0.5, 100]
            write_err(f"[Parsed_atempo_0] Value {factor} for parameter 'tempo' out of range [0.5 - 100]\n")
            return 1
        tempo *= float(factor)
    out_duration = float(spec["duration"]) / tempo if tempo else 0.0

    if spec["stderr_hex"]:
        sys.stderr.flush()
        sys.stderr.buffer.write(bytes.fromhex(spec["stderr_hex"]) + b"\n")
        sys.stderr.buffer.flush()
    if spec["stdout_hex"]:
        sys.stdout.flush()
        sys.stdout.buffer.write(bytes.fromhex(spec["stdout_hex"]) + b"\n")
        sys.stdout.buffer.flush()

    doc = {"fake_ffmpeg": True, "args": argv, "inputs": inputs, "output": dst,
           "tempo": tempo, "filters": filters}
    for extra in inputs[1:]:
        if extra.endswith(".ffmeta.txt"):  # FFMETADATA input (rescaled chapters): record its content
            with open(extra, "r", encoding="utf-8") as f:
                doc["ffmeta"] = f.read()
    out = None
    if not spec["no_output"]:
        out = open(dst, "w", encoding="utf-8")
        out.write(json.dumps(doc)[:-1])  # partial document (no closing brace)
        out.flush()

    steps = max(1, int(spec["steps"]))
    for i in range(1, steps + 1):
        us = int(out_duration * i / steps * 1_000_000)
        write_out(f"frame={i * 25}\nout_time_us={us}\nout_time_ms={us}\nprogress=continue\n")
        if out is not None:
            out.write(" ")
            out.flush()
        time.sleep(float(spec["step_delay"]))

    if spec["hang"]:
        time.sleep(float(spec["hang"]))

    code = int(spec["exit_code"])
    if out is not None:
        if code == 0:
            out.seek(0)
            out.truncate()
            doc["complete"] = True
            out.write(json.dumps(doc))
        out.close()
    write_out("progress=end\n")
    if code != 0:
        write_err(f"fake ffmpeg: conversion failed with code {code}\n")
    return code


def main():
    exe = os.environ.get("TEMPO_FAKE_EXE") or sys.argv[0]  # set by conftest._redirect_fake_tools
    tool = os.path.splitext(os.path.basename(exe))[0].lower()
    argv = sys.argv[1:]
    if tool == "ffprobe":
        return ffprobe(argv)
    return ffmpeg(argv)


if __name__ == "__main__":
    sys.exit(main())
