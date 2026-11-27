"""get_metadata_info() always returns (duration, height, fps, success, chapters): the scan unpacks 5 values."""


def test_missing_ffprobe_returns_four_values(env, tmp_path):
  lonely = tmp_path / "no_ffprobe_here" / "ffmpeg.exe"  # Never created or launched
  assert env.app.get_metadata_info(str(lonely), str(tmp_path / "a.mp4")) == (None, None, None, False, [])


def test_ffprobe_failure_returns_four_values(env):
  src = env.video("bad.mp4", probe_fail=True)
  assert env.app.get_metadata_info(env.fake_ffmpeg, str(src)) == (None, None, None, False, [])
