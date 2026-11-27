"""With a tempo, subtitles must be retimed: text subtitles are rescaled as files; image subtitles
(PGS, DVD, ...) are copied from the source read again with timestamps scaled by 1/tempo (-itsscale),
in MKV outputs (other containers cannot hold them). Subtitles that are not kept are reported; the
source's unscaled subtitles (0:s?) are never copied with a tempo."""
import pytest

from conftest import read_output

SRT = "1\n00:00:02,000 --> 00:00:04,000\nhi\n"
PGS = {"codec": "hdmv_pgs_subtitle", "language": "eng"}


def args(env, rel):
  return read_output(env.dst / rel)["args"]


def maps(cmd):
  return [cmd[i + 1] for i, a in enumerate(cmd) if a == "-map"]


def inputs(cmd):
  return [cmd[i + 1] for i, a in enumerate(cmd) if a == "-i"]


def test_mkv_keeps_text_and_image_subtitles(make_app):
  env = make_app({"tempo": 2.0})
  src = env.video("a.mkv", subs=[{"codec": "subrip", "content": SRT}, PGS])
  env.run()
  cmd = args(env, "a.mkv")
  assert inputs(cmd)[0] == str(src) and inputs(cmd)[2] == str(src)  # Source read again for the image subs
  scaled = cmd.index("-itsscale")
  assert cmd[scaled + 1] == "0.5" and cmd[scaled + 2:scaled + 4] == ["-i", str(src)]
  assert [m for m in maps(cmd) if not m.startswith("0:")] == ["1:0", "2:s:1"]
  assert "0:s?" not in maps(cmd)
  assert cmd[cmd.index("-c:s") + 1] == "copy"
  assert "Note:" not in env.status()
  assert "1 Files Total: 1 Processed" in env.status()


def test_mkv_with_only_image_subtitles(make_app):
  env = make_app({"tempo": 1.5})
  src = env.video("a.mkv", subs=[PGS, {"codec": "dvd_subtitle"}])
  env.run()
  cmd = args(env, "a.mkv")
  assert inputs(cmd) == [str(src), str(src)]
  assert cmd[cmd.index("-itsscale") + 1] == f"{1 / 1.5:.10g}"
  assert [m for m in maps(cmd) if not m.startswith("0:")] == ["1:s:0", "1:s:1"]


def test_mp4_drops_image_subtitles_with_a_note(make_app):
  env = make_app({"tempo": 2.0})
  env.video("a.mp4", subs=[{"codec": "mov_text", "content": SRT}, PGS])
  env.run()
  cmd = args(env, "a.mp4")
  assert "-itsscale" not in cmd
  assert [m for m in maps(cmd) if not m.startswith("0:")] == ["1:0"]
  assert "Note: a.mp4: subtitles not kept (cannot be retimed for this output): #1 hdmv_pgs_subtitle (eng)" in env.status()
  assert "Processing: a.mp4 | Done" in env.status()


def test_failed_text_extraction_is_reported(make_app):
  env = make_app({"tempo": 2.0})
  env.video("a.mkv", subs=[{"codec": "subrip", "content": SRT}], extract_fail=True)
  env.run()
  assert "Note: a.mkv: subtitles not kept" in env.status() and "#0 subrip" in env.status()
  assert "0:s?" not in maps(args(env, "a.mkv"))


def test_no_unscaled_subtitle_copy_with_a_tempo(make_app):
  env = make_app({"tempo": 2.0})
  env.video("a.mkv")
  env.run()
  cmd = args(env, "a.mkv")
  assert "0:s?" not in maps(cmd) and "-itsscale" not in cmd


@pytest.mark.parametrize("ext", [".mkv", ".mp4"])
def test_tempo_one_copies_all_subtitles(make_app, ext):
  env = make_app({"tempo": 1.0})
  env.video("a" + ext, subs=[PGS])
  env.run()
  cmd = args(env, "a" + ext)
  assert "0:s?" in maps(cmd) and "-itsscale" not in cmd
