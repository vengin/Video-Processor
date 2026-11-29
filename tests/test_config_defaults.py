"""load_config(): defaults on first run; every config key is parsed on its own, with its own fallback.

A missing or invalid key keeps its default (invalid values are logged) without stopping the
remaining keys from loading.
"""
import logging

import pytest
import tkinter as tk

import video_processor as vp
from conftest import read_output

DEFAULTS = {
  "ffmpeg_path": vp.DFLT_FFMPEG_PATH, "tempo": vp.DFLT_TEMPO, "src_dir": vp.DFLT_SRC_DIR,
  "dst_dir": vp.DFLT_DST_DIR, "n_threads": vp.DFLT_N_THREADS, "overwrite_option": vp.DFLT_OVERWRITE_OPTION,
  "preset": vp.DFLT_PRESET, "crf": str(vp.DFLT_CRF), "vf_scale": str(vp.DFLT_VF_SCALE),
  "audio_bitrate": vp.DFLT_AUDIO_BITRATE, "custom_preset": vp.DFLT_CUSTOM_PRESET,
  "tune_enabled": vp.DFLT_TUNE_ENABLED, "custom_tune": vp.DFLT_CUSTOM_TUNE,
  "preserve_timestamps": vp.DFLT_PRESERVE_TIMESTAMPS, "fixed_height_enabled": vp.DFLT_FIXED_HEIGHT_ENABLED,
  "fixed_height_val": str(vp.DFLT_FIXED_HEIGHT_VAL), "fps_enabled": vp.DFLT_FPS_ENABLED,
  "fps_val": str(vp.DFLT_FPS_VAL), "adjust_fps_enabled": vp.DFLT_ADJUST_FPS_ENABLED,
}

# Valid non-default values (on top of the default test config, which supplies ffmpeg/src/dst paths)
CUSTOM = dict(
  tempo=1.25, n_threads=3, overwrite_option="Rename existing files", preset="Preset3: Custom",
  crf=30, vf_scale=0.75, audio_bitrate="96k", custom_preset="slow", tune_enabled="true",
  custom_tune="animation", preserve_timestamps="False", fixed_height_enabled="true",
  fixed_height_val=480, fps_enabled="true", fps_val=30, adjust_fps_enabled="true",
)
CUSTOM_PARSED = dict(
  tempo=1.25, n_threads=3, overwrite_option="Rename existing files", preset="Preset3: Custom",
  crf="30", vf_scale="0.75", audio_bitrate="96k", custom_preset="slow", tune_enabled=True,
  custom_tune="animation", preserve_timestamps=False, fixed_height_enabled=True,
  fixed_height_val="480", fps_enabled=True, fps_val="30", adjust_fps_enabled=True,
)

INVALID_VALUES = [
  ("tempo", "abc"), ("tempo", "0.05"), ("tempo", "2.5"), ("n_threads", "x"), ("n_threads", "0"),
  ("n_threads", "99"), ("overwrite_option", "Sometimes"), ("preset", "Preset9"), ("crf", "5"),
  ("crf", "x"), ("vf_scale", "3"), ("audio_bitrate", "64"), ("custom_preset", "warp"),
  ("custom_tune", "x"), ("fixed_height_val", "1"), ("fps_val", "0"), ("fps_val", "x"),
  ("tune_enabled", "maybe"), ("preserve_timestamps", "maybe"), ("fixed_height_enabled", "maybe"),
  ("fps_enabled", "maybe"), ("adjust_fps_enabled", "maybe"),
]


def settings(app):
  """Current values of all configurable Tk variables (keyed like the config file)."""
  return {
    "ffmpeg_path": app.ffmpeg_path.get(), "tempo": app.tempo.get(), "src_dir": app.src_dir.get(),
    "dst_dir": app.dst_dir.get(), "n_threads": app.n_threads.get(),
    "overwrite_option": app.overwrite_options.get(), "preset": app.preset.get(), "crf": app.crf.get(),
    "vf_scale": app.vf_scale.get(), "audio_bitrate": app.audio_bitrate.get(),
    "custom_preset": app.custom_preset.get(), "tune_enabled": app.tune_enabled.get(),
    "custom_tune": app.custom_tune.get(), "preserve_timestamps": app.preserve_timestamps.get(),
    "fixed_height_enabled": app.fixed_height_enabled.get(), "fixed_height_val": app.fixed_height_val.get(),
    "fps_enabled": app.fps_enabled.get(), "fps_val": app.fps_val.get(),
    "adjust_fps_enabled": app.adjust_fps_enabled.get(),
  }


def expected(env, **changes):
  values = dict(ffmpeg_path=env.fake_ffmpeg, src_dir=str(env.src), dst_dir=str(env.dst), **CUSTOM_PARSED)
  values.update(changes)
  return values


def types(values):
  return {k: type(v) for k, v in values.items()}


def test_first_run_initialises_every_setting_to_its_default(make_app):
  env = make_app(config=False)
  assert settings(env.app) == DEFAULTS
  assert types(settings(env.app)) == types(DEFAULTS)
  assert env.dialogs == []


def test_first_run_processes_files_once_folders_are_chosen(make_app):
  env = make_app(config=False)
  app = env.app
  app.ffmpeg_path.set(env.fake_ffmpeg)
  app.src_dir.set(str(env.src))
  app.dst_dir.set(str(env.dst))
  env.video("a.mp4", duration=9)

  env.run(timeout=15)

  assert read_output(env.dst / "a.mp4")["complete"]
  assert "1 Files Total: 1 Processed" in env.status()
  assert str(app.run_button["state"]) == tk.NORMAL


@pytest.mark.parametrize("key", list(DEFAULTS))
def test_missing_key_is_defaulted_and_other_keys_still_load(make_app, key):
  env = make_app({**CUSTOM, key: None})
  assert settings(env.app) == expected(env, **{key: DEFAULTS[key]})
  assert env.dialogs == []


@pytest.mark.parametrize("key, value", INVALID_VALUES)
def test_invalid_value_falls_back_to_default_and_other_keys_still_load(make_app, key, value, caplog):
  with caplog.at_level(logging.WARNING):
    env = make_app({**CUSTOM, key: value})
  assert settings(env.app) == expected(env, **{key: DEFAULTS[key]})
  assert types(settings(env.app)) == types(DEFAULTS)
  assert any(f"{key} = {value}" in r.getMessage() for r in caplog.records), caplog.text


def test_save_config_round_trips_all_settings(make_app):
  env = make_app(CUSTOM)
  before = settings(env.app)
  assert before == expected(env)
  env.app.on_closing()

  restarted = make_app(config=False)  # Reads the file saved above
  assert settings(restarted.app) == before


def append_to_config(text):
  """before_app for make_app: adds raw lines to the test config, as a git merge or a hand edit can."""
  def before(root):
    with open(vp.DFLT_CONFIG_FILE, "a") as f:
      f.write(text)
  return before


def test_a_key_given_twice_uses_its_last_value_and_is_saved_once(make_app):
  env = make_app(CUSTOM, before_app=append_to_config("n_threads = 4\n"))  # CUSTOM has n_threads = 3
  assert settings(env.app) == expected(env, n_threads=4)

  env.app.on_closing()  # The saved file has the key once
  assert [line.split("=")[0].strip() for line in env.cfg_path.read_text().splitlines()].count("n_threads") == 1
  restarted = make_app(config=False)
  assert settings(restarted.app) == expected(env, n_threads=4)


def test_unreadable_lines_are_ignored_and_logged_and_the_rest_loads(make_app, caplog):
  # Git conflict markers, as left in the file by a merge (e.g. git stash pop) that could not combine changes
  markers = "<<<<<<< Updated upstream\nn_threads = 4\n=======\nn_threads = 5\n>>>>>>> Stashed changes\n"
  with caplog.at_level(logging.WARNING):
    env = make_app(CUSTOM, before_app=append_to_config(markers))

  assert settings(env.app) == expected(env, n_threads=5)
  logged = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
  assert [m for m in logged if "<<<<<<< Updated upstream" in m and ">>>>>>> Stashed changes" in m], logged

  env.app.on_closing()  # Saves a clean file: it reads back without a warning
  caplog.clear()
  with caplog.at_level(logging.WARNING):
    restarted = make_app(config=False)
  assert settings(restarted.app) == expected(env, n_threads=5)
  assert not [r for r in caplog.records if r.levelno >= logging.WARNING and "config" in r.getMessage().lower()]


def test_a_config_without_its_section_header_uses_defaults_and_is_logged(make_app, caplog):
  def write(root):
    with open(vp.DFLT_CONFIG_FILE, "w") as f:
      f.write("tempo = 1.25\n")
  with caplog.at_level(logging.WARNING):
    env = make_app(config=False, before_app=write)
  assert settings(env.app) == DEFAULTS
  assert any("tempo = 1.25" in r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING)


def test_first_run_saves_defaults_that_load_back_cleanly(make_app):
  env = make_app(config=False)
  env.app.on_closing()

  restarted = make_app(config=False)
  assert settings(restarted.app) == DEFAULTS


def test_start_processing_never_starts_zero_workers(env):
  env.app.n_threads.set(0)  # Not reachable from the GUI/config any more: safety net only
  env.video("a.mp4")

  state = env.run(timeout=10)

  assert read_output(env.dst / "a.mp4")["complete"]
  assert len(state["threads"]) == 1
  assert str(env.app.run_button["state"]) == tk.NORMAL
