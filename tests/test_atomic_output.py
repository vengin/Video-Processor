"""ffmpeg writes to '<name>.part<ext>'; only a successful conversion is renamed to the final name.
A failed conversion never leaves a partial file under the final name nor destroys an existing
output, and a cancelled conversion keeps its partial output as '<name>_cancelled<ext>'."""
from conftest import read_output


def files(folder):
  return sorted(p.name for p in folder.iterdir())


def test_success_leaves_only_the_final_file(make_app):
  env = make_app()
  env.video("a.mkv")
  env.run()
  assert files(env.dst) == ["a.mkv"]
  doc = read_output(env.dst / "a.mkv")
  assert doc["complete"] and doc["output"].endswith("a.part.mkv")  # Container extension kept


def test_failure_leaves_no_partial_file(make_app):
  env = make_app()
  env.video("a.mp4", exit_code=1)
  env.run()
  assert files(env.dst) == []


def test_failed_overwrite_keeps_the_existing_output(make_app):
  env = make_app({"overwrite_option": "Overwrite existing files"})
  (env.dst / "a.mp4").write_text("previous good output")
  env.video("a.mp4", exit_code=1)
  env.run()
  assert files(env.dst) == ["a.mp4"]
  assert (env.dst / "a.mp4").read_text() == "previous good output"


def test_final_name_appears_only_when_done(make_app):
  env = make_app({"n_threads": 1})
  env.video("a.mp4", steps=10, step_delay=0.05)
  seen = []
  original = env.app.monitor_progress

  def monitor(*args, **kwargs):
    seen.append(files(env.dst))
    return original(*args, **kwargs)

  env.app.monitor_progress = monitor
  env.run()
  assert seen == [["a.part.mp4"]] or seen == [[]], seen  # Never the final name while encoding
  assert files(env.dst) == ["a.mp4"]


def test_cancel_with_rename_keeps_the_older_output(make_app):
  env = make_app({"overwrite_option": "Rename existing files", "n_threads": 1})
  (env.dst / "a.mp4").write_text("older output")
  env.video("a.mp4", steps=2, hang=20)
  app = env.app

  def cancel_when_running():
    if app.progress_bar_to_pid and (env.dst / "a(1).part.mp4").exists():  # ffmpeg is writing
      app.confirm_and_kill_process(app.progress_bars[0])  # Double-click, answered "Yes"
    else:
      env.root.after(50, cancel_when_running)

  env.root.after(100, cancel_when_running)
  env.run(timeout=20)
  assert (env.dst / "a.mp4").read_text() == "older output"
  assert files(env.dst) == ["a(1)_cancelled.mp4", "a.mp4"]
  assert "Cancelled" in env.status()
