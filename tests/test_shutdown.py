"""Closing the window mid-run is reliable: every ffmpeg started by the app is terminated (also one
started concurrently with on_closing()), and on_closing() waits a bounded time for the workers to finish
their cleanup, so no temporary/partial outputs remain."""
import os
import subprocess
import threading
import time

import video_processor as tempo


def dst_files(env):
  return sorted(os.path.relpath(os.path.join(r, f), env.dst).replace(os.sep, "/")
                for r, _, files in os.walk(env.dst) for f in files)


def is_ffmpeg(args):
  return os.path.basename(str(args[0])).lower() == "ffmpeg.exe"


def install_popen_spy(monkeypatch, on_ffmpeg=None):
  """Replaces subprocess.Popen (as used by tempo) with a recording subclass."""
  started = []

  class SpyPopen(subprocess.Popen):
    def __init__(self, args, *a, **kw):
      super().__init__(args, *a, **kw)
      started.append(self)
      if on_ffmpeg is not None and is_ffmpeg(args):
        on_ffmpeg(self)

  monkeypatch.setattr(tempo.subprocess, "Popen", SpyPopen)
  return started


def kill_leftovers(started):
  for p in started:
    if p.poll() is None:
      p.kill()
      p.wait(5)


def test_closing_mid_run_kills_ffmpeg_and_waits_for_workers(make_app, monkeypatch):
  env = make_app({"n_threads": 2})
  for name in ("a.mp4", "b.mp4", "c.mp4", "d.mp4"):
    env.video(name, steps=1, hang=30)
  app = env.app
  started = install_popen_spy(monkeypatch)
  state = {"closed": False, "close_time": None, "deadline": time.monotonic() + 20}

  def close_when_running():
    with app.processes_lock:
      running = len(app.active_processes) == 2
    if running and len(dst_files(env)) == 2:  # Both ffmpeg processes wrote their temp output
      t0 = time.monotonic()
      app.on_closing()  # Destroys the root: mainloop() returns
      state["close_time"] = time.monotonic() - t0
      state["closed"] = True
      return
    if time.monotonic() > state["deadline"]:
      env.root.quit()
      return
    env.root.after(20, close_when_running)

  try:
    env.root.after(0, app.start_processing)
    env.root.after(20, close_when_running)
    env.root.mainloop()

    # Checked right after on_closing() returned (the interpreter could exit now)
    assert state["closed"], env.status()
    ffmpegs = [p for p in started if is_ffmpeg(p.args)]
    assert len(ffmpegs) == 2, [p.args for p in started]
    assert all(p.poll() is not None for p in started), [p.args for p in started if p.poll() is None]
    alive = [t.name for t in app.threads if t.is_alive()]
    assert alive == [], alive
    assert dst_files(env) == []
    assert state["close_time"] < 8, state["close_time"]
  finally:
    kill_leftovers(started)


def test_process_started_during_shutdown_is_terminated(make_app, monkeypatch):
  """Race: the worker's Popen returns after on_closing() already ran kill_active_processes()."""
  env = make_app()
  env.video("a.mp4", steps=1, hang=30)
  app = env.app
  fired = []

  def shutdown_now(process):
    if not fired:
      fired.append(process)
      app._shutdown_event.set()  # As on_closing() does, right before the process is registered
      app.kill_active_processes()

  started = install_popen_spy(monkeypatch, on_ffmpeg=shutdown_now)
  deadline = time.monotonic() + 10

  def wait_for_workers():
    threads = getattr(app, "threads", [])
    if (fired and threads and not any(t.is_alive() for t in threads)) or time.monotonic() > deadline:
      env.root.quit()
      return
    env.root.after(20, wait_for_workers)

  try:
    env.root.after(0, app.start_processing)
    env.root.after(20, wait_for_workers)
    env.root.mainloop()

    assert fired, env.status()
    assert fired[0].poll() is not None, "ffmpeg started during shutdown is still running"
    assert not any(t.is_alive() for t in app.threads)
    assert dst_files(env) == []
  finally:
    kill_leftovers(started)
