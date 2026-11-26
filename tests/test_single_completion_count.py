"""Every file is counted exactly once per run (processed, skipped, error or cancelled), counters
start from zero on every run, and the overall progress counts every finished file."""


def test_errors_do_not_leak_into_the_next_run(make_app):
  env = make_app({"n_threads": 1})
  env.video("a.mp4")
  env.video("b.mp4", exit_code=1)
  env.run()
  assert "2 Files Total: 1 Processed, 1 Errors" in env.status()
  env.run()  # Skip: a.mp4 exists now, b.mp4 fails again
  assert "2 Files Total: 0 Processed, 1 Skipped, 1 Errors" in env.status(), env.status()


def test_cancelled_count_does_not_leak_into_the_next_run(make_app):
  env = make_app({"n_threads": 1})
  env.video("a.mp4")
  env.app.cancelled_files = 1  # Left over from an earlier run with a cancelled file
  env.run()
  assert "Cancelled" not in env.status(), env.status()


def test_overall_progress_counts_failed_files(make_app):
  env = make_app({"n_threads": 1})
  env.video("a.mp4")
  env.video("b.mp4", exit_code=1)
  env.video("c.mp4", probe_fail=True)
  env.run()
  assert "3 Files Total: 1 Processed, 2 Errors" in env.status(), env.status()
  assert "100%  3/3" in env.app.total_progress.filename_var.get()
