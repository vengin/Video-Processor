"""The window is resizable: the folder fields, progress bars and status box follow its size.

Its size is not saved: the window fits its contents, so it grows to show every progress bar of a run.
"""
import configparser
import tkinter as tk
from tkinter import ttk

import video_processor as vp


def resize(root, width, height):
  """Shows the window off-screen at the given size (a withdrawn window is not laid out)."""
  root.geometry(f"{width}x{height}+-4000+-4000")
  root.deiconify()
  for _ in range(20):
    root.update()
    if root.winfo_width() == width:
      break
  root.update_idletasks()


def folder_entries(root):
  return [w for w in root.winfo_children() if isinstance(w, ttk.Entry) and int(w.grid_info()["row"]) in (1, 2)]


def test_widgets_follow_the_window_size(make_app):
  env = make_app({"n_threads": 2})
  env.video("a.mp4", duration=2)
  env.video("b.mp4", duration=2)
  env.run()
  app, root = env.app, env.root
  bars = [app.total_progress, *app.progress_bars]
  widgets = [*folder_entries(root), *bars]
  assert len(widgets) == 2 + 3

  resize(root, 1250, 600)
  small = [w.winfo_width() for w in widgets]
  small_status = app.status_text.winfo_height()
  resize(root, 1900, 1000)
  large = [w.winfo_width() for w in widgets]
  assert all(b - a >= 550 for a, b in zip(small, large)), (small, large)
  assert app.status_text.winfo_height() - small_status >= 300

  # The bars are redrawn for the new width (border spans the whole bar)
  for bar in bars:
    border = bar.coords(bar.find_all()[0])
    assert border[2] == bar.winfo_width() - 2
  assert "100%  2/2" in app.total_progress.filename_var.get()
  root.withdraw()


def test_window_has_a_minimum_size(env):
  assert env.root.minsize() == (vp.MIN_WINDOW_WIDTH, vp.MIN_WINDOW_HEIGHT) == (1200, 450)


def test_custom_preset_options_fit_the_minimum_width(make_app):
  env = make_app({"preset": "Preset3: Custom"})
  root = env.root
  root.update_idletasks()
  needed = max(w.winfo_reqwidth() for w in root.winfo_children() if w.grid_info() and int(w.grid_info()["column"]) == 0
               and int(w.grid_info()["columnspan"]) == 1)
  row5 = [w for w in root.winfo_children() if w.grid_info() and int(w.grid_info()["row"]) == 5 and int(w.grid_info()["column"]) == 1]
  assert needed + row5[0].winfo_reqwidth() <= root.minsize()[0]


def show_off_screen(root):
  """Shows the window off-screen at its own size (a position alone does not fix the size)."""
  root.geometry("+-4000+-4000")
  root.deiconify()
  for _ in range(20):
    root.update()
  root.update_idletasks()


# Saved by versions 2.3.0-2.3.1, which kept the window at this size: the window then did not grow
OLD_WINDOW_KEYS = {"window_geometry": "1300x450+30+40", "window_state": "normal"}


def test_window_grows_to_show_every_progress_bar(make_app):
  env = make_app({"n_threads": 16, **OLD_WINDOW_KEYS})
  root = env.root
  show_off_screen(root)
  for i in range(16):
    env.video(f"{i:02}.mp4", duration=2)
  env.run(timeout=60)
  show_off_screen(root)
  bars = env.app.progress_bars
  assert len(bars) == 16
  assert [i for i, bar in enumerate(bars, 1) if bar.winfo_y() + bar.winfo_height() > root.winfo_height()] == []
  root.withdraw()


def test_window_keys_of_earlier_versions_are_ignored_and_dropped(make_app):
  default = make_app({})
  default.root.update_idletasks()
  calls = []

  def before_app(root):
    original = root.state
    root.state = lambda *a: calls.append(a) if a else original()

  env = make_app({**OLD_WINDOW_KEYS, "window_state": "zoomed"}, before_app=before_app)
  env.root.update_idletasks()
  size = lambda root: root.geometry().split("+")[0]  # Windows places every new window a bit further
  assert size(env.root) == size(default.root)
  assert calls == []  # Not maximized
  assert not env.dialogs
  env.app.on_closing()
  saved = configparser.ConfigParser()
  saved.read(env.cfg_path)
  assert "window_geometry" not in saved["DEFAULT"] and "window_state" not in saved["DEFAULT"]
