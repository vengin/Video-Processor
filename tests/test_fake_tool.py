"""The fake ffprobe answers the app's subtitle-stream query (no subtitles unless the spec has some)."""
import json

from conftest import read_output


def test_subtitle_probe_reports_spec_streams(env):
  plain = env.video("plain.mp4")
  subbed = env.video("subbed.mkv", subs=[{"codec": "subrip", "language": "eng", "content": ""}])
  ffprobe = str(env.fake_ffmpeg).replace("ffmpeg.exe", "ffprobe.exe")
  assert env.app.probe_subtitle_streams(str(plain), ffprobe) == []
  streams = env.app.probe_subtitle_streams(str(subbed), ffprobe)
  assert [(s["codec"], s["language"]) for s in streams] == [("subrip", "eng")]
