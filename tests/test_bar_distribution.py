"""Each progress bar shows its own file: quick files (skipped/errored) are not all taken by one worker."""
import pytest


def bar_texts(app):
  return [bar.filename_var.get() for bar in app.progress_bars]


@pytest.mark.parametrize("attempt", range(3))  # Must not depend on thread timing
def test_skipped_and_errored_files_fill_all_bars(make_app, attempt):
  env = make_app({"n_threads": 16, "overwrite_option": "Skip existing files"})
  for name in ("a.mp4", "a1.mp4", "b.mp4", "c.mp4"):
    env.video(name)
    (env.dst / name).write_text("existing output")  # -> skipped
  env.video("a2.mp4", probe_fail=True)  # -> error (no metadata)
  env.run()
  assert "5 Files Total: 0 Processed, 4 Skipped, 1 Errors" in env.status()
  # Files are queued in name order: a.mp4, a1.mp4, a2.mp4, b.mp4, c.mp4
  assert bar_texts(env.app) == ["a.mp4", "a1.mp4", "a2.mp4", "b.mp4", "c.mp4"]
  assert all(bar.progress_var.get() == 100 for bar in env.app.progress_bars)


def test_more_files_than_threads_all_processed(make_app):
  env = make_app({"n_threads": 2, "overwrite_option": "Skip existing files"})
  names = [f"f{i}.mp4" for i in range(7)]
  for name in names[:4]:
    env.video(name)
    (env.dst / name).write_text("existing output")
  for name in names[4:]:
    env.video(name)
  env.run()
  assert "7 Files Total: 3 Processed, 4 Skipped" in env.status()
  assert bar_texts(env.app)[0] != "" and bar_texts(env.app)[1] != ""
  assert env.app.queue.unfinished_tasks == 0  # task_done() exactly once per queued file
