"""Source/destination folders are validated before scanning: an empty destination (which used to
write into the current working directory), a destination equal to the source (which overwrote the
originals) and a missing source are refused with an error dialog; a destination inside the
source tree is not scanned for inputs."""
import os
import time

import pytest

import video_processor as tempo
from conftest import read_output


def start_and_settle(env, timeout=15.0, settle=0.3):
  """Runs start_processing() inside mainloop() and returns once no worker thread is alive and
  processing either completed or never started. Unlike env.run() it tolerates runs that are
  refused by validation (and runs that unexpectedly do start, before the fix)."""
  root = env.root
  app = env.app
  state = {"error": None, "quiet_since": None}
  deadline = time.monotonic() + timeout

  def busy():
    return any(t.is_alive() for t in app.threads) or (app.threads and not app.processing_complete)

  def poll():
    now = time.monotonic()
    if busy():
      state["quiet_since"] = None
    elif state["quiet_since"] is None:
      state["quiet_since"] = now
    if (state["quiet_since"] is not None and now - state["quiet_since"] >= settle) or now > deadline:
      root.quit()
      return
    root.after(20, poll)

  def start():
    try:
      app.start_processing()
    except BaseException as e:
      state["error"] = e
      root.quit()
      return
    root.after(20, poll)

  root.after(0, start)
  root.mainloop()
  if state["error"] is not None:
    raise state["error"]


def errors(env):
  return [d for d in env.dialogs if d[0] == "showerror"]


def snapshot(folder):
  return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_empty_destination_is_refused(make_app, tmp_path, monkeypatch):
  env = make_app()
  env.video("a.mp4")
  env.video("sub/b.mp4")
  cwd = tmp_path / "cwd"
  cwd.mkdir()
  monkeypatch.chdir(cwd)
  env.app.dst_dir.set("")
  before = snapshot(env.src)

  start_and_settle(env)

  assert list(cwd.iterdir()) == []
  assert list(env.dst.iterdir()) == []
  assert snapshot(env.src) == before
  assert errors(env), env.dialogs
  assert env.app.threads == []


def test_blank_destination_is_refused(make_app, tmp_path, monkeypatch):
  env = make_app()
  env.video("a.mp4")
  cwd = tmp_path / "cwd"
  cwd.mkdir()
  monkeypatch.chdir(cwd)
  env.app.dst_dir.set("   ")

  start_and_settle(env)

  assert errors(env), env.dialogs
  assert env.app.threads == []
  assert list(cwd.iterdir()) == []


def same_dir_spellings(src):
  spellings = {
    "same": str(src),
    "case": str(src).upper() if os.path.normcase("A") == "a" else None,
    "trailing": str(src) + os.sep,
    "dotted": os.path.join(str(src), "sub", ".."),
  }
  try:
    spellings["relative"] = os.path.relpath(str(src), tempo.SCRIPT_DIR)
  except ValueError:  # different drive
    spellings["relative"] = None
  return spellings


@pytest.mark.parametrize("spelling", ["same", "case", "trailing", "dotted", "relative"])
def test_destination_equal_to_source_is_refused(make_app, spelling):
  env = make_app({"overwrite_option": "Overwrite existing files"})
  env.video("a.mp4")
  env.video("sub/b.mp4")
  (env.src / "sub").mkdir(exist_ok=True)
  dst = same_dir_spellings(env.src)[spelling]
  if dst is None:
    pytest.skip(f"spelling {spelling!r} not applicable on this system")
  env.app.dst_dir.set(dst)
  before = snapshot(env.src)

  start_and_settle(env)

  assert snapshot(env.src) == before
  assert errors(env), env.dialogs
  assert env.app.threads == []


@pytest.mark.parametrize("src_value", ["", "missing"])
def test_missing_source_is_refused(make_app, src_value):
  env = make_app()
  env.app.src_dir.set(str(env.src / "does_not_exist") if src_value == "missing" else "")

  start_and_settle(env)

  assert errors(env), env.dialogs
  assert env.app.threads == []
  assert list(env.dst.iterdir()) == []


def test_source_that_is_a_file_is_refused(make_app):
  env = make_app()
  f = env.video("a.mp4")
  env.app.src_dir.set(str(f))

  start_and_settle(env)

  assert errors(env), env.dialogs
  assert env.app.threads == []


def test_destination_inside_source_is_not_scanned(make_app):
  env = make_app()
  out = env.src / "out"
  env.app.dst_dir.set(str(out))
  env.video("a.mp4")
  env.video("sub/b.mp4")
  # Outputs of a previous run inside the source tree
  env.video("out/old.mp4")
  env.video("out/sub/older.mp4")

  env.run()

  assert not errors(env), env.dialogs
  assert sorted(env.app.file_info) == ["a.mp4", os.path.join("sub", "b.mp4")]
  assert read_output(out / "a.mp4")["complete"]
  assert read_output(out / "sub" / "b.mp4")["complete"]
  assert not (out / "out").exists()
  assert "2 Files Total: 2 Processed" in env.status(), env.status()


def test_output_equal_to_input_is_never_converted(make_app, monkeypatch):
  """Last line of defence: even if the folder checks were bypassed, ffmpeg never writes onto
  its own input; the file counts as an error."""
  env = make_app({"n_threads": 1, "overwrite_option": "Overwrite existing files"})
  a = env.video("a.mp4")
  env.video("b.mp4")
  original = env.app.resolve_dst_path

  def resolve_dst_path(dst_file_path, relative_path, *args):
    if relative_path == "a.mp4":
      return str(a), "Overwriting: a.mp4"  # output path resolves to the input file
    return original(dst_file_path, relative_path, *args)

  monkeypatch.setattr(env.app, "resolve_dst_path", resolve_dst_path)
  before = a.read_bytes()

  env.run()

  assert a.read_bytes() == before
  assert read_output(env.dst / "b.mp4")["complete"]
  assert "2 Files Total: 1 Processed, 1 Errors" in env.status(), env.status()
