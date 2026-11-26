"""ffmpeg/ffprobe I/O: output is decoded as UTF-8 with replacement (never with the Windows code
page, never failing), and stdin is detached (DEVNULL, plus -nostdin for ffmpeg)."""
import subprocess

import video_processor as vp
from conftest import read_output

# Invalid in UTF-8 and undefined in cp1252 (0x81, 0x8d, 0x8f, 0x90, 0x9d)
BAD_BYTES = "818d8f909dff"
SUB = "1\n00:00:02,000 --> 00:00:04,000\nhi\n"


def test_non_ascii_subtitle_title_is_kept(make_app):
  env = make_app({"tempo": 2.0})
  env.video("a.mkv", subs=[{"codec": "subrip", "language": "rus", "title": "Русский", "content": SUB}])
  env.run()
  assert "1 Files Total: 1 Processed" in env.status(), env.status()
  assert "title=Русский" in read_output(env.dst / "a.mkv")["args"]


def test_undecodable_ffmpeg_output_does_not_stop_progress(make_app):
  env = make_app({"n_threads": 1})
  env.video("a.mp4", duration=4.0, stderr_hex=BAD_BYTES, stdout_hex=BAD_BYTES)
  env.run()
  assert "1 Files Total: 1 Processed" in env.status(), env.status()
  assert read_output(env.dst / "a.mp4")["complete"]


def test_undecodable_probe_error_is_reported_as_file_error(make_app):
  env = make_app({"n_threads": 1})
  env.video("a.mp4", probe_fail=True, stderr_hex=BAD_BYTES)
  env.video("b.mp4")
  env.run()
  assert "2 Files Total: 1 Processed, 1 Errors" in env.status(), env.status()


def test_undecodable_extraction_error_does_not_fail_the_file(make_app):
  env = make_app({"tempo": 2.0})
  env.video("a.mkv", extract_fail=True, stderr_hex=BAD_BYTES, subs=[{"codec": "subrip", "content": SUB}])
  env.run()
  assert "1 Files Total: 1 Processed" in env.status(), env.status()


def test_ffmpeg_and_ffprobe_stdin_detached(make_app, monkeypatch):
  env = make_app({"n_threads": 1, "tempo": 2.0})
  env.video("a.mkv", subs=[{"codec": "subrip", "content": SUB}])
  calls = []
  real_popen, real_run = subprocess.Popen, subprocess.run

  def popen_spy(*args, **kwargs):
    calls.append(("Popen", args, kwargs))
    return real_popen(*args, **kwargs)

  def run_spy(*args, **kwargs):
    calls.append(("run", args, kwargs))
    return real_run(*args, **kwargs)

  monkeypatch.setattr(vp.subprocess, "Popen", popen_spy)
  monkeypatch.setattr(vp.subprocess, "run", run_spy)

  env.run()

  assert "1 Files Total: 1 Processed" in env.status(), env.status()
  runs = [c for c in calls if c[0] == "run"]
  assert len(runs) == 3, runs  # metadata probe, subtitle probe, subtitle extraction
  ffmpegs = [c for c in calls if c[0] == "Popen" and "-progress" in c[1][0]]  # Not run()'s own Popen
  assert len(ffmpegs) == 1, ffmpegs
  for kind, args, kwargs in runs + ffmpegs:
    assert kwargs.get("stdin") == subprocess.DEVNULL, (kind, kwargs)
    if kwargs.get("text") or kwargs.get("encoding"):
      assert kwargs.get("encoding") == "utf-8" and kwargs.get("errors") == "replace", (kind, kwargs)
  for kind, args, kwargs in calls:
    if "ffmpeg" in str(args[0][0]).lower():
      assert "-nostdin" in args[0], args[0]
