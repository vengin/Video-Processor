"""Progress bars show the remaining time, per file and overall, from a simulation of the rest of the run."""
import re

import pytest

import video_processor as vp


@pytest.fixture
def short_spans(monkeypatch):
  monkeypatch.setattr(vp, "RATE_MIN_SPAN", 0.0)  # Short fake runs
  monkeypatch.setattr(vp, "SPEED_MIN_SPAN", 0.0)


@pytest.mark.parametrize("seconds, text", [
  (0, "0:00"), (5.4, "0:05"), (75, "1:15"), (3599.6, "1:00:00"), (3725, "1:02:05"), (-3, "0:00"),
])
def test_format_eta(seconds, text):
  assert vp.format_eta(seconds) == text


def test_time_left_text():
  assert vp.time_left_text(75) == "1:15"
  assert vp.time_left_text(3725) == "1:02:05"
  assert vp.time_left_text(None) == ""  # Unknown
  assert vp.time_left_text(0) == ""     # Nothing left
  assert vp.time_left_text(0.4) == ""   # Not '0:00'
  assert vp.time_left_text(0.6) == "0:01"
  assert vp.time_left_text(-1) == ""


def test_rate_meter_follows_recent_speed():
  meter = vp.RateMeter(window=10, min_span=0)
  assert meter.rate() == 0  # Not measurable yet
  meter.add(0, 0)
  meter.add(10, 10)  # 1 s/s
  assert meter.rate() == 1
  meter.add(11, 20)
  meter.add(12, 30)  # Now 10 s/s: within the window the rate is mixed
  assert meter.rate() == 30 / 12
  meter.add(25, 160)  # 10 s/s for 13 s: samples older than the window are dropped
  assert meter.rate() == 10
  meter.add(26, 160)  # Stalled: rate still from the window, not 0
  assert meter.rate() == 130 / 14


def test_rate_meter_needs_a_minimum_span():
  meter = vp.RateMeter(window=10, min_span=3)
  meter.add(0, 0)
  meter.add(1, 100)  # Only 1 s measured (e.g. ffmpeg start-up): not used
  assert meter.rate() == 0
  meter.add(3, 600)
  assert meter.rate() == 200


def learned(model, n, speed, t0=0.0):
  """Lets model measure `speed` per file with n files running (from t0 for 10 s)."""
  model.add(t0, n, 0)
  model.add(t0 + 10, n, n * speed * 10)


def test_speed_model_learns_per_number_of_files():
  model = vp.SpeedModel()
  assert model.speed(4) is None  # Nothing measured yet
  learned(model, 6, 7)
  assert model.speed(6) == pytest.approx(7)
  assert model.speed(12) == pytest.approx(3.5)  # More files: the total speed is shared
  assert model.speed(5) == pytest.approx(8.4)  # Fewer files: same total speed (42) ...
  assert model.speed(1) == pytest.approx(7 * 6 ** 0.5)  # ... but one file at most sqrt(6) times faster
  learned(model, 2, 17, t0=100)  # Measured later in the run: used from now on
  assert model.speed(2) == pytest.approx(17)
  assert model.speed(1) == pytest.approx(17 * 2 ** 0.5)
  assert model.speed(6) == pytest.approx(7)


def test_simulation_speeds_up_files_when_others_finish():
  speed = {2: 100, 1: 150}.get
  finish, total = vp.simulate_finish_times({"a": (1000, 1.0), "b": (500, 1.0)}, [], speed)
  # Both at 100/s until b finishes (5 s); then a alone at 150/s: 500 left -> 3.33 s
  assert finish["b"] == pytest.approx(5)
  assert finish["a"] == pytest.approx(5 + 500 / 150)
  assert total == pytest.approx(finish["a"])


def test_simulation_starts_pending_files_and_uses_file_factors():
  speed = lambda n: 100.0
  finish, total = vp.simulate_finish_times({"a": (1000, 2.0), "b": (100, 1.0)}, [300, 50], speed)
  assert finish["a"] == pytest.approx(5)    # 200/s
  assert finish["b"] == pytest.approx(1)
  assert set(finish) == {"a", "b"} and total == pytest.approx(5)
  finish, total = vp.simulate_finish_times({"b": (100, 1.0)}, [300, 600], speed)
  assert finish == {"b": pytest.approx(1)} and total == pytest.approx(10)


def test_shown_time_counts_down_steadily(env):
  app = env.app
  assert app.steady_time_left("a", 100.0, now=0.0) == 100.0
  assert app.steady_time_left("a", 98.5, now=1.0) == 99.0   # Close to 100 - 1: keep counting down
  assert app.steady_time_left("a", 98.9, now=2.0) == 98.0   # Never ticks up by a little
  assert app.steady_time_left("a", 80.0, now=3.0) == 80.0   # Real change: follow at once
  assert app.steady_time_left("a", None, now=4.0) is None   # Unknown: nothing shown
  assert app.steady_time_left("b", 3.0, now=0.0) == 3.0
  assert app.steady_time_left("b", 0.0, now=1.0) == 0.0     # Converted (100%): no stale 0:02 countdown


def record_info(monkeypatch):
  """Records every set_info(info) call as (progress bar, info)."""
  calls = []
  original = vp.CustomProgressBar.set_info

  def set_info(self, info):
    calls.append((self, info))
    original(self, info)
  monkeypatch.setattr(vp.CustomProgressBar, "set_info", set_info)
  return calls


LEFT = re.compile(r"^\d+:\d\d(:\d\d)?$")


def test_file_bar_shows_time_left_then_clears(make_app, monkeypatch, short_spans):
  calls = record_info(monkeypatch)
  env = make_app({"tempo": 2.0, "n_threads": 1})
  env.video("a.mp4", duration=80000, steps=12, step_delay=0.2)  # Long video: time left > 0
  env.run()
  bar = env.app.progress_bars[0]
  infos = [info for b, info in calls if b is bar]
  shown = [info for info in infos if info]
  assert shown and all(LEFT.match(info) for info in shown), shown
  assert infos[-1] == ""  # File finished: remaining time removed
  assert bar.info_var.get() == "" and env.app.running_files == {}


def test_overall_bar_shows_time_left_then_clears(make_app, monkeypatch, short_spans):
  calls = record_info(monkeypatch)
  env = make_app({"n_threads": 2})
  for name in ("a.mp4", "b.mp4", "c.mp4"):
    env.video(name, duration=80000, steps=4, step_delay=0.2)
  env.run()
  total = env.app.total_progress
  shown = [info for b, info in calls if b is total and info]
  assert shown and all(LEFT.match(info) for info in shown), shown
  assert total.filename_var.get() == "100%  3/3"
  assert total.info_var.get() == ""  # Run finished: no remaining time left over


def text_items(bar):
  """{text: (x, y, anchor, font)} of the bar's text items."""
  return {bar.itemcget(i, "text"): (*bar.coords(i), bar.itemcget(i, "anchor"), bar.itemcget(i, "font"))
          for i in bar.find_all() if bar.type(i) == "text"}


def test_info_is_right_aligned_and_does_not_move_the_name(env):
  bar = vp.CustomProgressBar(env.root, width=600, height=20)
  bar.set_display_text("a.mp4")
  name_alone = text_items(bar)["a.mp4"]
  bar.set_info("0:15")
  items = text_items(bar)
  assert set(items) == {"a.mp4", "0:15"}
  assert items["a.mp4"] == name_alone  # Filename stays centered, unchanged
  assert name_alone[2] == "center"
  x, y, anchor, font = items["0:15"]
  assert (x, anchor) == (bar.winfo_width() - 8, "e")  # Right edge, inside the bar
  assert font != name_alone[3]  # Own font
  bar.set_display_text("b.mp4")  # Next file: old remaining time must not stay
  assert bar.info_var.get() == "" and set(text_items(bar)) == {"b.mp4"}
  bar.set_info("0:15")
  bar.prepare_new_file("c.mp4")  # Same when a worker starts its next file
  assert bar.info_var.get() == "" and set(text_items(bar)) == {"c.mp4"}


def test_overall_time_equals_last_file_time(make_app, monkeypatch, short_spans):
  """With no file waiting, the overall time is exactly the largest time of the running files."""
  env = make_app({"n_threads": 2})
  env.video("long.mp4", duration=400000, steps=12, step_delay=0.2)
  env.video("short.mp4", duration=100000, steps=4, step_delay=0.2)
  app = env.app
  checked = []
  original = app.update_time_left

  def update_time_left(run_finished):
    original(run_finished)
    files = [bar.info_var.get() for bar in app.progress_bars if bar.info_var.get()]
    if not app.pending_files and files:
      checked.append((app.total_progress.info_var.get(), files))
  monkeypatch.setattr(app, "update_time_left", update_time_left)
  env.run()
  assert checked
  for total, files in checked:
    assert total == max(files, key=lambda text: [int(x) for x in text.split(":")]), checked


def test_paused_file_shows_no_time_and_neither_does_the_run(make_app, monkeypatch, short_spans):
  env = make_app({"n_threads": 2})
  env.video("a.mp4", duration=80000, steps=8, step_delay=0.2)
  env.video("b.mp4", duration=80000, steps=8, step_delay=0.2)
  app = env.app
  seen = []
  original = app.update_time_left

  def update_time_left(run_finished):
    bars = app.progress_bars
    if bars and any(bar.info_var.get() for bar in bars):
      bars[0].paused.set(True)  # As toggle_pause() does (the fake ffmpeg keeps running)
    original(run_finished)
    paused_running = any(entry["bar"] is bars[0] for entry in app.running_files.values()) if bars else False
    if paused_running and bars[0].paused.get():
      seen.append((bars[0].info_var.get(), app.total_progress.info_var.get(), bars[1].info_var.get()))
  monkeypatch.setattr(app, "update_time_left", update_time_left)
  env.run()
  assert seen
  assert all(paused == "" and total == "" for paused, total, _ in seen), seen


def test_full_bar_shows_no_time(make_app, monkeypatch, short_spans):
  """After each GUI update (what the user sees) a full bar never shows a remaining time."""
  seen = []
  original = vp.VideoProcessor.process_gui_queue

  def process_gui_queue(self):
    original(self)
    seen.extend((bar.progress_var.get(), bar.info_var.get()) for bar in self.progress_bars)
  monkeypatch.setattr(vp.VideoProcessor, "process_gui_queue", process_gui_queue)
  env = make_app({"n_threads": 1})
  env.video("a.mp4", duration=80000, steps=12, step_delay=0.2)
  env.video("b.mp4", duration=80000, steps=12, step_delay=0.2)
  env.run()
  assert [info for _, info in seen if info]  # Times were shown ...
  assert not [(p, i) for p, i in seen if p >= 100 and i], seen  # ... but never on a full bar


def test_full_bar_clears_its_time(env):
  bar = vp.CustomProgressBar(env.root, width=600, height=20)
  bar.set_display_text("a.mp4")
  bar.set_progress(90)
  bar.set_info("0:05")
  bar.set_progress(99)
  assert bar.info_var.get() == "0:05"
  bar.set_progress(100)  # Converted: the time is not kept until the next remaining-time update
  assert bar.info_var.get() == "" and set(text_items(bar)) == {"a.mp4"}


def test_bar_border_is_visible(env):
  """The border is not drawn under the canvas highlight ring (the right edge was invisible)."""
  bar = vp.CustomProgressBar(env.root, width=600, height=20)
  bar.winfo_width = lambda: 600 + 2 * int(bar["highlightthickness"])  # Size on screen (the test window is hidden)
  bar.winfo_height = lambda: 20 + 2 * int(bar["highlightthickness"])
  bar.draw_progress_bar()
  ring = int(bar["highlightthickness"])
  x1, y1, x2, y2 = bar.coords(bar.find_all()[0])  # Border rectangle (drawn first)
  assert ring <= x1 and x2 < bar.winfo_width() - ring and ring <= y1 and y2 < bar.winfo_height() - ring

