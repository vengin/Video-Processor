"""Harness smoke test: a run converts the source videos with the fake ffmpeg."""
from conftest import read_output


def test_converts_videos(make_app):
  env = make_app()
  env.video("a.mp4", duration=4)
  env.video("sub/b.mkv", duration=6)
  env.run()
  for rel in ("a.mp4", "sub/b.mkv"):
    doc = read_output(env.dst / rel)
    assert doc["complete"] and doc["tempo"] == 2.0
  assert "2 Files Total: 2 Processed" in env.status()


def test_tempo_one_has_no_tempo_filters(make_app):
  env = make_app({"tempo": 1.0})
  env.video("a.mp4")
  env.run()
  doc = read_output(env.dst / "a.mp4")
  assert doc["complete"] and "atempo" not in " ".join(doc["args"])
