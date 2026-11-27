"""" | Done" / " | Error" / " | Paused" are appended to the file's own status line, also when it
reads "Overwriting: ..." or "Renaming: ... to ..." (not only "Processing: ...")."""
import pytest

import video_processor as vp


def status_lines(env):
  return [line for line in env.status().splitlines() if line.strip()]


@pytest.mark.parametrize("option, line", [
  ("Overwrite existing files", "Overwriting: a.mp4 | Done"),
  ("Rename existing files", "Renaming: a.mp4 to a(1).mp4 | Done"),
  ("Skip existing files", "Processing: b.mp4 | Done"),
])
def test_done_on_the_files_line(make_app, option, line):
  env = make_app({"overwrite_option": option})
  env.video("a.mp4")
  env.video("b.mp4")
  (env.dst / "a.mp4").write_text("existing output")
  env.run()
  assert line in status_lines(env), env.status()


def test_error_on_the_overwriting_line(make_app):
  env = make_app({"overwrite_option": "Overwrite existing files"})
  env.video("a.mp4", exit_code=1)
  (env.dst / "a.mp4").write_text("existing output")
  env.run()
  assert "Overwriting: a.mp4 | Error" in status_lines(env), env.status()


def test_paused_on_the_overwriting_line(make_app, monkeypatch):
  env = make_app({"overwrite_option": "Overwrite existing files"})
  app = env.app

  class FakeProcess:  # psutil.Process stand-in: no real process is suspended
    def __init__(self, pid):
      pass
    def suspend(self):
      pass
    def resume(self):
      pass
  env.video("first.mp4")
  env.run()  # Creates the progress bars
  monkeypatch.setattr(vp.psutil, "Process", FakeProcess)
  app.file_info = {"a.mp4": {"msg": "Overwriting: a.mp4"}}
  app.update_status("Overwriting: a.mp4")
  bar = app.progress_bars[0]
  bar.relative_path = "a.mp4"
  bar.filename_var.set("a.mp4")
  app.progress_bar_to_pid[bar] = 1234
  app.toggle_pause(bar)
  assert "Overwriting: a.mp4 | Paused" in status_lines(env)
  app.toggle_pause(bar)
  assert "Overwriting: a.mp4" in status_lines(env) and "| Paused" not in env.status()
