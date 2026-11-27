"""Chapter times are divided by the tempo (ffmpeg keeps the source chapter times when retiming)."""
import os
import tempfile

import pytest

import video_processor as vp
from conftest import read_output

CHAPTERS = [[0, 20, "One"], [20, 40, "Глава=2; #x"], [40, 60.5, None]]
SCALED_2X = (";FFMETADATA1\n"
             "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=10000\ntitle=One\n"
             "[CHAPTER]\nTIMEBASE=1/1000\nSTART=10000\nEND=20000\ntitle=Глава\\=2\\; \\#x\n"
             "[CHAPTER]\nTIMEBASE=1/1000\nSTART=20000\nEND=30250\n")
SRT = "1\n00:00:02,000 --> 00:00:04,000\nhi\n"


@pytest.fixture
def tmp_tempdir(tmp_path, monkeypatch):
  """Temporary chapter files (and subtitle dirs) go to an own directory, so leftovers can be checked."""
  d = tmp_path / "tmpdir"
  d.mkdir()
  monkeypatch.setattr(tempfile, "tempdir", str(d))
  return d


def opt(args, name):
  return args[args.index(name) + 1] if name in args else None


def inputs(args):
  return [args[i + 1] for i, a in enumerate(args) if a == "-i"]


def test_ffmeta_escape():
  assert vp.ffmeta_escape("a=b;c#d\\e\nf") == "a\\=b\\;c\\#d\\\\e\\\nf"
  assert vp.ffmeta_escape("Глава 1") == "Глава 1"


def test_write_scaled_chapters(tmp_tempdir):
  path = vp.write_scaled_chapters(vp.parse_chapters([
    {"start_time": "0.000000", "end_time": "20.000000", "tags": {"title": "One"}},
    {"start_time": "20.000000", "end_time": "60.500000"},
  ]), 2.0)
  try:
    assert os.path.dirname(path) == str(tmp_tempdir)
    with open(path, encoding="utf-8") as f:
      assert f.read() == (";FFMETADATA1\n"
                          "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=10000\ntitle=One\n"
                          "[CHAPTER]\nTIMEBASE=1/1000\nSTART=10000\nEND=30250\n")
  finally:
    os.remove(path)


def test_get_metadata_info_returns_chapters(env):
  f = env.video("a.mkv", duration=60.5, chapters=CHAPTERS)
  seconds, height, fps, ok, chapters = env.app.get_metadata_info(env.fake_ffmpeg, str(f))
  assert (seconds, height, ok) == (60, 720, True)
  assert chapters == [(0.0, 20.0, "One"), (20.0, 40.0, "Глава=2; #x"), (40.0, 60.5, None)]


@pytest.mark.parametrize("preset", vp.PRESETS)
def test_chapters_are_rescaled_to_the_tempo(make_app, tmp_tempdir, preset):
  env = make_app({"tempo": 2.0, "preset": preset})
  env.video("movie.mkv", duration=60.5, chapters=CHAPTERS)
  env.run()
  doc = read_output(env.dst / "movie.mkv")
  assert doc["complete"] and doc["ffmeta"] == SCALED_2X
  args = doc["args"]
  assert opt(args, "-map_metadata") == "0" and opt(args, "-map_chapters") == "1"
  assert len(inputs(args)) == 2 and inputs(args)[1].endswith(".ffmeta.txt")
  assert args.index("-map_chapters") < args.index(doc["output"])  # Output options precede the output
  assert list(tmp_tempdir.iterdir()) == []  # Chapters file (and subtitle dir) removed


def test_chapters_input_follows_the_subtitle_inputs(make_app, tmp_tempdir):
  env = make_app({"tempo": 2.0})
  src = env.video("movie.mkv", duration=60.5, chapters=CHAPTERS,
                  subs=[{"codec": "subrip", "content": SRT}, {"codec": "hdmv_pgs_subtitle"}])
  env.run()
  doc = read_output(env.dst / "movie.mkv")
  args = doc["args"]
  # 0: source, 1: rescaled text subtitle, 2: source again (image subtitles), 3: chapters
  assert inputs(args)[0] == inputs(args)[2] == str(src)
  assert inputs(args)[3].endswith(".ffmeta.txt") and opt(args, "-map_chapters") == "3"
  maps = [args[i + 1] for i, a in enumerate(args) if a == "-map"]
  assert "1:0" in maps and "2:s:1" in maps
  assert doc["ffmeta"] == SCALED_2X
  assert list(tmp_tempdir.iterdir()) == []


def test_tempo_one_keeps_the_source_chapters(make_app, tmp_tempdir):
  env = make_app({"tempo": 1.0})
  env.video("movie.mkv", duration=60, chapters=CHAPTERS)
  env.run()
  doc = read_output(env.dst / "movie.mkv")
  assert "ffmeta" not in doc and "-map_chapters" not in doc["args"]  # ffmpeg copies them unchanged
  assert list(tmp_tempdir.iterdir()) == []


def test_file_without_chapters_has_no_metadata_input(make_app, tmp_tempdir):
  env = make_app({"tempo": 2.0})
  env.video("a.mp4", duration=10)
  env.run()
  doc = read_output(env.dst / "a.mp4")
  assert "ffmeta" not in doc and doc["args"].count("-i") == 1
  assert list(tmp_tempdir.iterdir()) == []


def test_chapters_file_removed_when_ffmpeg_fails(make_app, tmp_tempdir):
  env = make_app({"tempo": 2.0})
  env.video("bad.mkv", duration=60, chapters=CHAPTERS, exit_code=1)
  env.video("good.mkv", duration=60, chapters=CHAPTERS)
  env.run()
  assert env.app.error_files == 1 and env.app.processed_files == 1
  assert list(tmp_tempdir.iterdir()) == []


def test_unreadable_chapters_do_not_fail_the_file(make_app, tmp_tempdir):
  env = make_app({"tempo": 2.0})
  env.video("a.mkv", duration=60, chapters=[["N/A", 10, "One"]])
  env.run()
  doc = read_output(env.dst / "a.mkv")
  assert doc["complete"] and "ffmeta" not in doc
  assert env.app.processed_files == 1
