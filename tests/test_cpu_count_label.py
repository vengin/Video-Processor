"""Next to "Number of threads" the app shows how many logical processors this PC has."""
from tkinter import ttk

import video_processor as vp


def labels(root):
  found = []

  def walk(w):
    for c in w.winfo_children():
      if isinstance(c, ttk.Label):
        found.append(str(c.cget("text")))
      walk(c)
  walk(root)
  return found


def test_shows_the_logical_processors(make_app, monkeypatch):
  monkeypatch.setattr(vp.os, "cpu_count", lambda: 12)
  env = make_app({})
  assert "12 Logical Processors" in labels(env.root)
  assert env.app.n_threads_combo.master is [w for w in env.root.winfo_children()
                                            if "12 Logical Processors" in labels(w)][0]  # Same row, next to it


def test_no_label_if_the_count_is_unknown(make_app, monkeypatch):
  monkeypatch.setattr(vp.os, "cpu_count", lambda: None)
  env = make_app({})
  assert not [text for text in labels(env.root) if "Logical Processors" in text]
