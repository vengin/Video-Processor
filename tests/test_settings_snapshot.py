"""The settings are captured when a run starts: editing the fields during a run does not change
how the remaining files of that run are converted (and workers never read Tk variables)."""
from conftest import read_output


def arg(doc, flag):
  args = doc["args"]
  return args[args.index(flag) + 1]


def test_edits_during_run_do_not_affect_it(make_app, tmp_path):
  env = make_app({"n_threads": 1, "tempo": 2.0, "preset": "Preset2: Fast"})
  for name in ("a.mp4", "b.mp4", "c.mp4"):
    env.video(name, steps=4, step_delay=0.05)
  app = env.app
  other = tmp_path / "other"
  other.mkdir()

  def edit_when_running():
    if app.progress_bar_to_pid:
      app.tempo.set(1.5)
      app.preset.set("Preset3: Custom")
      app.crf.set("40")
      app.dst_dir.set(str(other))
      app.overwrite_options.set("Rename existing files")
    else:
      env.root.after(20, edit_when_running)

  env.root.after(0, edit_when_running)
  env.run()

  assert "3 Files Total: 3 Processed" in env.status(), env.status()
  assert list(other.iterdir()) == []
  for name in ("a.mp4", "b.mp4", "c.mp4"):
    doc = read_output(env.dst / name)
    assert doc["tempo"] == 2.0, (name, doc["filters"])
    assert arg(doc, "-crf") == "25", name  # Preset2


def test_invalid_crf_falls_back_to_default(make_app):
  env = make_app({"preset": "Preset3: Custom"})
  env.app.crf.set("abc")
  env.video("a.mp4")
  env.run()
  assert arg(read_output(env.dst / "a.mp4"), "-crf") == "23"
  assert env.app.crf.get() == "abc"  # The worker no longer writes Tk variables
