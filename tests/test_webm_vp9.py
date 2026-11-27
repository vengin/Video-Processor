"""WebM holds only VP8/VP9/AV1 video: the H.264 presets (Preset2, Preset3) encode .webm outputs
with VP9 (same quality settings, rescaled); other containers keep H.264."""
import pytest

import video_processor as vp
from test_atempo_chain import command


def value(cmd, option):
  return cmd[cmd.index(option) + 1] if option in cmd else None


@pytest.mark.parametrize("tempo", [1.0, 1.5])
def test_preset2_webm_uses_vp9(env, tempo):
  env.app.preset.set("Preset2: Fast")
  env.app.tempo.set(tempo)
  cmd = command(env.app, "in.webm", "out.webm")
  assert value(cmd, "-c:v") == "libvpx-vp9" and "libx264" not in cmd
  assert value(cmd, "-crf") == "33"  # x264 25
  assert value(cmd, "-b:v") == "0" and value(cmd, "-deadline") == "good"
  assert value(cmd, "-cpu-used") == "4"  # x264 "fast"
  assert "-preset" not in cmd and "-tune" not in cmd  # x264-only options
  assert value(cmd, "-c:a") == "libopus"
  assert cmd.index("-c:v") < cmd.index("out.webm")


@pytest.mark.parametrize("crf, vp9_crf", [(10, 14), (23, 31), (28, 37), (51, 63)])
def test_preset3_webm_crf_preset_and_tune(env, crf, vp9_crf):
  app = env.app
  app.preset.set("Preset3: Custom")
  app.crf.set(crf)
  app.custom_preset.set("slow")
  app.tune_enabled.set(True)
  cmd = command(app, "in.webm", "out.webm")
  assert value(cmd, "-c:v") == "libvpx-vp9"
  assert value(cmd, "-crf") == str(vp9_crf)
  assert value(cmd, "-cpu-used") == "2"
  assert "-tune" not in cmd and "-preset" not in cmd


@pytest.mark.parametrize("ext", [".mp4", ".mkv"])
def test_other_containers_keep_h264(env, ext):
  env.app.preset.set("Preset2: Fast")
  cmd = command(env.app, "in" + ext, "out" + ext)
  assert value(cmd, "-c:v") == "libx264" and value(cmd, "-crf") == "25" and value(cmd, "-preset") == "fast"


def test_preset1_webm_keeps_av1(env):
  env.app.preset.set("Preset1: Slow")
  cmd = command(env.app, "in.webm", "out.webm")
  assert value(cmd, "-c:v") == "libaom-av1" and "-deadline" not in cmd


def test_webm_rescaled_subtitles_are_webvtt(make_app):
  env = make_app({"preset": "Preset2: Fast", "tempo": 1.5})
  env.video("a.webm", subs=[{"codec": "webvtt", "content": "1\n00:00:02,000 --> 00:00:04,000\nhi\n"}])
  env.run()
  from conftest import read_output
  cmd = read_output(env.dst / "a.webm")["args"]
  assert value(cmd, "-c:s") == "webvtt" and value(cmd, "-c:v") == "libvpx-vp9"
