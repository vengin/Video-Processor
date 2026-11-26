"""Tk is touched only from the main thread: worker threads post plain-data events to a queue that
a main-thread pump (after()) drains, so no widget, variable or after() call comes from a worker
(Tkinter is not thread-safe: random freezes, 'main thread is not in main loop', TclErrors)."""
import threading

# Reads of the settings' Tk variables (removed by the settings snapshot)
VAR_READS = {"globalgetvar", "getvar", "getboolean", "getdouble", "getint"}


class ThreadCheckingTk:
  """Forwards everything to the real tkapp object; records accesses made from non-main threads."""
  def __init__(self, real):
    object.__setattr__(self, "_real", real)
    object.__setattr__(self, "calls", [])

  def __getattr__(self, name):
    if threading.current_thread() is not threading.main_thread():
      self.calls.append((name, threading.current_thread().name))
    return getattr(self._real, name)


def make_checked_app(make_app, config=None):
  proxies = []

  def install(root):
    proxies.append(ThreadCheckingTk(root.tk))
    root.tk = proxies[0]

  env = make_app(config, before_app=install)
  return env, proxies[0]


def worker_tk_calls(proxy):
  return sorted({c for c in proxy.calls if c[0] not in VAR_READS})


def test_workers_never_touch_tk(make_app):
  env, proxy = make_checked_app(make_app, {"n_threads": 3})
  env.video("a_ok.mp4")
  env.video("b_exists.mp4")
  (env.dst / "b_exists.mp4").write_text("existing", encoding="utf-8")
  env.video("c_probe.mp4", probe_fail=True)
  env.video("d_fail.mp4", exit_code=1)
  env.video("e_ok.mp4", steps=6, step_delay=0.05)
  env.video("f_ok.mp4", steps=6, step_delay=0.05)

  env.run()

  app = env.app
  status = env.status()
  assert worker_tk_calls(proxy) == []
  assert "6 Files Total: 3 Processed, 1 Skipped, 2 Errors" in status, status
  assert app.total_progress.filename_var.get() == "100%  6/6"
  assert app.total_progress.progress_var.get() == 100
  # Status messages posted from worker threads still reach the status text
  assert "Processing: a_ok.mp4 | Done" in status, status
  assert "Error processing d_fail.mp4: ffmpeg exited with code 1" in status, status
  assert "Could not get media file metadata" in status, status
  assert all(bar.progress_var.get() == 100 for bar in app.progress_bars)


def test_second_run_uses_pump_again(make_app):
  env, proxy = make_checked_app(make_app)
  env.video("a.mp4")
  env.video("b.mp4")
  env.run()
  for name in ("a.mp4", "b.mp4"):
    (env.dst / name).unlink()

  env.run()

  assert worker_tk_calls(proxy) == []
  assert "2 Files Total: 2 Processed" in env.status(), env.status()
  assert env.app.total_progress.filename_var.get() == "100%  2/2"


def test_pause_and_cancel_flags_are_not_tk_state(make_app):
  env, proxy = make_checked_app(make_app, {"n_threads": 1})
  env.video("a.mp4", steps=2, hang=20)
  env.video("b.mp4")
  app = env.app
  part = env.dst / "a.part.mp4"
  actions = []

  def drive():
    if not (app.progress_bar_to_pid and part.exists()):
      env.root.after(50, drive)
      return
    bar = app.progress_bars[0]
    if not actions:
      app.toggle_pause(bar)  # Right-click: pause
      actions.append("paused" if bar.paused.get() else "pause failed")
      env.root.after(200, drive)
    else:
      app.confirm_and_kill_process(bar)  # Double-click, answered "Yes"

  env.root.after(100, drive)
  env.run(timeout=20)

  assert actions == ["paused"]
  assert worker_tk_calls(proxy) == []
  status = env.status()
  assert "2 Files Total: 1 Processed, 1 Cancelled" in status, status
  assert sorted(p.name for p in env.dst.iterdir()) == ["a_cancelled.mp4", "b.mp4"]
