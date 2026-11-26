"""Tempo filter: ffmpeg's atempo accepts only factors in [0.5, 100], so tempos below 0.5 must be
expressed as a chain of atempo filters whose product is the tempo."""
import math
import re

import pytest

import video_processor as vp
from conftest import read_output

TEMPOS = [2.0, 1.8, 0.5, 0.3, 0.15]


def command(app, src="in.mp4", dst="out.mp4"):
  if hasattr(app, "snapshot_settings"):
    app.settings = app.snapshot_settings()  # Normally taken by start_processing()
  app.file_info = {}
  return app.generate_ffmpeg_command(src, dst)


def atempo_factors(cmd):
  audio_filters = [cmd[i + 1] for i, a in enumerate(cmd) if a in ("-af", "-filter:a")]
  assert len(audio_filters) == 1, cmd
  return re.findall(r"atempo=([^,]+)", audio_filters[0])


@pytest.mark.parametrize("preset", vp.PRESETS)
@pytest.mark.parametrize("tempo", TEMPOS)
def test_atempo_chain_factors_in_range_and_product_matches(env, tempo, preset):
  env.app.tempo.set(tempo)
  env.app.preset.set(preset)
  factors = atempo_factors(command(env.app))
  values = [float(f) for f in factors]
  assert all(0.5 <= v <= 2.0 for v in values), factors
  assert math.isclose(math.prod(values), tempo, rel_tol=1e-6), factors
  assert all(len(f) <= 12 for f in factors), factors  # no float noise like 0.6000000000000001


def test_tempo_0_3_chain_is_clean(env):
  env.app.tempo.set(0.3)
  assert atempo_factors(command(env.app)) == ["0.5", "0.6"]


@pytest.mark.parametrize("preset", vp.PRESETS)
def test_end_to_end_tempo_below_half(make_app, preset):
  env = make_app({"tempo": 0.25, "preset": preset})
  env.video("a.mp4", duration=4)
  env.run()
  doc = read_output(env.dst / "a.mp4")
  assert doc["complete"] and math.isclose(doc["tempo"], 0.25)
  assert "1 Files Total: 1 Processed" in env.status()
