"""Videos without an audio track convert too: every preset maps the audio as optional (0:a?)."""
import pytest

import video_processor as vp
from test_atempo_chain import command


@pytest.mark.parametrize("preset", vp.PRESETS)
@pytest.mark.parametrize("tempo", [1.0, 1.5])
def test_audio_map_is_optional(env, preset, tempo):
  env.app.preset.set(preset)
  env.app.tempo.set(tempo)
  cmd = command(env.app)
  maps = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-map"]
  assert "0:a?" in maps and "0:a" not in maps, maps
