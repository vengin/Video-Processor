import tkinter as tk
from tkinter import filedialog
from tkinter import ttk
from tkinter import scrolledtext
from tkinter import messagebox
from datetime import datetime
import json
import configparser
import os
import subprocess
import threading
import queue
import time
import logging
import psutil
import tempfile
import ctypes
import sys
import uuid
import shutil
import re
import collections
import math
from collections import namedtuple

# Default values for the application
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DFLT_FFMPEG_PATH = "d:/PF/_Tools/ffmpeg/bin/ffmpeg.exe"  # Change this if your ffmpeg path is different.
DFLT_SRC_DIR = ""
DFLT_DST_DIR = ""
DFLT_TEMPO = 1.0
DFLT_N_THREADS = 4
DFLT_N_THREADS_MAX = 16
DFLT_CONFIG_FILE = os.path.join(SCRIPT_DIR, "video_processor_config.ini")
DFLT_LOG_FILE = os.path.join(SCRIPT_DIR, "video_processor.log")
VID_EXT = ('.mp4', '.mkv', '.avi', '.webm', '.flv', '.wmv', ".ts")
TMP_TAG = '.part'  # ffmpeg writes '<name>.part<ext>' (keeps the container extension); renamed on success
OVERWRITE_OPTIONS = ("Skip existing files", "Overwrite existing files", "Rename existing files")
DFLT_OVERWRITE_OPTION = "Skip existing files"  # Skip by default
PRESETS = ("Preset1: Slow", "Preset2: Fast", "Preset3: Custom")
DFLT_PRESET = "Preset1: Slow"
FFMPEG_PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow", "placebo")
FFMPEG_TUNES = ("film", "animation", "grain", "stillimage", "psnr", "ssim", "fastdecode", "zerolatency")
DFLT_CRF = 23
DFLT_VF_SCALE = 0.5
DFLT_AUDIO_BITRATE = "64k"
DFLT_CUSTOM_PRESET = "fast"
DFLT_TUNE_ENABLED = False
DFLT_CUSTOM_TUNE = "film"
DFLT_PRESERVE_TIMESTAMPS = True
DFLT_SHOW_REMAINING_TIME = True

# Fixed Output Height
DFLT_FIXED_HEIGHT_ENABLED = False
DFLT_FIXED_HEIGHT_VAL = 360

# Fixed Output FPS
DFLT_FPS_ENABLED = False
DFLT_FPS_VAL = 25
MIN_FPS = 1
MAX_FPS = 60
DFLT_ADJUST_FPS_ENABLED = False

# MIN/MAX values for custom parameters
MIN_CRF = 10
MAX_CRF = 51
MIN_VF_SCALE = 0.25
MAX_VF_SCALE = 1.0
MIN_TEMPO = 0.1
MAX_TEMPO = 2.0
GUI_TIMEOUT = 0.3 # in seconds
MIN_WINDOW_WIDTH = 1200 # in pixels; the window can be resized down to this size (the Custom preset options stay visible)
MIN_WINDOW_HEIGHT = 450
GUI_PUMP_INTERVAL = 50 # in ms; how often the main thread drains the GUI event queue
UPDATE_STATUS_TIMEOUT = 1 # in seconds
THREAD_PROGRESS_TIMEOUT = 300  # seconds (0 to disable)
SHUTDOWN_TIMEOUT = 5.0 # in seconds; total time on_closing() waits for workers to finish their cleanup
RATE_WINDOW = 5.0 # in seconds; remaining times use the speeds measured over this recent window
RATE_MIN_SPAN = 3.0 # in seconds; no remaining time is shown before a speed was measured over this long
TIME_LEFT_INTERVAL = 1.0 # in seconds; how often the shown remaining times change
MIN_TIME_LEFT = 0.001 # in seconds; a file still running shows at least 0:01 (times are rounded up)

# Immutable snapshot of the processing settings, taken when a run starts (plain, validated values)
ProcessingSettings = namedtuple("ProcessingSettings", (
  "ffmpeg_path", "tempo", "src_dir", "dst_dir", "n_threads", "overwrite_option", "preset", "crf",
  "vf_scale", "audio_bitrate", "custom_preset", "tune_enabled", "custom_tune", "preserve_timestamps",
  "fixed_height_enabled", "fixed_height_val", "fps_enabled", "fps_val", "adjust_fps_enabled",
  "show_remaining_time"))

# WebM holds only VP8/VP9/AV1 video: the H.264 presets encode .webm outputs with VP9 instead.
# x264 preset -> libvpx-vp9 -cpu-used (with -deadline good: 0 best/slowest .. 5 fastest)
VP9_CPU_USED = {"ultrafast": 5, "superfast": 5, "veryfast": 5, "faster": 4, "fast": 4,
                "medium": 3, "slow": 2, "slower": 1, "veryslow": 0, "placebo": 0}
VP9_MAX_CRF = 63


def x264_crf_to_vp9(crf):
  """Roughly equal quality: x264 CRF 0..51 -> VP9 CRF 0..63 (e.g. 23 -> 31, 25 -> 33)."""
  return min(VP9_MAX_CRF, round(float(crf) * 1.25) + 2)


def use_vp9(ffmpeg_command):
  """Turns an H.264 (libx264) command into a VP9 (libvpx-vp9) one, in place: same CRF quality
  (rescaled), speed from the x264 preset; the x264-only -preset/-tune options are removed."""
  def take(option):  # Removes "option value"; returns the value (None if absent)
    if option not in ffmpeg_command:
      return None
    i = ffmpeg_command.index(option)
    value = ffmpeg_command[i + 1]
    del ffmpeg_command[i:i + 2]
    return value

  preset = take("-preset")
  take("-tune")
  i = ffmpeg_command.index("-c:v")
  ffmpeg_command[i + 1] = "libvpx-vp9"
  if "-crf" in ffmpeg_command:
    j = ffmpeg_command.index("-crf")
    ffmpeg_command[j + 1] = str(x264_crf_to_vp9(ffmpeg_command[j + 1]))
  ffmpeg_command[i + 2:i + 2] = ["-b:v", "0",  # Constant quality (CRF) mode
    "-deadline", "good", "-cpu-used", str(VP9_CPU_USED.get(preset, 4)), "-row-mt", "1"]


# Subtitle codecs that carry bitmap/image data and cannot be timestamp-rescaled
IMAGE_SUB_CODECS = {
  "hdmv_pgs_subtitle",
  "dvdsub",
  "dvd_subtitle",
  "xsub",
  "dvb_subtitle",
  "dvb_teletext",
}
# Containers that take copied image subtitles (the others drop them; see process_file)
IMAGE_SUB_CONTAINERS = (".mkv",)


def ffprobe_path_for(ffmpeg_path):
  """ffprobe next to ffmpeg, with the same extension ('.exe' on Windows, none elsewhere)."""
  return os.path.join(os.path.dirname(ffmpeg_path), "ffprobe" + os.path.splitext(ffmpeg_path)[1])


def find_ffmpeg_on_path():
  """Path of an ffmpeg on PATH that has ffprobe next to it, or None."""
  ffmpeg_path = shutil.which("ffmpeg")
  if ffmpeg_path and os.path.isfile(ffprobe_path_for(ffmpeg_path)):
    return os.path.normpath(ffmpeg_path)
  return None


def ffmeta_escape(text):
  """Escapes the special characters of the FFMETADATA format."""
  for ch in ("\\", "=", ";", "#", "\n"):
    text = text.replace(ch, "\\" + ch)
  return text


def parse_chapters(ffprobe_chapters):
  """ffprobe's "chapters" JSON list -> [(start_seconds, end_seconds, title or None)]."""
  chapters = []
  for ch in ffprobe_chapters:
    chapters.append((float(ch["start_time"]), float(ch["end_time"]), (ch.get("tags") or {}).get("title")))
  return chapters


def write_scaled_chapters(chapters, tempo):
  """Writes the chapters, with their times divided by tempo, to a temporary FFMETADATA file and
  returns its path. ffmpeg keeps the source chapter times when the video/audio are retimed: without
  this they would point past the end of the output. The caller removes the file."""
  lines = [";FFMETADATA1"]
  for start, end, title in chapters:
    lines += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={round(start / tempo * 1000)}", f"END={round(end / tempo * 1000)}"]
    if title:
      lines.append(f"title={ffmeta_escape(title)}")
  fd, path = tempfile.mkstemp(prefix="video_chapters_", suffix=".ffmeta.txt")
  with os.fdopen(fd, "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
  return path


#############################################################################
class Flag:
  """Boolean flag readable/settable from any thread (unlike tk.BooleanVar, which is Tk state)."""
  def __init__(self, value=False):
    self._value = bool(value)

  def get(self):
    return self._value

  def set(self, value):
    self._value = bool(value)

def format_eta(seconds):
  """Remaining time as 'M:SS' or 'H:MM:SS', e.g. 75 -> '1:15', 3725 -> '1:02:05'."""
  seconds = max(0, int(round(seconds)))
  hours, rest = divmod(seconds, 3600)
  minutes, seconds = divmod(rest, 60)
  return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def time_left_text(seconds):
  """Remaining (wall-clock) time for a progress bar, rounded up (a converting file shows at least
  0:01), e.g. '1:15'; '' if unknown (None) or none left (e.g. at 100%, ffmpeg finishing)."""
  return format_eta(math.ceil(seconds)) if seconds is not None and seconds > 0 else ""


class RateMeter:
  """Recent rate of a growing amount (e.g. video seconds encoded per wall-clock second), measured
  over the last `window` seconds. A recent rate follows speed changes (e.g. a file speeds up once
  the other files finished), unlike an average since the file started."""
  def __init__(self, window=RATE_WINDOW, min_span=None):
    self.window = window
    # A rate measured over a shorter time (e.g. ffmpeg start-up) is not used
    self.min_span = RATE_MIN_SPAN if min_span is None else min_span
    self.samples = collections.deque()  # (time, amount), oldest first

  def add(self, t, amount):
    self.samples.append((t, amount))
    # Drop samples older than the window, but keep one at (or just beyond) the window start
    while len(self.samples) > 2 and t - self.samples[1][0] >= self.window:
      self.samples.popleft()

  def rate(self):
    """Amount per second over the window; 0 if not yet measurable."""
    if len(self.samples) < 2:
      return 0
    (t0, a0), (t1, a1) = self.samples[0], self.samples[-1]
    return (a1 - a0) / (t1 - t0) if t1 - t0 >= self.min_span and a1 > a0 else 0

  def time_left(self, remaining_amount):
    """Seconds needed for remaining_amount at the recent rate; None if the rate is unknown."""
    rate = self.rate()
    return max(0, remaining_amount) / rate if rate > 0 else None


#############################################################################
class TaskbarProgress:
  """Overall progress on the window's taskbar button (Windows ITaskbarList3; main thread only):
  green while processing, yellow while paused, red after failures or Cancel, none when idle.
  Does nothing where it is not available (not Windows, COM error): it never disturbs a run."""
  NOPROGRESS, NORMAL, ERROR, PAUSED = 0, 2, 4, 8  # TBPF_* states
  CLSID_TASKBARLIST = "56FDF344-FD6D-11d0-958A-006097C9A090"
  IID_ITASKBARLIST3 = "EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF"
  HR_INIT, SET_PROGRESS_VALUE, SET_PROGRESS_STATE = 3, 9, 10  # ITaskbarList3 vtable indexes

  def __init__(self, window):
    self.window = window
    self.state = self.NOPROGRESS
    self.value = None  # Percent shown (None: no progress shown)
    self._taskbar = None  # ITaskbarList3 pointer, created on first use (see _com)
    self._unavailable = sys.platform != "win32"

  def start(self):
    """A run started: green, empty."""
    self._set(self.NORMAL, 0)

  def set_value(self, percent):
    """Overall progress (0..100) of the run; ignored when no run is shown (e.g. after clear())."""
    if self.state != self.NOPROGRESS:
      self._set(self.state, percent)

  def set_paused(self, paused):
    """Yellow while a file is paused, green again when none is (only while the bar is green/yellow)."""
    if paused and self.state == self.NORMAL:
      self._set(self.PAUSED, None)
    elif not paused and self.state == self.PAUSED:
      self._set(self.NORMAL, None)

  def error(self):
    """The run had failures or was cancelled: red at the progress reached, until the next run."""
    self._set(self.ERROR, None)

  def clear(self):
    """No progress on the taskbar button."""
    self._set(self.NOPROGRESS, None)

  def flash(self):
    """Flashes the taskbar button (when the window is not in front), e.g. when a run finished."""
    self._flash()

  def _set(self, state, percent):
    state_changed = state != self.state
    if state_changed:
      self.state = state
      self._show_state(state)
    if state == self.NOPROGRESS:
      self.value = None
    elif percent is not None:
      percent = max(0, min(100, int(round(percent))))
      if percent != self.value or state_changed:
        self.value = percent
        self._show_value(percent)

  # Windows calls (replaced by a recording fake in the tests)
  def _hwnd(self):
    """Handle of the top-level window (the taskbar button's window), None if it is gone."""
    try:
      return int(self.window.wm_frame(), 16)
    except (tk.TclError, ValueError, AttributeError):
      return None

  def _com(self):
    """The ITaskbarList3 object; None if not available (only tried once)."""
    if self._taskbar is None and not self._unavailable:
      try:
        ole32 = ctypes.WinDLL("ole32")  # Own instance: argtypes do not affect other users
        ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
        ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED; already initialised: fine
        ole32.CoCreateInstance.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
                                           ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        ole32.CoCreateInstance.restype = ctypes.HRESULT  # Failure: OSError
        guid = lambda s: (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)
        taskbar = ctypes.c_void_p()
        ole32.CoCreateInstance(guid(self.CLSID_TASKBARLIST), None, 1,  # CLSCTX_INPROC_SERVER
                               guid(self.IID_ITASKBARLIST3), ctypes.byref(taskbar))
        self._taskbar = taskbar
        self._call(self.HR_INIT, ())
      except Exception as e:
        logging.debug(f"Taskbar progress not available: {e}")
        self._taskbar = None
        self._unavailable = True
    return self._taskbar

  def _call(self, index, argtypes, *args):
    """Calls method number `index` of the ITaskbarList3 vtable (an HRESULT failure raises OSError)."""
    vtable = ctypes.cast(self._taskbar, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    method = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vtable[index])
    method(self._taskbar, *args)

  def _send(self, index, argtypes, *args):
    hwnd = self._hwnd() if self._com() is not None else None
    if hwnd is None:
      return
    try:
      self._call(index, argtypes, hwnd, *args)
    except Exception as e:  # E.g. the taskbar button does not exist (yet)
      logging.debug(f"Taskbar progress update failed: {e}")

  def _show_state(self, state):
    self._send(self.SET_PROGRESS_STATE, (ctypes.c_void_p, ctypes.c_int), state)

  def _show_value(self, percent):
    self._send(self.SET_PROGRESS_VALUE, (ctypes.c_void_p, ctypes.c_ulonglong, ctypes.c_ulonglong), percent, 100)

  def _flash(self):
    if sys.platform != "win32":
      return
    hwnd = self._hwnd()
    if hwnd is None:
      return
    try:
      from ctypes import wintypes

      class FLASHWINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                    ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
      user32 = ctypes.WinDLL("user32")
      user32.GetForegroundWindow.restype = wintypes.HWND
      if user32.GetForegroundWindow() == hwnd:
        return  # The user is looking at the window already
      info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 2, 1, 0)  # FLASHW_TRAY, once
      user32.FlashWindowEx.argtypes = (ctypes.POINTER(FLASHWINFO),)
      user32.FlashWindowEx(ctypes.byref(info))
    except Exception as e:
      logging.debug(f"Taskbar flash failed: {e}")


class CustomProgressBar(tk.Canvas):
  """
  Custom progress bar class for displaying processing progress.
  Inherits from tkinter Canvas widget.
  """
  def __init__(self, master, use_bold_font=False, *args, **kwargs):
    super().__init__(master, *args, **kwargs)
    self.progress_var = tk.DoubleVar()
    self.filename_var = tk.StringVar()
    self.paused = Flag(False)  # Set by the GUI (pause/cancel) and read by worker threads
    self.cancelled = Flag(False)
    self.relative_path = None
    self.paused_filename = None  # Filename captured at pause time
    self.info_var = tk.StringVar()  # Remaining time shown at the right edge (see set_info)

    # Set bald font based on parameter
    self.text_font = ('TkDefaultFont', 9, 'bold') if use_bold_font else ('TkDefaultFont', 9)
    # Remaining time: fixed-width digits, so the changing numbers do not jitter
    self.info_font = ('Consolas', 8)

    # Bind configure event to handle resizing
    self.bind("<Configure>", self.draw_progress_bar)

    # Initial draw
    self.draw_progress_bar()


  #############################################################################
  def draw_progress_bar(self, event=None):
    """Redraws the progress bar based on current progress and filename."""
    self.delete("all")  # Clear canvas

    # Get current dimensions
    width = self.winfo_width()
    height = self.winfo_height()

    # Calculate progress width
    progress = self.progress_var.get()
    fill_width = int((width - 5) * (progress / 100))  # Adjusted for border

    # Draw border rectangle first
#    self.create_rectangle(2, 2, width-2, height-2,  outline="black", width=1)
    self.create_rectangle(2, 2, width-2, height-2,  outline="black")

    # Draw progress fill inside the border
    if fill_width > 0:
      fill_color = "#A8D8A8"  # Default green
      if self.paused.get():
        fill_color = "#F8EA90"  # Yellow for paused
      if self.cancelled.get():
        fill_color = "#FF9999"  # Red for cancelled
      self.create_rectangle(2, 2, fill_width + 2, height - 2, fill=fill_color)

    # Draw centered text (the remaining time is drawn separately, so the filename never moves)
    self.create_text(
      width / 2, height / 2,
      text=self.filename_var.get(),
      anchor="center",
      fill="black",
      font=self.text_font  # Bald font (optionally)
    )

    # Draw the remaining time right-aligned inside the bar
    if self.info_var.get():
      self.create_text(
        width - 8, height / 2,
        text=self.info_var.get(),
        anchor="e",
        fill="#303030",
        font=self.info_font,
        tags=("info",)
      )


  #############################################################################
  def set_progress(self, value):
    """Sets the progress value and redraws the bar (the remaining time stays until the file is finished)."""
    self.progress_var.set(value)
    self.draw_progress_bar()


  #############################################################################
  def set_display_text(self, display_text, clear_info=True):
    """Sets the display text (filename), clears the remaining time (unless clear_info is False, e.g.
    the overall bar's '53%  2/4' during a run) and redraws the bar."""
    self.filename_var.set(display_text)
    if clear_info:
      self.info_var.set("")
    self.draw_progress_bar()


  #############################################################################
  def set_info(self, info):
    """Sets the remaining time shown at the right edge of the bar and redraws the bar."""
    self.info_var.set(info)
    self.draw_progress_bar()


  #############################################################################
  def prepare_new_file(self, display_text):
    """Prepares the progress bar for a new file (main thread; see reset_flags())."""
    self.filename_var.set(display_text)
    self.info_var.set("")
    self.progress_var.set(0)
    self.draw_progress_bar()


  #############################################################################
  def reset_flags(self):
    """Resets the pause/cancel state for a new file (any thread)."""
    self.paused.set(False)
    self.cancelled.set(False)


#############################################################################
class VideoProcessor:
  """
  Main class for the Video Compression Processor application.
  Handles GUI interaction, configuration, and processing logic.
  """


  #############################################################################
  def probe_subtitle_streams(self, video_path, ffprobe_bin):
    """
    Probes the video file for subtitle streams using ffprobe.
    Returns a list of dictionaries describing each subtitle stream's index, codec, and language.
    """
    cmd = [
      str(ffprobe_bin),
      "-v", "quiet",
      "-print_format", "json",
      "-show_streams",
      "-select_streams", "s",
      str(video_path),
    ]
    try:
      result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                              encoding='utf-8', errors='replace', check=True)
      data = json.loads(result.stdout)
    except subprocess.CalledProcessError as e:
      logging.error(f"ffprobe failed for {video_path}: {e.stderr.strip()}")
      return []
    except json.JSONDecodeError:
      logging.error(f"ffprobe returned invalid JSON for {video_path}")
      return []

    streams = []
    for sub_idx, stream in enumerate(data.get("streams", [])):
      codec       = stream.get("codec_name", "unknown").lower()
      tags        = stream.get("tags", {})
      disposition = stream.get("disposition", {})
      streams.append({
        "stream_index":   stream.get("index", -1),
        "subtitle_index": sub_idx,
        "codec":          codec,
        "language":       tags.get("language", "und"),
        "title":          tags.get("title", ""),
        "default":        disposition.get("default", 0),
        "forced":         disposition.get("forced", 0),
      })
    return streams


  #############################################################################
  def extract_subtitle(self, video_path, subtitle_index, out_path, ffmpeg_bin):
    """
    Extracts a specific subtitle stream from the video into a temporary file using ffmpeg.
    """
    cmd = [
      str(ffmpeg_bin),
      "-nostdin",  # Never read (interactive commands) from stdin
      "-hide_banner",
      "-loglevel", "error",
      "-i", str(video_path),
      "-map", f"0:s:{subtitle_index}",
      "-y",
      str(out_path),
    ]
    logging.debug(f"  Extract: {' '.join(cmd)}")
    try:
      subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                     encoding='utf-8', errors='replace', check=True)
      return True
    except subprocess.CalledProcessError as e:
      logging.warning(f"  Extraction failed (stream s:{subtitle_index}): {e.stderr.strip()}")
      return False


  #############################################################################
  def _parse_ass_time(self, t_str):
    """Parses an ASS timestamp string (H:MM:SS.cc) into total centiseconds."""
    h, m, rest = t_str.split(":")
    s, cs = rest.split(".")
    return (int(h) * 3600 + int(m) * 60 + int(s)) * 100 + int(cs)


  #############################################################################
  def _format_ass_time(self, total_cs):
    """Formats total centiseconds into an ASS timestamp string (H:MM:SS.cc)."""
    total_cs = max(0, int(round(total_cs)))
    h  = total_cs // 360000;  total_cs %= 360000
    m  = total_cs // 6000;    total_cs %= 6000
    s  = total_cs // 100;     cs = total_cs % 100
    return f"{h}:{m:02}:{s:02}.{cs:02}"


  #############################################################################
  def rescale_ass_file(self, src, dst, scale):
    """Rescales timestamps in an ASS/SSA subtitle file by the given scale factor."""
    with open(src, "r", encoding="utf-8-sig", errors="replace") as f:
      lines = f.readlines()
    out = []
    _ASS_DIALOGUE_RE = re.compile(
      r"^(Dialogue:\s*[^,]*,)"
      r"(\d:\d{2}:\d{2}\.\d{2})"
      r"(,)"
      r"(\d:\d{2}:\d{2}\.\d{2})"
      r"(,.*)$",
      re.DOTALL,
    )
    for line in lines:
      m = _ASS_DIALOGUE_RE.match(line)
      if m:
        start_cs = self._parse_ass_time(m.group(2))
        end_cs   = self._parse_ass_time(m.group(4))
        new_start = self._format_ass_time(start_cs * scale)
        new_end   = self._format_ass_time(end_cs   * scale)
        line = m.group(1) + new_start + m.group(3) + new_end + m.group(5)
        if not line.endswith("\n"):
          line += "\n"
      out.append(line)
    with open(dst, "w", encoding="utf-8") as f:
      f.writelines(out)


  #############################################################################
  def _parse_srt_time(self, t_str):
    """Parses an SRT timestamp string (HH:MM:SS,mmm) into total milliseconds."""
    h, m, rest = t_str.split(":")
    s, ms = rest.split(",")
    return (int(h) * 3600 + int(m) * 60 + int(s)) * 1000 + int(ms)


  #############################################################################
  def _format_srt_time(self, total_ms):
    """Formats total milliseconds into an SRT timestamp string (HH:MM:SS,mmm)."""
    total_ms = max(0, int(round(total_ms)))
    h  = total_ms // 3600000;  total_ms %= 3600000
    m  = total_ms // 60000;    total_ms %= 60000
    s  = total_ms // 1000;     ms = total_ms % 1000
    return f"{h:02}:{m:02}:{s:02},{ms:03}"



  #############################################################################
  def rescale_srt_file(self, src, dst, scale):
    """Rescales timestamps in an SRT subtitle file by the given scale factor."""
    with open(src, "r", encoding="utf-8-sig", errors="replace") as f:
      lines = f.readlines()
    out = []
    _SRT_ARROW_RE = re.compile(
      r"^(\d{2}:\d{2}:\d{2},\d{3})"
      r"\s*-->\s*"
      r"(\d{2}:\d{2}:\d{2},\d{3})"
)
    for line in lines:
      m = _SRT_ARROW_RE.match(line)
      if m:
        start_ms = self._parse_srt_time(m.group(1))
        end_ms   = self._parse_srt_time(m.group(2))
        new_start = self._format_srt_time(start_ms * scale)
        new_end   = self._format_srt_time(end_ms   * scale)
        tail = line[m.end():]
        line = f"{new_start} --> {new_end}{tail}"
        if not line.endswith("\n"):
          line += "\n"
      out.append(line)
    with open(dst, "w", encoding="utf-8") as f:
      f.writelines(out)

  #############################################################################
  def rescale_subtitle_file(self, src, dst, scale):
    """
    Dispatches the subtitle timestamp rescaling to the appropriate format handler
    based on the file extension (e.g. .srt, .ass).
    """
    ext = os.path.splitext(src)[1].lower()
    if ext in (".ass", ".ssa"):
      self.rescale_ass_file(src, dst, scale)
      return True
    elif ext == ".srt":
      self.rescale_srt_file(src, dst, scale)
      return True
    else:
      logging.warning(f"  Unsupported subtitle format '{ext}' for rescaling, skipping.")
      return False

  #############################################################################
  def __init__(self, master):
    # Set up file logging first: logging anything earlier installs an implicit
    # stderr handler, which turns the later basicConfig(filename=...) into a no-op
    self.setup_logging('INFO')  # 'INFO' or 'DEBUG' for more detailed logging

    self.master = master
    master.title("Video Compression Processor")

    # Pre-define elements\variables (to avoid linter warnings and errors)
    self.run_button = None
    self.overwrite_options = tk.StringVar(value=DFLT_OVERWRITE_OPTION)
    self.preset = tk.StringVar(value=DFLT_PRESET)
    self.crf = tk.StringVar(value=str(DFLT_CRF))
    self.vf_scale = tk.StringVar(value=str(DFLT_VF_SCALE))
    self.audio_bitrate = tk.StringVar(value=DFLT_AUDIO_BITRATE)
    self.custom_preset = tk.StringVar(value=DFLT_CUSTOM_PRESET)
    self.tune_enabled = tk.BooleanVar(value=DFLT_TUNE_ENABLED)
    self.custom_tune = tk.StringVar(value=DFLT_CUSTOM_TUNE)
    self.preserve_timestamps = tk.BooleanVar(value=DFLT_PRESERVE_TIMESTAMPS)
    self.show_remaining_time_var = tk.BooleanVar(value=DFLT_SHOW_REMAINING_TIME)
    self.fixed_height_enabled = tk.BooleanVar(value=DFLT_FIXED_HEIGHT_ENABLED)
    self.fixed_height_val = tk.StringVar(value=str(DFLT_FIXED_HEIGHT_VAL))
    self.fps_enabled = tk.BooleanVar(value=DFLT_FPS_ENABLED)
    self.fps_val = tk.StringVar(value=str(DFLT_FPS_VAL))
    self.adjust_fps_enabled = tk.BooleanVar(value=DFLT_ADJUST_FPS_ENABLED)

    # Initialize GUI variables with defaults (load_config() overrides them with config values)
    self.ffmpeg_path = tk.StringVar(value=DFLT_FFMPEG_PATH)
    self.tempo = tk.DoubleVar(value=DFLT_TEMPO)
    self.src_dir = tk.StringVar(value=DFLT_SRC_DIR)
    self.dst_dir = tk.StringVar(value=DFLT_DST_DIR)
    self.n_threads = tk.IntVar(value=DFLT_N_THREADS)

    # Load application configuration
    self.config = configparser.ConfigParser(strict=False)  # A key given twice: its last value (see load_config)
    self.load_config()

    # Init variables
    self.progress_bars = []
    self.progress_bars_idx = []
    self.active_threads = 0
    self.total_files = 0
    self.processed_files = 0
    self.processed_files_lock = threading.Lock()  # Lock for thread-safe access
    self.processed_seconds_arr = {}
    self.processed_seconds_arr_lock = threading.Lock()  # Lock for thread-safe access (also running/pending_files)
    # Remaining times (see update_time_left): files being encoded and files not started yet
    self.running_files = {}  # relative path -> {"bar", "dst_time", "processed", "rate", "reported"}
    self.pending_files = {}  # relative path -> output duration (seconds), in processing order
    self.total_meter = None  # Recent speed of all files together (see update_time_left)
    self.next_time_left_update = 0.0  # Monotonic time the shown remaining times change next
    self.total_dst_seconds = 0  # Total output duration of all files (after tempo), for the total progress
    self.total_src_seconds = 0  # Total original duration of all files, for the scan summary
    self.total_dst_sz = 0  # Output size of successfully converted files (compression ratio)
    self.total_src_sz = 0  # Source size of successfully converted files (compression ratio)
    self.error_files = 0
    self.failed_files = []  # (relative path, reason) of the failed files, listed by finish_processing()
    self.skipped_files = 0
    self.cancelled_files = 0
    self.cancel_requested = False  # Cancel button: this run stops (the app stays open)
    self.status_text = None
    self.start_time = None
    self.settings = None  # ProcessingSettings of the current run (see snapshot_settings)
    self.ffmpeg_path_note = None  # Set if this run uses an ffmpeg found on PATH
    self.file_info = {}
    self.processing_complete = False
    self.processed_files_set = set()
    self.processing_complete_event = threading.Event()
    self.active_processes = {}  # Change to a dictionary {pid: process_object}
    self.processes_lock = threading.Lock()  # Add lock for thread-safe access
    self.progress_bar_to_pid = {}  # Maps progress bar to process pid

    # Create GUI elements
    self.create_widgets()
    # Initialize threading components
    self.queue = queue.Queue()
    # Worker threads never touch Tk: they post plain-data events here, drained by process_gui_queue()
    self.gui_queue = queue.Queue()
    self.threads = []
    self.scan_thread = None  # Background thread scanning the source files (see scan_files)
    self.scanning = False  # True from start_processing() until the main thread handled "scan_done"

    # Bind the save_config method to the window close event.
    self.master.protocol("WM_DELETE_WINDOW", self.on_closing)

    logging.info("VideoProcessor initialized")

    self.gui_pump_id = None  # after() id of the scheduled process_gui_queue() call
    self.finish_processing_lock = threading.Lock()  # Lock for finish_processing guard
    self.taskbar = TaskbarProgress(master)  # Overall progress on the taskbar button

    # Using this flag for more gracefull shutdown, if closing application while files are still processed
    self._shutdown_event = threading.Event() # False


  def resolve_path(self, path_str):
    """Resolves relative paths against the script's directory."""
    if not path_str:
      return ""
    if os.path.isabs(path_str):
      return os.path.normpath(path_str)
    return os.path.normpath(os.path.join(SCRIPT_DIR, path_str))


  #############################################################################
  def real_path_key(self, path):
    """Normalised real path, used to compare paths (case, links, trailing slash)."""
    return os.path.normcase(os.path.realpath(path))


  #############################################################################
  def validate_dirs(self):
    """Checks source/destination folders. Shows an error and returns False if invalid."""
    src_dir = self.src_dir.get().strip()
    dst_dir = self.dst_dir.get().strip()
    msg = None
    if not src_dir:
      msg = "Please select a source folder."
    elif not os.path.isdir(self.resolve_path(src_dir)):
      msg = f"Source folder does not exist: {self.resolve_path(src_dir)}"
    elif not dst_dir:
      msg = "Please select a destination folder."
    elif self.real_path_key(self.resolve_path(src_dir)) == self.real_path_key(self.resolve_path(dst_dir)):
      msg = "Destination folder must differ from the source folder (source files would be overwritten)."
    if msg:
      logging.error(msg)
      messagebox.showerror("Invalid Folder", msg)
      return False
    return True


  #############################################################################
  def load_config(self):
    """Loads config from video_processor_config.ini. Missing or invalid keys keep their defaults. The
    app always starts, also with a file that a git merge or a hand edit broke: a key given twice uses
    its last value, unreadable lines (e.g. conflict markers) are ignored and logged. Closing the app
    saves a clean file."""
    try:
      if not self.config.read(DFLT_CONFIG_FILE):
        logging.warning("Config file not found. Using defaults.")
    except configparser.Error as err:  # The readable lines are loaded all the same
      logging.warning(f"Lines in the config file that could not be read (ignored):\n{err}")
      # configparser keeps a line like '=======' as a key without a name: saved, it would spoil the key above it
      self.config.remove_option(self.config.default_section, "")
    section = self.config['DEFAULT']

    def load(key, var, get, is_valid=lambda value: True, to_var=lambda value: value):
      """Sets var from the config key; var keeps its default if the key is missing or invalid."""
      if key not in section:
        return  # Missing key: keep the default
      try:
        value = get(key)
        if not is_valid(value):
          raise ValueError(value)
        var.set(to_var(value))
      except (ValueError, configparser.Error):
        logging.warning(f"Invalid config value {key} = {section.get(key, raw=True)} (using {var.get()!r})")

    # Each key is parsed on its own, so one bad value does not stop the others from loading
    load('ffmpeg_path', self.ffmpeg_path, section.get)
    load('src_dir', self.src_dir, section.get)
    load('dst_dir', self.dst_dir, section.get)
    load('overwrite_option', self.overwrite_options, section.get, lambda v: v in OVERWRITE_OPTIONS)
    load('preset', self.preset, section.get, lambda v: v in PRESETS)
    load('tempo', self.tempo, section.getfloat, lambda v: MIN_TEMPO < v <= MAX_TEMPO)
    load('n_threads', self.n_threads, section.getint, lambda v: 1 <= v <= DFLT_N_THREADS_MAX)
    load('crf', self.crf, section.getint, lambda v: MIN_CRF <= v <= MAX_CRF, str)
    load('vf_scale', self.vf_scale, section.getfloat, lambda v: MIN_VF_SCALE <= v <= MAX_VF_SCALE, str)
    load('audio_bitrate', self.audio_bitrate, section.get, lambda v: re.match(r'^\d+[kKmM]$', v))
    load('custom_preset', self.custom_preset, section.get, lambda v: v in FFMPEG_PRESETS)
    load('tune_enabled', self.tune_enabled, section.getboolean)
    load('custom_tune', self.custom_tune, section.get, lambda v: v in FFMPEG_TUNES)
    load('preserve_timestamps', self.preserve_timestamps, section.getboolean)
    load('show_remaining_time', self.show_remaining_time_var, section.getboolean)
    load('fixed_height_enabled', self.fixed_height_enabled, section.getboolean)
    load('fixed_height_val', self.fixed_height_val, section.getint, lambda v: v >= 2, str)
    load('fps_enabled', self.fps_enabled, section.getboolean)
    load('fps_val', self.fps_val, section.getint, lambda v: MIN_FPS <= v <= MAX_FPS, str)
    load('adjust_fps_enabled', self.adjust_fps_enabled, section.getboolean)


  #############################################################################
  def save_config(self):
    """Saves application configuration to video_processor_config.ini."""
    # An invalid tempo is silently saved as the default (no dialog while the app is closing)
    if self.validate_tempo(show_error=False):
      self.config['DEFAULT']['tempo'] = str(self.tempo.get())
    else:
      self.config['DEFAULT']['tempo'] = str(DFLT_TEMPO)

    self.config['DEFAULT']['n_threads'] = str(self.n_threads.get())
    self.config['DEFAULT']['ffmpeg_path'] = self.ffmpeg_path.get()
    self.config['DEFAULT']['src_dir'] = self.src_dir.get()
    self.config['DEFAULT']['dst_dir'] = self.dst_dir.get()
    self.config['DEFAULT']['overwrite_option'] = self.overwrite_options.get()
    self.config['DEFAULT']['preset'] = self.preset.get()
    self.config['DEFAULT']['crf'] = self.crf.get()
    self.config['DEFAULT']['vf_scale'] = self.vf_scale.get()
    self.config['DEFAULT']['audio_bitrate'] = self.audio_bitrate.get()
    self.config['DEFAULT']['custom_preset'] = self.custom_preset.get()
    self.config['DEFAULT']['tune_enabled'] = str(self.tune_enabled.get())
    self.config['DEFAULT']['custom_tune'] = self.custom_tune.get()
    self.config['DEFAULT']['preserve_timestamps'] = str(self.preserve_timestamps.get())
    self.config['DEFAULT']['show_remaining_time'] = str(self.show_remaining_time_var.get()).lower()
    self.config['DEFAULT'].pop('window_geometry', None)  # Saved by earlier versions: the window now fits its contents
    self.config['DEFAULT'].pop('window_state', None)
    self.config['DEFAULT']['fixed_height_enabled'] = str(self.fixed_height_enabled.get())
    self.config['DEFAULT']['fixed_height_val'] = str(self.fixed_height_val.get())
    self.config['DEFAULT']['fps_enabled'] = str(self.fps_enabled.get())
    self.config['DEFAULT']['fps_val'] = self.fps_val.get()
    self.config['DEFAULT']['adjust_fps_enabled'] = str(self.adjust_fps_enabled.get())
    try:
      with open(DFLT_CONFIG_FILE, 'w') as configfile:
        self.config.write(configfile)
    except Exception as e:
      messagebox.showerror("Config Error", f"Could not save config file: {e}")


  #############################################################################
  def create_widgets(self):
    """Creates and arranges GUI elements."""
    # Resizable layout: column 1 (fields, progress bars) takes the extra width, row 7 (status) the extra height
    self.master.columnconfigure(1, weight=1)
    self.master.rowconfigure(7, weight=1)
    self.master.minsize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)  # Shrinking further would hide the controls
    # Tempo
    ttk.Label(self.master, text="Tempo:").grid(row=0, column=0, sticky=tk.W, padx=5)
    tempo_frame = ttk.Frame(self.master)
    tempo_frame.grid(row=0, column=1, sticky=tk.W)

    tempo_entry = ttk.Entry(tempo_frame, textvariable=self.tempo, width=5)
    tempo_entry.pack(side=tk.LEFT)
    tempo_entry.bind('<FocusOut>', self.on_tempo_focusout)

    self.adjust_fps_checkbox = ttk.Checkbutton(
      tempo_frame, text="Adjust FPS",
      variable=self.adjust_fps_enabled)
    self.adjust_fps_checkbox.pack(side=tk.LEFT, padx=(10, 0))

    # Source Directory Path
    ttk.Button(self.master, text="SrcDir", command=self.browse_src_dir).grid(row=1, column=0)
    ttk.Entry(self.master, textvariable=self.src_dir, width=200).grid(row=1, column=1, sticky=tk.EW, padx=(0, 5))

    # Destination Directory Path
    ttk.Button(self.master, text="DstDir", command=self.browse_dst_dir).grid(row=2, column=0)
    ttk.Entry(self.master, textvariable=self.dst_dir, width=200).grid(row=2, column=1, sticky=tk.EW, padx=(0, 5))

    # Number of threads 1-DFLT_N_THREADS_MAX
    ttk.Label(self.master, text="Number of threads:").grid(row=3, column=0, sticky=tk.W, padx=5)
    threads_frame = ttk.Frame(self.master)
    threads_frame.grid(row=3, column=1, sticky=tk.W)

    n_thread_values = list(range(1, DFLT_N_THREADS_MAX+1))  # Creates a list from 1 to DFLT_N_THREADS_MAX
    self.n_threads_combo = ttk.Combobox(threads_frame, textvariable=self.n_threads, values=n_thread_values, width=3, state="readonly")
    self.n_threads_combo.pack(side=tk.LEFT)
    # How many threads this PC can run at once (logical processors, as in Task Manager)
    if os.cpu_count():
      ttk.Label(threads_frame, text=f"{os.cpu_count()} Logical Processors").pack(side=tk.LEFT, padx=(20, 0))

    # File options in row 4
    ttk.Label(self.master, text="File Overwrite Options:").grid(row=4, column=0, sticky=tk.W, padx=5)
    file_opts_frame = ttk.Frame(self.master)
    file_opts_frame.grid(row=4, column=1, sticky=tk.W)

    self.overwrite_options_combobox = ttk.Combobox(file_opts_frame,
      textvariable=self.overwrite_options,
      values=OVERWRITE_OPTIONS,
      state="readonly")
    self.overwrite_options_combobox.pack(side=tk.LEFT)

    self.preserve_timestamps_cb = ttk.Checkbutton(file_opts_frame, text="Preserve Original Modification Time", variable=self.preserve_timestamps)
    self.preserve_timestamps_cb.pack(side=tk.LEFT, padx=(20, 0))

    # Remaining time on the progress bars; off: not calculated at all. Fixed while processing (see start_processing)
    self.show_remaining_time_cb = ttk.Checkbutton(file_opts_frame, text="Show remaining time", variable=self.show_remaining_time_var)
    self.show_remaining_time_cb.pack(side=tk.LEFT, padx=(20, 0))

    # Preset choice
    ttk.Label(self.master, text="Encoding Preset:").grid(row=5, column=0, sticky=tk.W, padx=5)
    preset_frame = ttk.Frame(self.master)
    preset_frame.grid(row=5, column=1, sticky=tk.W)

    self.preset_combobox = ttk.Combobox(preset_frame,
      textvariable=self.preset,
      values=PRESETS,
      state="readonly", width=15)
    self.preset_combobox.pack(side=tk.LEFT)
    self.preset_combobox.bind("<<ComboboxSelected>>", self.on_preset_change)

    self.custom_opts_frame = ttk.Frame(preset_frame)
    self.custom_opts_frame.pack(side=tk.LEFT, padx=(10, 0))

    ttk.Label(self.custom_opts_frame, text="FFMPEG Preset:").pack(side=tk.LEFT, padx=(0, 2))
    self.custom_preset_combobox = ttk.Combobox(self.custom_opts_frame,
      textvariable=self.custom_preset,
      values=FFMPEG_PRESETS,
      state="readonly", width=9)
    self.custom_preset_combobox.pack(side=tk.LEFT, padx=(0, 10))

    self.tune_checkbox = ttk.Checkbutton(self.custom_opts_frame, text="-tune", variable=self.tune_enabled, command=self.on_tune_toggle)
    self.tune_checkbox.pack(side=tk.LEFT, padx=(0, 2))

    self.custom_tune_combobox = ttk.Combobox(self.custom_opts_frame,
      textvariable=self.custom_tune,
      values=FFMPEG_TUNES,
      state="readonly", width=11)
    self.custom_tune_combobox.pack(side=tk.LEFT, padx=(0, 10))
    self.on_tune_toggle()

    ttk.Label(self.custom_opts_frame, text="Constant Rate Factor (CRF):").pack(side=tk.LEFT, padx=(0, 2))
    self.crf_entry = ttk.Entry(self.custom_opts_frame, textvariable=self.crf, width=4)
    self.crf_entry.pack(side=tk.LEFT, padx=(0, 10))
    self.crf_entry.bind('<FocusOut>', self.on_crf_focusout)

    self.fixed_height_checkbox = ttk.Checkbutton(self.custom_opts_frame, text="Fixed Height:", variable=self.fixed_height_enabled, command=self.on_fixed_height_toggle)
    self.fixed_height_checkbox.pack(side=tk.LEFT, padx=(0, 2))

    self.fixed_height_entry = ttk.Entry(self.custom_opts_frame, textvariable=self.fixed_height_val, width=4)
    self.fixed_height_entry.pack(side=tk.LEFT, padx=(0, 10))
    self.fixed_height_entry.bind('<FocusOut>', self.on_fixed_height_focusout)

    ttk.Label(self.custom_opts_frame, text="VF Scale:").pack(side=tk.LEFT, padx=(0, 2))
    self.vf_scale_entry = ttk.Entry(self.custom_opts_frame, textvariable=self.vf_scale, width=4)
    self.vf_scale_entry.pack(side=tk.LEFT, padx=(0, 10))
    self.vf_scale_entry.bind('<FocusOut>', self.on_vf_scale_focusout)

    self.on_fixed_height_toggle()

    ttk.Label(self.custom_opts_frame, text="Audio Bitrate:").pack(side=tk.LEFT, padx=(0, 2))
    self.audio_bitrate_entry = ttk.Entry(self.custom_opts_frame, textvariable=self.audio_bitrate, width=5)
    self.audio_bitrate_entry.pack(side=tk.LEFT)
    self.audio_bitrate_entry.bind('<FocusOut>', self.on_audio_bitrate_focusout)

    self.fps_checkbox = ttk.Checkbutton(self.custom_opts_frame, text="FPS:", variable=self.fps_enabled, command=self.on_fps_toggle)
    self.fps_checkbox.pack(side=tk.LEFT, padx=(10, 2))

    self.fps_entry = ttk.Entry(self.custom_opts_frame, textvariable=self.fps_val, width=3)
    self.fps_entry.pack(side=tk.LEFT)
    self.fps_entry.bind('<FocusOut>', self.on_fps_focusout)
    self.on_fps_toggle()  # initialize state

    self.on_preset_change()  # initialize state

    # Run button
    run_frame = ttk.Frame(self.master)
    run_frame.grid(row=6, column=1, pady=10)  # Added pady for vertical space
    self.run_button = tk.Button(run_frame, text="Run", command=self.start_processing, state=tk.NORMAL, height=2, width=20)
    self.run_button.pack(side=tk.LEFT)
    # Cancel button: enabled while processing (see start_processing/finish_processing)
    self.cancel_button = tk.Button(run_frame, text="Cancel", command=self.cancel_processing, state=tk.DISABLED, height=2, width=10)
    self.cancel_button.pack(side=tk.LEFT, padx=(10, 0))

    # Create a frame to hold the status_text and scrollbar
    status_frame = ttk.Frame(self.master)
    status_frame.grid(row=7, column=0, columnspan=2, sticky='nsew', padx=5, pady=5)

    # Create the status_text widget
    self.status_text = tk.Text(status_frame, height=10, width=165, wrap=tk.WORD, state=tk.DISABLED)
    self.status_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    # Create the scrollbar
    scrollbar = ttk.Scrollbar(status_frame, orient=tk.VERTICAL, command=self.status_text.yview)
    scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    # Configure the status_text to use the scrollbar
    self.status_text.config(yscrollcommand=scrollbar.set)


  #############################################################################
  def browse_src_dir(self):
    """Opens a directory selection dialog for the source directory."""
    directory = filedialog.askdirectory(initialdir=self.resolve_path(self.src_dir.get()))
    if directory:  # Check if a directory was selected
      self.src_dir.set(os.path.normpath(directory))


  #############################################################################
  def browse_dst_dir(self):
    """Opens a directory selection dialog for the destination directory."""
    directory = filedialog.askdirectory(initialdir=self.resolve_path(self.dst_dir.get().strip()))
    if directory:  # Check if a directory was selected
      self.dst_dir.set(os.path.normpath(directory))


  #############################################################################
  def on_preset_change(self, event=None):
    """Shows or hides custom options based on preset selection."""
    if self.preset.get() == "Preset3: Custom":
      self.custom_opts_frame.pack(side=tk.LEFT, padx=(10, 0))
    else:
      self.custom_opts_frame.pack_forget()


  #############################################################################
  def on_tune_toggle(self, event=None):
    """Enables or disables custom tune options based on checkbox."""
    if self.tune_enabled.get():
      self.custom_tune_combobox.config(state="readonly")
    else:
      self.custom_tune_combobox.config(state="disabled")


  #############################################################################
  def on_fixed_height_toggle(self, event=None):
    """Enables or disables fixed height options and vf scale based on checkbox."""
    if self.fixed_height_enabled.get():
      self.fixed_height_entry.config(state="normal")
      self.vf_scale_entry.config(state="disabled")
    else:
      self.fixed_height_entry.config(state="disabled")
      self.vf_scale_entry.config(state="normal")


  #############################################################################
  def on_fixed_height_focusout(self, event):
    """Handles fixed height entry focus out event, validating the input."""
    try:
      fhv = int(self.fixed_height_val.get())
      if fhv < 2:
        messagebox.showerror("Invalid Fixed Height", "Height must be at least 2.")
        self.fixed_height_val.set(str(DFLT_FIXED_HEIGHT_VAL))
    except ValueError:
      messagebox.showerror("Invalid Fixed Height", "Please enter a valid integer for Fixed Height.")
      self.fixed_height_val.set(str(DFLT_FIXED_HEIGHT_VAL))


  #############################################################################
  def on_fps_toggle(self, event=None):
    """Enables or disables the FPS entry based on the FPS checkbox."""
    if self.fps_enabled.get():
      self.fps_entry.config(state="normal")
    else:
      self.fps_entry.config(state="disabled")


  #############################################################################
  def on_fps_focusout(self, event):
    """Handles FPS entry focus out event, validating the input."""
    try:
      fps = int(self.fps_val.get())
      if fps < MIN_FPS or fps > MAX_FPS:
        messagebox.showerror("Invalid FPS", f"FPS must be between {MIN_FPS} and {MAX_FPS}.")
        self.fps_val.set(str(DFLT_FPS_VAL))
    except ValueError:
      messagebox.showerror("Invalid FPS", "Please enter a valid integer for FPS.")
      self.fps_val.set(str(DFLT_FPS_VAL))


  #############################################################################
  def check_executables(self):
    """Verifies that FFMPEG and FFPROBE executables exist. If the configured ffmpeg does not
    exist, an ffmpeg found on PATH is used instead (and replaces the configured path)."""
    ffmpeg_path = self.ffmpeg_path.get().strip()
    if not os.path.isfile(ffmpeg_path):
      found = find_ffmpeg_on_path()
      if found is None:
        return False, (f"FFMPEG not found at: {ffmpeg_path}\nand no ffmpeg (with ffprobe next to it) found on PATH."
                       "\nPlease check and update the path in the config file.")
      logging.info(f"FFMPEG not found at: {ffmpeg_path}; using {found} (found on PATH)")
      self.ffmpeg_path.set(found)
      ffmpeg_path = found

    ffprobe_path = ffprobe_path_for(ffmpeg_path)
    if not os.path.exists(ffprobe_path):
      return False, f"FFPROBE not found at: {ffprobe_path}\nIt should be in the same folder as ffmpeg."

    return True, ""


  #############################################################################
  def get_metadata_info(self, ffmpeg_path, src_file_path):
    """Gets media file metadata using FFPROBE. Returns (duration, height, fps, success, chapters);
    chapters is a list of (start_seconds, end_seconds, title or None), see parse_chapters()."""
    try:
      # Derive ffprobe_path from ffmpeg_path
      ffprobe_path = ffprobe_path_for(ffmpeg_path)
      if not os.path.exists(ffprobe_path):
        logging.error(f"FFPROBE not found at: {ffprobe_path}")
        return None, None, None, False, []  # Same 5 values as every other return

      ffprobe_cmd = [
        ffprobe_path, '-v', 'error',
        '-show_entries', 'format=duration:stream=width,height,r_frame_rate,codec_type',
        '-show_chapters',
        '-of', 'json',
        src_file_path
      ]
      rslt = subprocess.run(ffprobe_cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding='utf-8', errors='replace', check=True)
      info = json.loads(rslt.stdout)
      total_seconds = int(float(info['format']['duration']))  # seconds

      height = None
      src_fps = None
      if 'streams' in info:
        for stream in info['streams']:
          if stream.get('codec_type') == 'video':
            if height is None and 'height' in stream:
              height = stream['height']
            if src_fps is None and stream.get('r_frame_rate'):
              try:
                num, den = stream['r_frame_rate'].split('/')
                src_fps = round(int(num) / int(den), 3) if int(den) else None
              except (ValueError, ZeroDivisionError):
                src_fps = None
            if height is not None and src_fps is not None:
              break

      try:
        chapters = parse_chapters(info.get('chapters') or [])
      except (KeyError, TypeError, ValueError) as e:  # Unusable chapters must not fail the file
        logging.warning(f"Ignoring unreadable chapters of {src_file_path}: {e}")
        chapters = []

    except subprocess.CalledProcessError as e:
      logging.error(f"FFPROBE error for {src_file_path}: {e.stderr}")
      return None, None, None, False, []
    except Exception as e:
      logging.error(f"Error getting Tag info from {src_file_path}: {e}")
      return None, None, None, False, []

    return total_seconds, height, src_fps, True, chapters


  #############################################################################
  def resolve_dst_path(self, dst_file_path, relative_path, overwrite_option, claimed):
    """Resolves the output path of a source at scan time (single-threaded, in scan order).
    claimed holds real_path_key() of the outputs already chosen in this run.
    Returns (dst_file_path, msg); dst_file_path is None if the file is skipped."""
    if not os.path.exists(dst_file_path) and self.real_path_key(dst_file_path) not in claimed:
      return dst_file_path, f"Processing: {relative_path}"  # Normal output (no overwrite)
    if overwrite_option == "Overwrite existing files":  # Overwrite existing
      return dst_file_path, f"Overwriting: {relative_path}"
    if overwrite_option == "Rename existing files":  # Rename instead of overwriting
      # Next name free both on disk and among the outputs chosen in this run (no two files
      # ever write the same output, e.g. 'a.mp4' -> 'a(1).mp4' while 'a(1).mp4' is a source too)
      base, ext = os.path.splitext(dst_file_path)
      i = 1
      while os.path.exists(f"{base}({i}){ext}") or self.real_path_key(f"{base}({i}){ext}") in claimed:
        i += 1
      dst_file_path = f"{base}({i}){ext}"
      return dst_file_path, f"Renaming: {relative_path} to {os.path.basename(dst_file_path)}"
    return None, f"Skipping: {relative_path}"  # "Skip existing files"


  #############################################################################
  def build_atempo_filter(self, tempo):
    """Builds an atempo filter chain; each atempo factor must be within [0.5, 2.0]."""
    # E.g. 0.3 -> "atempo=0.5,atempo=0.6" (product of the factors equals the tempo)
    factors = []
    while tempo < 0.5:
      factors.append(0.5)
      tempo /= 0.5
    factors.append(tempo)
    return ",".join(f"atempo={f:.10g}" for f in factors)  # .10g: no float noise


  #############################################################################
  def generate_ffmpeg_command(self, src_file_path, dst_file_path, relative_path=None, rescaled_subs=None, rescaled_subs_infos=None,
                              image_subs=None, chapters_file=None):
    """Generates FFMPEG command for compression with optional tempo and rescaled subtitles.
    chapters_file: FFMETADATA file with the rescaled chapters (see write_scaled_chapters) or None."""
    # Convert paths to string and handle potential encoding issues
    src_file_path = str(src_file_path)
    base, ext = os.path.splitext(str(dst_file_path))
    dst_file_path = base + ext
    ext_lower = ext.lower()

    # Choose audio codec based on output container
    # WebM requires Vorbis or Opus audio; use Opus by default
    audio_codec = "libopus" if ext_lower == ".webm" else "aac"

    settings = self.settings  # Validated in snapshot_settings(); never read Tk variables here
    preset_choice = settings.preset

    if preset_choice == "Preset3: Custom":
      crf_val = str(settings.crf)

      vf_scale_val = settings.vf_scale
      if settings.fixed_height_enabled:
        # Calculate custom vf_scale_val for this file
        file_data = self.file_info.get(relative_path) if relative_path else None
        input_height = file_data.get("height") if file_data else None
        if input_height and input_height > 0:
          if settings.fixed_height_val is not None:
            vf_scale_val = settings.fixed_height_val / input_height
          else:
            vf_scale_val = DFLT_VF_SCALE  # Invalid fixed height
        # else: fallback to vf_scale if height could not be read

      audio_br = settings.audio_bitrate
      custom_preset_val = settings.custom_preset
      custom_tune_val = settings.custom_tune

      ffmpeg_command = [
        str(settings.ffmpeg_path),
        "-nostdin",  # Never read (interactive commands) from stdin
        # Input Options (must be before -i)
        "-fflags", "+genpts",
        # General options
        "-i", src_file_path,
        # Filter options
        "-vf", f"scale=trunc(iw*{vf_scale_val}/2)*2:-2",
        "-pix_fmt", "yuv420p",
        "-preset", custom_preset_val,
        # Video options
        "-map", "0:v",
        "-c:v", "libx264",
        "-crf", crf_val,
#        "-cpu-used", "8",
        # Audio options
        "-map", "0:a?",  # Optional: videos without audio convert too
        "-c:a", audio_codec,
        "-b:a", audio_br,
        "-ac", "2",
        "-af", "aresample=matrix_encoding=dplii",
        # Subtitles
        "-map", "0:s?",
        "-c:s", "copy",
        # Output options
        dst_file_path,
        "-y",  # Force overwrite output file
        # Progress reporting
        "-progress", "pipe:1",
        "-nostats",
        # Logging options
        "-hide_banner",
        "-loglevel", "error",
      ]

      if settings.tune_enabled:
        idx = ffmpeg_command.index("-c:v")
        ffmpeg_command.insert(idx, "-tune")
        ffmpeg_command.insert(idx + 1, custom_tune_val)

    elif preset_choice == "Preset2: Fast":
      ffmpeg_command = [
        str(settings.ffmpeg_path),
        "-nostdin",  # Never read (interactive commands) from stdin
        # Input Options (must be before -i)
        "-fflags", "+genpts",
        # General options
        "-i", src_file_path,
        # Filter options
        "-vf", "scale=iw*0.5:-2",
        "-pix_fmt", "yuv420p",
        "-preset", "fast",
        # Video options
        "-map", "0:v",
        "-c:v", "libx264",
        "-tune", "film",
        "-crf", "25",
#        "-cpu-used", "8",
        # Audio options
        "-map", "0:a?",  # Optional: videos without audio convert too
        "-c:a", audio_codec,
        "-b:a", "64k",
        # Subtitles
        "-map", "0:s?",
        "-c:s", "copy",
        # Output options
        dst_file_path,
        "-y",  # Force overwrite output file
        # Progress reporting
        "-progress", "pipe:1",
        "-nostats",
        # Logging options
        "-hide_banner",
        "-loglevel", "error",
      ]
    else:
      # Default to Preset1: Slow
      ffmpeg_command = [
        str(settings.ffmpeg_path),
        "-nostdin",  # Never read (interactive commands) from stdin
        # Input Options (must be before -i)
        "-fflags", "+genpts",
        # General options
        "-i", src_file_path,
        # Filter options
        "-vf", "scale=640:360",
        "-pix_fmt", "yuv420p",
        # Video options
        "-map", "0:v",
        "-c:v", "libaom-av1",
        "-b:v", "70k",
        "-crf", "30",
#        "-cpu-used", "8",
        "-row-mt", "1",
        "-g", "240",
        "-aq-mode", "0",
        # Audio options
        "-map", "0:a?",  # Optional: videos without audio convert too
        "-c:a", audio_codec,
        "-b:a", "80k",
        # Subtitles
        "-map", "0:s?",
        "-c:s", "copy",
        # Output options
        dst_file_path,
        "-y",  # Force overwrite output file
        # Progress reporting
        "-progress", "pipe:1", # Pipe progress to stdout
        "-nostats", # Disable default stats output
        # Logging options
        "-hide_banner",
        "-loglevel", "error",
      ]

    if ext_lower == ".webm" and "libx264" in ffmpeg_command:
      use_vp9(ffmpeg_command)

    if settings.tempo != 1.0:
      # Only the retimed subtitles (never the source's unscaled ones, which would be out of sync)
      self._insert_rescaled_subtitles(ffmpeg_command, src_file_path, dst_file_path,
                                      rescaled_subs or [], rescaled_subs_infos, ext_lower,
                                      image_subs or [], settings.tempo)

    # FPS limiting (Preset3 only) - append fps filter into the existing -vf chain
    if preset_choice == "Preset3: Custom" and settings.fps_enabled:
      fps_filter = f"fps={settings.fps_val}"
      # Find existing video filter flag (-vf or -filter:v) and append fps to it.
      # If none exists yet, insert a new -filter:v before the output file.
      vf_flag = None
      for flag in ("-vf", "-filter:v"):
        try:
          vf_flag = flag
          vf_idx  = ffmpeg_command.index(flag)
          ffmpeg_command[vf_idx + 1] += f",{fps_filter}"
          break
        except ValueError:
          vf_flag = None
      if vf_flag is None:
        out_idx = ffmpeg_command.index(dst_file_path)
        ffmpeg_command[out_idx:out_idx] = ["-filter:v", fps_filter]

    if settings.tempo != 1.0:
      # If tempo is not 1, we need to adjust both video and audio streams
      # For video files we need to use tempo value for audio stream and PTS=1/tempo for video
      PTS = 1 / settings.tempo # PTS is 1/tempo

      # Dynamically find the -vf flag position (robust against -tune insertion or other reordering)
      try:
        vf_idx = ffmpeg_command.index("-vf")
      except ValueError:
        vf_idx = None

      if vf_idx is not None:
        current_scale = ffmpeg_command[vf_idx + 1]
        # Replace ["-vf", current_scale] with the combined video tempo filter
        ffmpeg_command[vf_idx:vf_idx + 2] = [
          "-filter:v", f"setpts={PTS:.8f}*PTS,{current_scale}",
        ]
      else:
        # No -vf present; insert a video tempo filter before the output file
        out_idx = ffmpeg_command.index(dst_file_path)
        ffmpeg_command[out_idx:out_idx] = [
          "-filter:v", f"setpts={PTS:.8f}*PTS",
        ]

      # Adjust FPS (Preset3 only, "Adjust FPS" checkbox enabled):
      # Upsampling to fps=target*tempo BEFORE setpts gives setpts enough
      # frames to compress smoothly; the output naturally lands at target fps.
      # Priority: custom FPS value > source FPS from file_info.
      if preset_choice == "Preset3: Custom" and settings.adjust_fps_enabled:
        tempo_val_local = settings.tempo
        if settings.fps_enabled:
          target_fps = settings.fps_val
        else:
          file_data = self.file_info.get(relative_path) if relative_path else None
          target_fps = (file_data.get("src_fps") if file_data else None) or None
        if target_fps:
          input_fps = target_fps * tempo_val_local
          fps_filter = f"fps={input_fps:.6f}"
          # Prepend into the existing -filter:v chain (setpts was just added)
          for flag in ("-filter:v", "-vf"):
            try:
              vf_idx = ffmpeg_command.index(flag)
              ffmpeg_command[vf_idx + 1] = fps_filter + "," + ffmpeg_command[vf_idx + 1]
              break
            except ValueError:
              pass

      # Merge atempo into the existing -af / -filter:a to avoid the
      # "multiple -filter options, only last used" ffmpeg warning.
      # Find existing audio filter flag (-af or -filter:a)
      af_idx = None
      for flag in ("-af", "-filter:a"):
        try:
          af_idx = ffmpeg_command.index(flag)
          break
        except ValueError:
          pass

      tempo_val = settings.tempo
      if af_idx is not None:
        # Prepend atempo to the existing audio filter chain
        existing_af = ffmpeg_command[af_idx + 1]
        ffmpeg_command[af_idx + 1] = f"{self.build_atempo_filter(tempo_val)},{existing_af}"
      else:
        # No existing audio filter -- insert a new one before the output file
        out_idx = ffmpeg_command.index(dst_file_path)
        ffmpeg_command[out_idx:out_idx] = ["-filter:a", self.build_atempo_filter(tempo_val)]

      # Insert metadata related output flags before -o flag
      out_idx = ffmpeg_command.index(dst_file_path)
      ffmpeg_command[out_idx:out_idx] = [
        "-avoid_negative_ts", "make_zero",
        "-reset_timestamps", "1",
      ]

    if chapters_file:
      # Last input (after any subtitle inputs, whose indices stay unchanged): tags still come from
      # the source, chapters (rescaled to the tempo) from the file. It has no streams (no -map needed).
      last_input = max(i for i, a in enumerate(ffmpeg_command) if a == "-i")
      n_inputs = ffmpeg_command.count("-i")
      ffmpeg_command[last_input + 2:last_input + 2] = [
        "-i", str(chapters_file), "-map_metadata", "0", "-map_chapters", str(n_inputs)]

    logging.info(f"Process File: FFMPEG command: {' '.join(ffmpeg_command)}")
    return ffmpeg_command

  #############################################################################
  def _insert_rescaled_subtitles(self, ffmpeg_command, src_file_path, dst_file_path,
                                rescaled_subs, rescaled_subs_infos, ext_lower, image_subs=(), tempo=1.0):
    """Replaces the source subtitle mapping (0:s?) of any preset's ffmpeg command by the rescaled
    subtitle files (inputs 1..n) and the image subtitle streams in image_subs, copied from the source
    read once more with timestamps scaled by 1/tempo (input n+1). Neither: no subtitles."""
    try:
      # Insert extra subtitle inputs right after the main input
      idx = ffmpeg_command.index(src_file_path) + 1
      extra_inputs = []
      for sub in rescaled_subs:
        extra_inputs += ["-i", str(sub)]
      if image_subs:
        extra_inputs += ["-itsscale", f"{1 / tempo:.10g}", "-i", src_file_path]
      ffmpeg_command[idx:idx] = extra_inputs

      # Find and replace the default subtitle mapping
      map_idx = ffmpeg_command.index("0:s?")
      ffmpeg_command.pop(map_idx)      # remove "0:s?"
      ffmpeg_command.pop(map_idx - 1)  # remove "-map"

      maps = []
      for i in range(len(rescaled_subs)):
        maps += ["-map", f"{i+1}:0"]
      for s in image_subs:  # After the text subtitles (their metadata below uses indices 0..n-1)
        maps += ["-map", f"{len(rescaled_subs) + 1}:s:{s['subtitle_index']}"]
      ffmpeg_command[map_idx - 1:map_idx - 1] = maps

      # Determine codec based on container format
      c_s_idx = ffmpeg_command.index("-c:s")
      sub_codec = {".mp4": "mov_text", ".webm": "webvtt"}.get(ext_lower, "copy")  # WebM: WebVTT only
      ffmpeg_command[c_s_idx + 1] = sub_codec

      # Restore per-stream metadata and disposition flags from the source.
      out_idx = ffmpeg_command.index(dst_file_path)
      meta_args = []
      for i, info in enumerate(rescaled_subs_infos or []):
        lang  = info.get("language", "")
        title = info.get("title", "")
        if lang and lang != "und":
          meta_args += [f"-metadata:s:s:{i}", f"language={lang}"]
        if title:
          meta_args += [f"-metadata:s:s:{i}", f"title={title}"]
        disp = ""
        disp += "+default" if info.get("default") else "-default"
        disp += "+forced"  if info.get("forced")  else "-forced"
        meta_args += [f"-disposition:s:{i}", disp]
      if meta_args:
        ffmpeg_command[out_idx:out_idx] = meta_args
    except ValueError as e:
      logging.warning(f"Could not insert rescaled subtitles into ffmpeg command: {e}")


  #############################################################################
  def monitor_progress(self, process, progress_bar, dst_time, relative_path):
    """Monitors FFMPEG progress by reading stdout and updates the progress bar.
    Returns (ffmpeg exit code, last stderr message); the exit code is None if not known."""
    q = queue.Queue()

    def read_stdout(p, q):
      try:
        while True:
          line = p.stdout.readline()
          if not line:
            break
          q.put(('stdout', line.decode('utf-8', errors='replace')))
      finally:
        q.put(('stdout', None))

    def read_stderr(p, q):
      try:
        while True:
          line = p.stderr.readline()
          if not line:
            break
          q.put(('stderr', line.decode('utf-8', errors='replace')))
      finally:
        q.put(('stderr', None))

    stdout_thread = threading.Thread(target=read_stdout, args=(process, q))
    stdout_thread.daemon = True
    stdout_thread.start()

    stderr_thread = threading.Thread(target=read_stderr, args=(process, q))
    stderr_thread.daemon = True
    stderr_thread.start()

    last_processed_us = -1
    stdout_done = False
    stderr_done = False
    accumulated_idle = 0.0   # total idle seconds, immune to sleep spikes
    last_tick_time = time.time()
    last_err_msg = ""  # Last stderr line (reported if ffmpeg fails)
    meter = None  # Recent speed of this file (see update_time_left); only if remaining time is shown
    paused_seen = False  # Paused since its speed was last measured afresh
    if self.settings.show_remaining_time:
      meter = RateMeter()
      meter.add(time.monotonic(), 0)  # Rate from the start until the window fills
    with self.processed_seconds_arr_lock:
      self.pending_files.pop(relative_path, None)  # Waiting -> running at once: its video always counts
      self.running_files[relative_path] = {"bar": progress_bar, "dst_time": dst_time, "processed": 0.0, "rate": 0.0,
                                           "reported": time.monotonic()}

    try:
      while True:
        try:
          stream, line = q.get(timeout=GUI_TIMEOUT)

          if line is None:
            if stream == 'stdout': stdout_done = True
            if stream == 'stderr': stderr_done = True
            if stdout_done and stderr_done:
              break
            continue

          # Any activity from FFmpeg resets the accumulated idle counter
          accumulated_idle = 0.0
          last_tick_time = time.time()

          if stream == 'stderr':
            err_msg = line.strip()
            if err_msg:
              last_err_msg = err_msg
              logging.error(f"FFMPEG StdErr [{relative_path}]: {err_msg}")
            continue

          # Process stdout progress lines
          if "out_time_ms=" in line or "out_time_us=" in line:
            parts = line.strip().split('=')
            if len(parts) == 2 and (parts[0] == 'out_time_ms' or parts[0] == 'out_time_us'):
              if parts[1] == 'N/A':
                continue
              try:
                processed_us = int(parts[1])
                if processed_us != last_processed_us:
                  last_processed_us = processed_us

                processed_seconds = processed_us / 1_000_000.0
                reported = time.monotonic()
                if meter:
                  if paused_seen and not progress_bar.paused.get():
                    meter, paused_seen = RateMeter(), False  # Continued: speed measured afresh, without the pause
                  meter.add(reported, processed_seconds)

                with self.processed_seconds_arr_lock:
                  self.processed_seconds_arr[relative_path] = processed_seconds
                  self.running_files[relative_path].update(processed=processed_seconds, rate=meter.rate() if meter else 0.0,
                                                           reported=reported)

                progress = min(100, (processed_seconds / dst_time) * 100) if dst_time > 0 else 0
                self.post_bar(progress_bar, progress=progress)
                logging.debug(f"{relative_path}: processed_us={processed_us}, processed_seconds/dst_time = {processed_seconds:.1f}/{dst_time:.1f} = {(processed_seconds / dst_time * 100):.1f}" )
              except (ValueError, IndexError) as e:
                logging.warning(f"Could not parse progress line: {line.strip()} - {e}")

        except queue.Empty:
          if process.poll() is not None:
            break
          time.sleep(GUI_TIMEOUT)

        # Accumulate idle time, capping each tick to avoid sleep/suspend spikes
        if getattr(progress_bar, 'paused', None) and progress_bar.paused.get():
          # Paused by user - reset tick time but don't accumulate
          last_tick_time = time.time()
          if meter and not paused_seen:  # No speed until measured afresh after the pause
            paused_seen = True
            with self.processed_seconds_arr_lock:
              self.running_files[relative_path]["rate"] = 0.0
        elif THREAD_PROGRESS_TIMEOUT > 0:
          now = time.time()
          tick = now - last_tick_time
          last_tick_time = now
          # Cap each tick: any gap larger than 2x GUI_TIMEOUT (e.g. from sleep) is ignored
          accumulated_idle += min(tick, GUI_TIMEOUT * 2)
          if accumulated_idle > THREAD_PROGRESS_TIMEOUT:
            process.kill()
            progress_bar.cancelled.set(True)
            self.gui_queue.put(("redraw", progress_bar))
            raise TimeoutError(f"Processing timeout. No progress for {THREAD_PROGRESS_TIMEOUT} seconds.")

    except TimeoutError:
      # TimeoutError will be logged/handled by the caller (process_file)
      raise
    except Exception as e:
      logging.exception(f"Unexpected error monitoring progress for {relative_path}: {e}")
      raise
    finally:
      # Check if the process was cancelled
      if not progress_bar.cancelled.get() and not self.cancel_requested:
        self.post_bar(progress_bar, progress=100)
      with self.processed_seconds_arr_lock:
        self.running_files.pop(relative_path, None)  # Before the event below: no later remaining time
      self.gui_queue.put(("info", progress_bar, ""))  # File finished: no remaining time
      # stdout/stderr EOF does not mean ffmpeg has exited: wait for its exit code
      return_code = None
      while True:
        try:
          return_code = process.wait(timeout=GUI_TIMEOUT)
          break
        except subprocess.TimeoutExpired:
          if self._shutdown_event.is_set():
            break  # Do not block shutdown (kill_active_processes() ends it)
      stdout_thread.join()
      stderr_thread.join()
    return return_code, last_err_msg


  #############################################################################
  def update_total_progress(self, relative_path=None, force=False):
    """Updates the total progress bar based on cumulative processed size (main thread only)."""
    if self._shutdown_event.is_set():
      return

    current_time = time.time()

    # Only update GUI at specified intervals >= GUI_TIMEOUT (or when a file finished)
    if force or not hasattr(self, '_last_progress_update') or \
       (current_time - self._last_progress_update) >= GUI_TIMEOUT:
      self._last_progress_update = current_time

      # Update processed time under lock
      with self.processed_seconds_arr_lock:  # The lock its writers hold
        total_processed_seconds = sum(self.processed_seconds_arr.values())
      total_progress_percentage = int((total_processed_seconds / self.total_dst_seconds) * 100) if self.total_dst_seconds > 0 else 0
      total_progress_percentage = min(100, total_progress_percentage)
      if relative_path:
        logging.debug(f"{relative_path}: ttl_prcssd_seconds={int(total_processed_seconds)}, ttl_seconds={int(self.total_dst_seconds)}, prgrss={total_progress_percentage}")
      else:
        logging.debug(f"ttl_prcssd_seconds={int(total_processed_seconds)}, ttl_seconds={int(self.total_dst_seconds)}, prgrss={total_progress_percentage}")

      files_done = self.files_done()
      total_progress_message = f"{total_progress_percentage}%  {files_done}/{self.total_files}"

      # Wrap GUI updates in try-except
      try:
        self.total_progress.set_progress(total_progress_percentage)
        self.total_progress.set_display_text(total_progress_message, clear_info=False)  # ETA: update_time_left
        self.taskbar.set_value(total_progress_percentage)
        self.update_taskbar_paused()  # E.g. a paused file was cancelled
        self.update_time_left(run_finished=files_done >= self.total_files)
      except tk.TclError:
        logging.debug("GUI already closed, skipping progress update")
        return

      # When all files processed, set progress to 100% (might be a bit smaller/larger otherwise)
      if files_done == self.total_files and not self.cancel_requested:  # Cancelled: progress reached
        total_progress_message = f"100%  {files_done}/{self.total_files}"
        self.total_progress.set_progress(100)
        self.total_progress.set_display_text(total_progress_message)
        self.taskbar.set_value(100)


  #############################################################################
  def update_time_left(self, run_finished):
    """Main thread: shows the remaining time of every running file and of the whole run, from the
    speeds measured over the last RATE_WINDOW seconds (no prediction of later speed changes):
    a file: its remaining video / its own recent speed, minus the time since ffmpeg reported it;
            at least 0:01 until the file is finished (also at 100%, while ffmpeg finishes the file);
            none during its first RATE_MIN_SPAN seconds (speed not measured yet) and none while it
            is paused (when it continues is not known; then its speed is measured afresh);
    the run: none while a file is paused; once every file left is running and has its own time,
             the longest file time (one file left: its time); before that (files waiting, or just
             started or continued), all remaining video (running and waiting files) / the recent
             speed of all files together, but at least the longest file time (the run cannot end
             before that file).
    The shown times change once every TIME_LEFT_INTERVAL, like a clock."""
    if not self.settings.show_remaining_time:
      return  # Switched off for this run: nothing calculated or shown
    now = time.monotonic()
    if now < self.next_time_left_update and not run_finished:
      return
    self.next_time_left_update = now + TIME_LEFT_INTERVAL
    with self.processed_seconds_arr_lock:
      running = [dict(entry) for entry in self.running_files.values()]
      waiting = sum(self.pending_files.values())
      has_waiting = bool(self.pending_files)
      total_processed = sum(self.processed_seconds_arr.values())
    if self.total_meter is None:
      self.total_meter = RateMeter()
    self.total_meter.add(now, total_processed)

    file_times = []
    any_paused = False
    for entry in running:
      paused = entry["bar"].paused.get()
      any_paused = any_paused or paused
      left = max(0.0, entry["dst_time"] - entry["processed"])
      file_time = None
      if entry["rate"] > 0 and not paused and not run_finished:
        file_time = max(MIN_TIME_LEFT, left / entry["rate"] - (now - entry["reported"]))
      entry["bar"].set_info(time_left_text(file_time))
      if file_time is not None:
        file_times.append(file_time)
    total = None
    if (running or has_waiting) and not run_finished and not any_paused:
      if not has_waiting and len(file_times) == len(running):
        # Every file left runs and has its own time: the run ends with the slowest (one file left: its time)
        total = max(file_times)
      else:
        # Some video has no time of its own (files waiting, or just started): all files' recent speed
        left = waiting + sum(max(0.0, entry["dst_time"] - entry["processed"]) for entry in running)
        estimates = file_times + [t for t in [self.total_meter.time_left(left)] if t is not None]
        total = max(estimates, default=None)
    self.total_progress.set_info(time_left_text(total))


  #############################################################################
  def files_done(self):
    """Number of files finished in this run, whatever their outcome."""
    with self.processed_files_lock:
      return self.processed_files + self.skipped_files + self.error_files + self.cancelled_files


  #############################################################################
  def process_file(self, src_file_path, relative_path, progress_bar):
    """Processes a single audio file, handling potential overwrites."""

    with self.processed_files_lock:
      if relative_path in self.processed_files_set:
        return  # Skip if already processed
      self.processed_files_set.add(relative_path)

    process = None  # Define process outside try block
    dst_file_path = None
    tmp_dst_path = None  # Temporary ffmpeg output: renamed to dst_file_path only on success
    tmp_dir = None
    chapters_file = None  # Temporary FFMETADATA file with the rescaled chapters, always removed
    try:
      # if dst_file_path is None:  # Skip file
      if self.file_info[relative_path]["skipped"]:
        self.post_bar(progress_bar, relative_path, 100)
        return  # Do not process, if the file should be skipped

      # Destination was resolved at scan time (no destination decisions in worker threads)
      out_path = self.file_info[relative_path]["dst"]
      if not self.file_info[relative_path]["replace_existing"] and os.path.exists(out_path):
        # Skip: the output appeared after the scan
        msg = f"Skipping: {relative_path}"
        self.post_status(msg)
        logging.debug(msg)
        self.post_bar(progress_bar, relative_path, 100)
        with self.processed_files_lock:
          self.skipped_files += 1
        return
      self.post_status(self.file_info[relative_path]["msg"])
      logging.debug(self.file_info[relative_path]["msg"])
      # Last line of defence: never let ffmpeg overwrite its own input (checked before dst_file_path
      # is set, so the error handler below never removes the source as an "incomplete output")
      if out_path and self.real_path_key(out_path) == self.real_path_key(src_file_path):
        raise ValueError("output file would overwrite the source file")
      dst_file_path = out_path
      base, ext = os.path.splitext(dst_file_path)
      tmp_dst_path = base + TMP_TAG + ext
      os.makedirs(os.path.dirname(dst_file_path), exist_ok=True)


      # Get pre-calculated file info
      file_data = self.file_info[relative_path]
      dst_time = file_data["duration"]

      # Display processed filename in progress bar
      progress_bar.reset_flags()
      self.gui_queue.put(("prepare", progress_bar, os.path.basename(dst_file_path)))
      progress_bar.relative_path = relative_path

      rescaled_subs = []
      rescaled_infos = []  # parallel to rescaled_subs: stream metadata for each rescaled file
      image_subs = []  # Image subtitle streams kept by copying (rescaled timestamps)
      dropped_subs = []  # Subtitle streams that cannot be kept with the tempo (reported)
      tempo_val = self.settings.tempo
      if tempo_val != 1.0:
        ffprobe_bin = ffprobe_path_for(self.settings.ffmpeg_path)
        streams = self.probe_subtitle_streams(src_file_path, ffprobe_bin)
        text_streams = [s for s in streams if s["codec"] not in IMAGE_SUB_CODECS]
        image_streams = [s for s in streams if s["codec"] in IMAGE_SUB_CODECS]
        if image_streams and os.path.splitext(dst_file_path)[1].lower() in IMAGE_SUB_CONTAINERS:
          image_subs = image_streams  # Copied, timestamps rescaled by ffmpeg (-itsscale)
        else:
          dropped_subs += image_streams  # Not storable in this container (e.g. MP4, WebM)

        if text_streams:
          tmp_dir = tempfile.mkdtemp(prefix="subtitle_tempo_")
          scale = 1.0 / tempo_val
          for s in text_streams:
            sub_idx = s["subtitle_index"]
            codec = s["codec"]
            ext = ".ass" if codec in ("ass", "ssa") else ".srt"
            raw_path = os.path.join(tmp_dir, f"sub_{sub_idx}_raw{ext}")
            scaled_path = os.path.join(tmp_dir, f"sub_{sub_idx}_scaled{ext}")

            ok = self.extract_subtitle(src_file_path, sub_idx, raw_path, self.settings.ffmpeg_path)
            if not ok and ext == ".ass":
              raw_path = os.path.join(tmp_dir, f"sub_{sub_idx}_raw.srt")
              scaled_path = os.path.join(tmp_dir, f"sub_{sub_idx}_scaled.srt")
              ok = self.extract_subtitle(src_file_path, sub_idx, raw_path, self.settings.ffmpeg_path)

            if ok and self.rescale_subtitle_file(raw_path, scaled_path, scale):
              rescaled_subs.append(scaled_path)
              rescaled_infos.append(s)
            else:
              dropped_subs.append(s)
        if dropped_subs:
          desc = ", ".join(f"#{s['subtitle_index']} {s['codec']}" + (f" ({s['language']})" if s['language'] != "und" else "")
                           for s in dropped_subs)
          msg = f"Note: {relative_path}: subtitles not kept (cannot be retimed for this output): {desc}"
          logging.warning(msg)
          self.post_status(msg)

      # Chapters keep their source times in ffmpeg's output: give it times divided by the tempo
      if file_data.get("chapters") and tempo_val != 1.0:
        chapters_file = write_scaled_chapters(file_data["chapters"], tempo_val)

      # Generate ffmpeg command for video compression
      ffmpeg_command = self.generate_ffmpeg_command(src_file_path, tmp_dst_path, relative_path,
                                                     rescaled_subs=rescaled_subs,
                                                     rescaled_subs_infos=rescaled_infos if rescaled_subs else None,
                                                     image_subs=image_subs, chapters_file=chapters_file)
      if self.stopping():
        return  # Never start ffmpeg while closing or cancelled
      # Start FFMPEG process in binary mode for each file (n_threads)
      process = subprocess.Popen(
        ffmpeg_command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        # The progress is piped to stdout, so we need to make sure the stderr buffer doesn't fill up
        # We can read it to a devnull to discard it.
        # Note: This requires universal_newlines=False, which is the default.
        # stderr=subprocess.DEVNULL
      )
      # Add process to active processes list; on_closing() may already have killed the others
      with self.processes_lock:
        if self.stopping():
          process.kill()  # kill_active_processes() already ran (or runs after this): end it now
        else:
          self.active_processes[process.pid] = process
          self.progress_bar_to_pid[progress_bar] = process.pid

      # Monitor and update each audio file processing progress
      return_code, last_err_msg = self.monitor_progress(process, progress_bar, dst_time, relative_path)

      if self.cancel_requested and return_code != 0 and not progress_bar.cancelled.get():
        # Stopped by the Cancel button: the unfinished output is deleted (not kept as '_cancelled')
        progress_bar.cancelled.set(True)  # Red bar
        self.post_bar(progress_bar, f"Cancelled: {relative_path}")
        self.post_status(" | Cancelled", append_to=self.status_line(relative_path))
        with self.processed_files_lock:
          self.cancelled_files += 1
        try:
          process.wait(timeout=2.0)  # Releases the output file
        except subprocess.TimeoutExpired:
          pass
        try:
          if os.path.exists(tmp_dst_path):
            os.remove(tmp_dst_path)
        except OSError as e:
          logging.warning(f"Failed to remove unfinished output {tmp_dst_path}: {e}")
      elif not progress_bar.cancelled.get():
        # Success is decided by ffmpeg's exit code (a failed run may leave a partial output)
        if return_code != 0:
          raise RuntimeError(f"ffmpeg exited with code {return_code}" + (f": {last_err_msg}" if last_err_msg else ""))
        if os.path.isfile(tmp_dst_path) and os.path.getsize(tmp_dst_path) > 0:
          os.replace(tmp_dst_path, dst_file_path)  # Only complete outputs get the final name
          src_sz, dst_sz = os.path.getsize(src_file_path), os.path.getsize(dst_file_path)
          self.post_status(" | Done", append_to=self.status_line(relative_path))
          with self.processed_files_lock:
            self.processed_files += 1
            self.total_src_sz += src_sz
            self.total_dst_sz += dst_sz
        else:
          raise ValueError(f"Output file is empty or missing: {tmp_dst_path}")
      elif os.path.exists(tmp_dst_path):
        # Cancelled by the user: keep the partial output as '<name>_cancelled<ext>'
        base, ext = os.path.splitext(dst_file_path)
        new_path = f"{base}_cancelled{ext}"
        try:
          os.replace(tmp_dst_path, new_path)
          logging.info(f"Renamed partial file to {new_path}")
        except OSError as e:
          logging.error(f"Failed to rename partial file {tmp_dst_path}: {e}")

      # Preserve modification time if enabled and process finished successfully
      if self.settings.preserve_timestamps and not progress_bar.cancelled.get():
        if return_code == 0:
          try:
            original_mtime = os.stat(src_file_path).st_mtime
          # Use current access time of the destination file
            current_atime = os.stat(dst_file_path).st_atime
            os.utime(dst_file_path, (current_atime, original_mtime))
            logging.info(f"Preserved modification time for {relative_path}")
          except Exception as e:
            logging.warning(f"Failed to preserve modification time for {relative_path}: {e}")

      # Remove process from active processes list
      with self.processes_lock:
        if process.pid in self.active_processes:
          del self.active_processes[process.pid]
        if progress_bar in self.progress_bar_to_pid:
          del self.progress_bar_to_pid[progress_bar]

    except Exception as e:
      self.post_status(" | Error", append_to=self.status_line(relative_path))
      msg = f"Error processing {relative_path}: {e}"
      logging.exception(msg)
      self.post_status(msg)
      reason = str(e).strip().splitlines()
      with self.processed_files_lock:
        self.error_files += 1
        self.failed_files.append((relative_path, reason[0] if reason else type(e).__name__))

      # Wait briefly to ensure ffmpeg process has fully terminated and released the file handle
      if process:
        try:
          process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
          pass

      # Auto-remove the invalid/incomplete (temporary) output file; an existing output is kept
      try:
        if tmp_dst_path and os.path.exists(tmp_dst_path):
          os.remove(tmp_dst_path)
          rm_msg = f"Removed incomplete file: {tmp_dst_path}"
          logging.info(rm_msg)
          self.post_status(rm_msg)
      except Exception as rm_e:
        logging.warning(f"Failed to remove incomplete file {tmp_dst_path}: {rm_e}")

      raise
    finally:
      if tmp_dir and os.path.exists(tmp_dir):
        shutil.rmtree(tmp_dir, ignore_errors=True)
      if chapters_file is not None:  # ffmpeg has exited (or was killed)
        try:
          os.remove(chapters_file)
        except Exception as e:
          logging.warning(f"Failed to remove temporary chapters file {chapters_file}: {e}")
      # Ensure process is removed from active processes even if error occurs
      with self.processes_lock:
        if process and process.pid in self.active_processes:
          del self.active_processes[process.pid]
        if progress_bar in self.progress_bar_to_pid:
            del self.progress_bar_to_pid[progress_bar]
      with self.processed_seconds_arr_lock:
        self.pending_files.pop(relative_path, None)  # Not run (e.g. skipped): no longer waiting (remaining times)
      self.gui_queue.put(("file_done",))  # Main thread updates the total progress


  #############################################################################
  def queue_media_files(self):
    """Find, count, queue video files, and pre-calculate output sizes."""
    settings = self.settings  # Never read Tk variables during the scan
    self.total_files = 0
    self.queue = queue.Queue()
    self.file_info = {}  # Dictionary to store file info
    self.processed_files_set.clear()
    self.total_dst_seconds = 0
    self.total_src_seconds = 0

    last_update_time = time.time()

    resolved_src_dir = settings.src_dir
    resolved_dst_dir = settings.dst_dir
    dst_dir_key = self.real_path_key(resolved_dst_dir)

    overwrite_option = settings.overwrite_option
    claimed = set()
    scan_errors = []  # Shown after the scan summary (scan progress lines replace the status text)  # real_path_key() of the outputs chosen in this run

    for root, dirs, files in os.walk(resolved_src_dir):
      dirs.sort()  # Deterministic scan order (output names are chosen in this order)
      # Destination inside the source tree: do not pick up its outputs as inputs
      dirs[:] = [d for d in dirs if self.real_path_key(os.path.join(root, d)) != dst_dir_key]
      for file in sorted(files):
        if self.stopping():
          return  # Closing or cancelled: stop scanning (no worker is started)
        if file.lower().endswith(VID_EXT):
          full_path = os.path.join(root, file)
          relative_path = os.path.relpath(full_path, resolved_src_dir)
          self.queue.put((full_path, relative_path))
          self.total_files += 1

          # Resolve the output path now, so two files never write the same output
          dst_file_path, dst_msg = self.resolve_dst_path(
            os.path.join(resolved_dst_dir, relative_path), relative_path, overwrite_option, claimed)
          if dst_file_path is None:  # Skip existing files
            with self.processed_files_lock:
              self.skipped_files += 1
            self.file_info[relative_path] = {"duration": 0, "skipped": True}
          else:
            claimed.add(self.real_path_key(dst_file_path))
            # Get media file metadata and calculate size
            duration, height, src_fps, success, chapters = self.get_metadata_info(settings.ffmpeg_path, full_path)
            if success:
              duration_tempo = duration/settings.tempo
              self.file_info[relative_path] = {"duration": duration_tempo, "height": height, "src_fps": src_fps, "chapters": chapters, "skipped": False,
                "dst": dst_file_path, "msg": dst_msg, "replace_existing": overwrite_option == "Overwrite existing files"}
              # logging.debug(f"{relative_path}: dst_est_sz_kbt={dst_est_sz_kbt}")
              dst_seconds = int(duration_tempo)
              self.total_dst_seconds += dst_seconds
              self.total_src_seconds += duration
              if settings.show_remaining_time:
                with self.processed_seconds_arr_lock:
                  self.pending_files[relative_path] = duration_tempo
              logging.debug(f"{relative_path}: dst_seconds={dst_seconds}")
            else:
              msg = f"Could not get media file metadata for {full_path}"
              logging.error(msg)
              scan_errors.append(msg)
              with self.processed_files_lock:
                self.error_files += 1
                self.failed_files.append((relative_path, "ffprobe could not read the file"))
              # Ensure file_info is populated even on failure to avoid KeyError later
              self.file_info[relative_path] = {"duration": 0, "skipped": True}

          # Update the status_text every second, replacing text (instead of adding new lines)
          current_time = time.time()
          if current_time - last_update_time >= UPDATE_STATUS_TIMEOUT:
            msg = f"{self.total_files} files analyzed, total duration: "
            if (self.total_src_seconds > 3600):  # > 1 Hour?
              msg += f"{self.total_src_seconds / (3600):.2f} Hours"
            else:
              msg += f"{self.total_src_seconds / (60):.2f} Minutes"
            self.post_status(msg, replace=True)
#            logging.info(msg)
            last_update_time = current_time

    logging.debug(f"total_dst_seconds={self.total_dst_seconds}")
    msg = f"{self.total_files} files analyzed, total duration: "
    if (self.total_src_seconds > 3600):  # > 1 Hour?
      msg += f"{self.total_src_seconds / (3600):.2f} Hours"
    else:
      msg += f"{self.total_src_seconds / (60):.2f} Minutes"

    self.post_status(msg, replace=True)
    logging.info(msg)
    for msg in scan_errors:
      self.post_status(msg)


  #############################################################################
  def start_process_files_threads(self):
    """Starts the file processing threads."""
    num_threads = min(self.settings.n_threads, self.total_files)
    self.active_threads = num_threads

    # Every worker gets its own first file up front, so each progress bar shows a file. Otherwise the
    # first worker could take all quick files (skipped/errored) before the others even started.
    first_items = []
    for _ in range(num_threads):
      try:
        first_items.append(self.queue.get_nowait())
        self.queue.task_done()  # Taken out of the queue: the worker processes it directly
      except queue.Empty:
        first_items.append(None)

    for i in range(num_threads):
      thread = threading.Thread(target=self.worker, args=(i, first_items[i]), name=f"Worker-{i}")
      thread.daemon = True  # Make thread daemon so it doesn't prevent program exit
      self.threads.append(thread)
      thread.start()


  #############################################################################
  def worker(self, thread_index, first_item=None):
    """Worker function for each thread: processes first_item (if any), then files from the queue."""
    progress_bar = self.progress_bars[thread_index]

    while not self.stopping():  # Check shutdown/cancel flag
      try:
        from_queue = first_item is None
        if from_queue:
          # Reduced timeout to make thread more responsive to shutdown
          file_path, relative_path = self.queue.get(timeout=0.1)
        else:
          (file_path, relative_path), first_item = first_item, None

        # Reset progress bar state for the new file (filename part will be updated in process_file)
        # We don't reset progress here, it will be done in process_file along with the brand-new filename.

        # Check shutdown flag immediately after getting item
        if file_path is None or self.stopping():
          if from_queue:
            self.queue.task_done()
          break

        try:
          self.process_file(file_path, relative_path, progress_bar)
        finally:
          if from_queue:
            self.queue.task_done()  # Exactly once per queued item

        # Check if this was the last file
        with self.processed_files_lock:
          n_processed = len(self.processed_files_set)
        if n_processed >= self.total_files:
          break

      except queue.Empty:
        # Check if all files are processed
        if len(self.processed_files_set) >= self.total_files:
          break
        continue
      except Exception:
        continue  # Exceptions are already logged in process_file (task_done() was called above)

    # Last event of this worker; process_gui_queue() finishes processing after the last one
    self.gui_queue.put(("worker_done",))


  #############################################################################
  def stopping(self):
    """True once the run must stop: the window is closing or Cancel was confirmed."""
    return self._shutdown_event.is_set() or self.cancel_requested


  #############################################################################
  def cancel_processing(self):
    """Cancel button (main thread): after confirmation stops the run. Finished outputs are kept;
    running (also paused) conversions are stopped and their unfinished outputs deleted; waiting
    files are not started. (A double-click on a bar cancels one file and keeps its partial output.)"""
    if self.processing_complete or self.cancel_requested:
      return
    if not messagebox.askyesno("Cancel Processing",
        "Cancel processing?\n\nFinished files are kept; files being converted are stopped "
        "and their unfinished outputs deleted."):
      return
    if self.processing_complete:  # The run ended while the question was shown
      return
    self.cancel_requested = True
    self.cancel_button.config(state=tk.DISABLED)
    msg = "Cancelling..."
    self.update_status(msg)
    logging.info(msg)
    with self.processed_seconds_arr_lock:
      self.pending_files.clear()  # Waiting files will not run (remaining times)
    while True:  # Waiting files are never started
      try:
        self.queue.get_nowait()
        self.queue.task_done()
      except queue.Empty:
        break
    # Stop the running ffmpeg processes off the main thread; a process started after this is
    # killed when it registers (see process_file)
    threading.Thread(target=self.kill_active_processes, name="Cancel", daemon=True).start()


  #############################################################################
  def on_closing(self):
    """Handles window closing event, saving configuration."""
    logging.info("Starting application shutdown sequence...")
    self._shutdown_event.set() # True
    self.stop_gui_pump()
    try:
      self.save_config()
    except Exception as e:  # A failed save must never keep the window from closing
      logging.exception(f"Error saving config: {e}")

    # Kill all FFMPEG processes first
    self.kill_active_processes()

    # The scan stops between files once the shutdown event is set (bounded wait)
    if self.scan_thread is not None:
      self.scan_thread.join(timeout=SHUTDOWN_TIMEOUT)
      if self.scan_thread.is_alive():
        logging.warning("Scan thread failed to stop gracefully")

    # Clear the file processing queue and signal threads to stop
    queue_items = 0

    # Clear queue and signal threads in one pass
    while not self.queue.empty():
      try:
        self.queue.get_nowait()
        self.queue.task_done()
        queue_items += 1
      except queue.Empty:
        break

    # Add sentinel values for remaining threads
    for _ in range(len(self.threads)):
      self.queue.put((None, None))

    # Wait (bounded in total) for workers to finish their cleanup (temporary outputs);
    # workers never touch Tk, so the widgets can be destroyed afterwards
    deadline = time.monotonic() + SHUTDOWN_TIMEOUT
    for thread in self.threads:
      thread.join(timeout=max(0, deadline - time.monotonic()))
      if thread.is_alive():
        logging.warning(f"Worker thread {thread.name} failed to stop gracefully")

    self.master.destroy()
    logging.info("Application shutdown complete")


  #############################################################################
  def start_processing(self):
    """Starts the audio processing."""
    if not self.validate_tempo():
      return

    # Verify FFMPEG/FFPROBE paths (may replace a missing ffmpeg with one found on PATH)
    configured_ffmpeg_path = self.ffmpeg_path.get()
    success, error_msg = self.check_executables()
    if not success:
      messagebox.showerror("Executable Not Found", error_msg)
      return

    # Verify source/destination folders (never overwrite the sources)
    if not self.validate_dirs():
      return

    # Safety net: with 0 worker threads finish_processing() would never run
    if self.n_threads.get() < 1:
      self.n_threads.set(1)

    # From here on only the snapshot is used: later edits of the fields do not affect this run
    self.settings = self.snapshot_settings()

    self.status_text.config(state=tk.NORMAL)
    self.status_text.delete(1.0, tk.END)
    self.status_text.config(state=tk.DISABLED)
    # Shown with "Starting processing..." (the scan replaces the status text)
    self.ffmpeg_path_note = None
    if self.ffmpeg_path.get() != configured_ffmpeg_path:
      self.ffmpeg_path_note = f"FFMPEG not found at: {configured_ffmpeg_path}; using {self.ffmpeg_path.get()} (found on PATH)"

    self.processing_complete = False
    self.active_threads = 0
    self.processed_files = 0
    self.skipped_files = 0
    self.error_files = 0  # Every counter starts from zero on every run
    self.failed_files = []
    self.cancelled_files = 0
    self.cancel_requested = False
    self.processed_files_set.clear()
    with self.processed_seconds_arr_lock:
      self.processed_seconds_arr.clear()  # Per-run progress, drop previous run's seconds
      self.running_files.clear()
      self.pending_files.clear()
    self.total_meter = None
    self.next_time_left_update = 0.0
    self.total_src_sz = 0
    self.total_dst_sz = 0

    # Remove existing progress bars, before creating new ones
    for progress_bar in self.progress_bars:
      progress_bar.grid_forget()
      progress_bar.destroy()
    self.progress_bars.clear()

    # Remove index labels (used to index progress/threads), before creating new ones
    for label in self.progress_bars_idx:
      label.grid_forget()
      label.destroy()
    self.progress_bars_idx.clear()

    # Disabled at once: the scan below may take a while
    self.run_button.config(state=tk.DISABLED)
    self.show_remaining_time_cb.state(["disabled"])  # This run uses the snapshot value
    self.cancel_button.config(state=tk.NORMAL)
    self.taskbar.start()
    self.update_status("Scanning source files...")

    # Find, count and queue all video files in a background thread (ffprobe per file), so the
    # GUI stays responsive; on_scan_done() starts the workers on the main thread
    self.scanning = True
    self.scan_thread = threading.Thread(target=self.scan_files, name="Scan", daemon=True)
    self.scan_thread.start()
    self.start_gui_pump()


  #############################################################################
  def scan_files(self):
    """Scan thread: runs queue_media_files(), then lets the main thread start the workers."""
    ok = False
    try:
      self.queue_media_files()
      ok = True
    except Exception as e:
      msg = f"Error scanning source files: {e}"
      logging.exception(msg)
      self.post_status(msg)
    finally:
      self.gui_queue.put(("scan_done", ok))  # Last event of the scan


  #############################################################################
  def on_scan_done(self, ok):
    """Main thread: creates the progress bars and starts the workers after the scan.
    Returns False if there is nothing to process (processing already finished)."""
    self.scanning = False
    # Check, if there are no video files to process (or the scan failed or was cancelled)
    if not ok or self.total_files == 0 or self.stopping():
      self.finish_processing(False)
      return False
    # Create progress bars dynamically
    n_progress_bars = min(self.total_files, self.settings.n_threads)
    self.progress_bars = []
    self.progress_bars_idx = []
    for i in range(n_progress_bars):
      # Create index label
      idx_label = ttk.Label(self.master, text=f"{i+1}")
      idx_label.grid(row=9+i, column=0, sticky=tk.E, padx=5)
      self.progress_bars_idx.append(idx_label)

      # Create progress bar
      progress_bar = CustomProgressBar(self.master, width=1202, height=20)
      progress_bar.grid(row=9 + i, column=1, sticky=tk.EW, padx=(0, 5))  # Redrawn on resize
      progress_bar.bind("<Button-3>", lambda event, pb=progress_bar: self.toggle_pause(pb))
      progress_bar.bind("<Double-1>", lambda event, pb=progress_bar: self.confirm_and_kill_process(pb))
      self.progress_bars.append(progress_bar)

    # Create overall (total) progress bar once; later runs reuse it (no widget pile-up)
    if getattr(self, 'total_progress', None) is None:
      ttk.Label(self.master, text="Overall progress:").grid(row=8, column=0, sticky=tk.W, padx=5)
      self.total_progress = CustomProgressBar(self.master, use_bold_font=True, width=1202, height=25)
      self.total_progress.grid(row=8, column=1, pady=10, sticky=tk.EW, padx=(0, 5))  # Place it above progress bars for processed files
    self.total_progress.set_progress(0)
    self.total_progress.set_display_text("0%  0/0")

    for progress_bar in self.progress_bars:
      progress_bar.set_progress(0)
    self.total_progress.set_display_text("0%  0/0")
    self.total_progress.set_progress(0)

    self.start_time = time.time()
    if self.ffmpeg_path_note:
      self.update_status(self.ffmpeg_path_note)
    msg = "Starting processing..."
    self.update_status(msg)
    logging.info(msg)
    self.start_process_files_threads()
    return True


  #############################################################################
  def snapshot_settings(self):
    """Returns the current GUI settings as an immutable, validated ProcessingSettings
    (main thread; invalid encoder values fall back to their defaults)."""
    def parse(var, convert, default, lo=None, hi=None, clamp=False):
      try:
        value = convert(var.get())
      except (ValueError, tk.TclError):
        return default
      if lo is not None and not lo <= value <= hi:
        return min(max(value, lo), hi) if clamp else default
      return value

    try:
      fixed_height_val = int(self.fixed_height_val.get())
    except (ValueError, tk.TclError):
      fixed_height_val = None  # Invalid: generate_ffmpeg_command() uses DFLT_VF_SCALE
    return ProcessingSettings(
      ffmpeg_path=str(self.ffmpeg_path.get()),
      tempo=float(self.tempo.get()),
      src_dir=self.resolve_path(self.src_dir.get().strip()),
      dst_dir=self.resolve_path(self.dst_dir.get().strip()),
      n_threads=int(self.n_threads.get()),
      overwrite_option=self.overwrite_options.get(),
      preset=self.preset.get(),
      crf=parse(self.crf, int, DFLT_CRF, MIN_CRF, MAX_CRF, clamp=True),
      vf_scale=parse(self.vf_scale, float, DFLT_VF_SCALE, MIN_VF_SCALE, MAX_VF_SCALE, clamp=True),
      audio_bitrate=self.audio_bitrate.get() or DFLT_AUDIO_BITRATE,
      custom_preset=self.custom_preset.get() or DFLT_CUSTOM_PRESET,
      tune_enabled=bool(self.tune_enabled.get()),
      custom_tune=self.custom_tune.get() or DFLT_CUSTOM_TUNE,
      preserve_timestamps=bool(self.preserve_timestamps.get()),
      fixed_height_enabled=bool(self.fixed_height_enabled.get()),
      fixed_height_val=fixed_height_val,
      fps_enabled=bool(self.fps_enabled.get()),
      fps_val=parse(self.fps_val, int, DFLT_FPS_VAL, MIN_FPS, MAX_FPS),
      adjust_fps_enabled=bool(self.adjust_fps_enabled.get()),
      show_remaining_time=bool(self.show_remaining_time_var.get()),
    )


  #############################################################################
  def update_status(self, message, replace=False, append_to=None, remove=None, _retries=0):
    """Updates the status text area."""
    assert threading.current_thread() is threading.main_thread(), \
      "update_status must only be called from the main thread"

    self.status_text.config(state=tk.NORMAL)  # Enable editing
    if replace:
      self.status_text.delete(1.0, tk.END)

    if append_to:
      # Search for the line containing append_to
      pos = self.status_text.search(append_to, "1.0", tk.END)
      if pos:
        # Find the end of that line
        line_num = pos.split('.')[0]
        if remove:
          line_start = f"{line_num}.0"
          line_end = f"{line_num}.end"
          remove_pos = self.status_text.search(remove, line_start, line_end)
          if remove_pos:
            remove_end = self.status_text.index(f"{remove_pos} + {len(remove)}c")
            self.status_text.delete(remove_pos, remove_end)

        if message:
          end_of_line = f"{line_num}.end"
          self.status_text.insert(end_of_line, message)
      else:
        # Target line not in widget yet - retry up to 20 times (~1s) before giving up
        self.status_text.config(state=tk.DISABLED)
        if _retries < 20:
          self.master.after(50, lambda: self.update_status(
            message, replace=replace, append_to=append_to,
            remove=remove, _retries=_retries + 1))
        else:
          logging.warning(f"update_status: gave up waiting for '{append_to}' after {_retries} retries")
        return
    else:
      if message:
        self.status_text.insert(tk.END, message + "\n")

    self.status_text.see(tk.END)
    self.status_text.config(state=tk.DISABLED)  # Disable editing


  #############################################################################
  def finish_processing(self, calc_time=True):
    """Handles processing completion."""
    with self.finish_processing_lock:
      if self.processing_complete:
        return
      self.processing_complete = True
    #
    processing_time_str = ""
    if (calc_time == True):
      end_time = time.time()
      processing_time = end_time - self.start_time
      # Convert time in seconds to "XX min YY sec" string, e.g. 95 sec = "1 min 35 sec"
      if processing_time < 60:
        processing_time_str += f"{processing_time:.2f} sec"
      else:
        processing_time_str += f"{int(processing_time/60)} min {int(processing_time%60)} sec"
    else:
      processing_time = 0

    # Example msg: "3 Files Total: 1 processed, 1 Skipped, 1 Error. Compression ratio  3.95"
    # Add Total and Processed files
    msg = "Cancelled. " if self.cancel_requested else ""
    msg += f"{self.total_files} Files Total: {self.processed_files} Processed"
    # Add non-zero Skipped files
    if self.skipped_files:
      msg += f", {self.skipped_files} Skipped"
    # Add non-zero Error files
    if self.error_files:
      msg += f", {self.error_files} Errors"
    # Add non-zero Cancelled files (Cancel button: also the files never started)
    cancelled = self.cancelled_files
    if self.cancel_requested:
      cancelled += max(0, self.total_files - self.files_done())
    if cancelled:
      msg += f", {cancelled} Cancelled"
    # Add Processing time
    if (processing_time != 0) and (self.skipped_files < self.total_files):
      msg += f" in {processing_time_str}."
    # Add Compression Ratio (successfully converted files only)
    if self.total_dst_sz:
      msg += f" Compression ratio {(self.total_src_sz / self.total_dst_sz):.2f}."

    # Display message
    self.update_status("\n" + msg)
    logging.info(msg)
    # Failed files, one line each with the reason (in name order)
    if self.failed_files:
      lines = [f"Failed files ({len(self.failed_files)}):"]
      lines += [f"  {path}: {reason}" for path, reason in sorted(self.failed_files)]
      self.update_status("\n".join(lines))
      logging.info("\n".join(lines))
    self.run_button.config(state=tk.NORMAL)
    self.cancel_button.config(state=tk.DISABLED)
    self.show_remaining_time_cb.state(["!disabled"])

    # 100% (cancelled: the overall bar keeps the progress reached, without a remaining time)
    if getattr(self, 'total_progress', None) is not None and self.cancel_requested:
      self.total_progress.set_info("")
    elif hasattr(self, 'total_progress'):
      total_progress_message = f"100%  {self.files_done()}/{self.total_files}"
      self.total_progress.set_progress(100)
      self.total_progress.set_display_text(total_progress_message)

    # Taskbar button: red at the progress reached after failures or Cancel; cleared after success
    if self.cancel_requested or self.error_files:
      if not self.cancel_requested:
        self.taskbar.set_value(100)
      self.taskbar.error()
    else:
      self.taskbar.clear()
      self.taskbar.flash()

    # Clear the threads list
    self.threads.clear()
    self.master.update_idletasks()


  #############################################################################
  def setup_logging(self, log_level='INFO'):
    """Sets up logging to a file (UTF-8: filenames often have non-ASCII characters)."""
    log_file = DFLT_LOG_FILE

    if log_level.upper() == 'DEBUG':
      logging.basicConfig(filename=log_file, encoding='utf-8', level=logging.DEBUG,
        format='%(asctime)s - %(levelname)s - %(message)s')
    else:  # INFO level
      logging.basicConfig(filename=log_file, encoding='utf-8', level=logging.INFO, format='%(message)s')

    # Add separator and timestamp to the log file
    with open(log_file, 'a', encoding='utf-8') as f:
      timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
      separator = f"\n\n==================== START OF LOG - {timestamp} ====================\n"
      f.write(separator)

    # Flush the log to ensure it's written
    for handler in logging.root.handlers:
      handler.flush()


  #############################################################################
  def validate_tempo(self, show_error=True):
    """Validates the tempo value; shows an error dialog for an invalid value if show_error is set."""
    try:
      tempo = float(self.tempo.get())
    except (tk.TclError, ValueError):  # DoubleVar.get() raises TclError for non-numeric/empty text
      msg = "Please enter a valid number for tempo."
    else:
      if MIN_TEMPO < tempo <= MAX_TEMPO:
        return True
      msg = f"Tempo must be greater than {MIN_TEMPO} and less than or equal to {MAX_TEMPO}."
    if show_error:
      messagebox.showerror("Invalid Tempo", msg)
    return False


  #############################################################################
  def on_tempo_focusout(self, event):
    """Handles tempo entry focus out event, validating the input."""
    if not self.validate_tempo():
      self.tempo.set(DFLT_TEMPO)  # Reset to default if invalid


  #############################################################################
  def on_crf_focusout(self, event):
    """Handles crf entry focus out event, validating the input."""
    try:
      crf_val = int(self.crf.get())
      if crf_val < MIN_CRF or crf_val > MAX_CRF:
        messagebox.showerror("Invalid CRF", f"CRF must be between {MIN_CRF} and {MAX_CRF}.")
        self.crf.set(str(DFLT_CRF))
    except ValueError:
      messagebox.showerror("Invalid CRF", "Please enter a valid integer for CRF.")
      self.crf.set(str(DFLT_CRF))


  #############################################################################
  def on_vf_scale_focusout(self, event):
    """Handles vf_scale entry focus out event, validating the input."""
    try:
      vf_scale_val = float(self.vf_scale.get())
      if vf_scale_val < MIN_VF_SCALE or vf_scale_val > MAX_VF_SCALE:
        messagebox.showerror("Invalid VF Scale", f"VF Scale must be between {MIN_VF_SCALE} and {MAX_VF_SCALE}.")
        self.vf_scale.set(str(DFLT_VF_SCALE))
    except ValueError:
      messagebox.showerror("Invalid VF Scale", "Please enter a valid number for VF Scale.")
      self.vf_scale.set(str(DFLT_VF_SCALE))


  #############################################################################
  def on_audio_bitrate_focusout(self, event):
    """Handles audio_bitrate entry focus out event, validating the input."""
    import re
    val = self.audio_bitrate.get()
    if not val or not re.match(r'^\d+[kKmM]$', val):
      messagebox.showerror("Invalid Audio Bitrate", "Please enter a valid audio bitrate (e.g., 64k, 1M).")
      self.audio_bitrate.set(DFLT_AUDIO_BITRATE)


  #############################################################################
  def status_line(self, relative_path):
    """Start of the file's status line, as posted by process_file() (the scan's message for it:
    "Processing: ...", "Overwriting: ..." or "Renaming: ... to ..."): " | Done" etc. are appended to it."""
    return (self.file_info.get(relative_path) or {}).get("msg") or f"Processing: {relative_path}"


  #############################################################################
  def post_status(self, message, replace=False, append_to=None, remove=None):
    """Queues a status message (any thread); process_gui_queue() shows it (see update_status)."""
    self.gui_queue.put(("status", message, {"replace": replace, "append_to": append_to, "remove": remove}))


  #############################################################################
  def post_bar(self, progress_bar, text=None, progress=None):
    """Queues a progress bar text/progress update (any thread)."""
    if text is not None:
      self.gui_queue.put(("text", progress_bar, text))
    if progress is not None:
      self.gui_queue.put(("progress", progress_bar, progress))


  #############################################################################
  def start_gui_pump(self):
    """Starts draining the GUI event queue on the main thread."""
    if self.gui_pump_id is None:
      self.gui_pump_id = self.master.after(GUI_PUMP_INTERVAL, self.process_gui_queue)


  #############################################################################
  def stop_gui_pump(self):
    """Stops the GUI event pump (main thread)."""
    if self.gui_pump_id is not None:
      try:
        self.master.after_cancel(self.gui_pump_id)
      except tk.TclError:
        pass
      self.gui_pump_id = None


  #############################################################################
  def process_gui_queue(self):
    """Main thread: applies the events posted by worker threads, then reschedules itself."""
    self.gui_pump_id = None
    if self._shutdown_event.is_set():
      return
    file_done = False
    all_done = False
    try:
      while True:
        try:
          event = self.gui_queue.get_nowait()
        except queue.Empty:
          break
        kind = event[0]
        if kind == "status":
          self.update_status(event[1], **event[2])
        elif kind == "progress":
          event[1].set_progress(event[2])
        elif kind == "text":
          event[1].set_display_text(event[2])
        elif kind == "prepare":
          event[1].prepare_new_file(event[2])
        elif kind == "redraw":
          event[1].draw_progress_bar()
        elif kind == "info":
          event[1].set_info(event[2])
        elif kind == "file_done":
          file_done = True
        elif kind == "worker_done":
          self.active_threads -= 1
          all_done = self.active_threads <= 0  # Events are FIFO: every earlier event was applied
        elif kind == "scan_done":
          if not self.on_scan_done(event[1]):
            return  # Nothing to process: finish_processing() already ran
      if not self.scanning:  # No total progress bar/totals while scanning
        self.update_total_progress(force=file_done)
      if all_done:
        self.finish_processing()
        return  # Nothing left to pump for this run
    except tk.TclError as e:
      logging.debug(f"GUI already closed, stopping GUI updates: {e}")
      return
    self.gui_pump_id = self.master.after(GUI_PUMP_INTERVAL, self.process_gui_queue)


  #############################################################################
  def kill_active_processes(self):
    """Terminates all active FFMPEG processes."""
    with self.processes_lock:
      for pid, process in self.active_processes.items():
        try:
          p = psutil.Process(pid)
          if p.status() != psutil.STATUS_ZOMBIE:
            p.kill()  # Force kill
        except psutil.NoSuchProcess:
          logging.warning(f"Process with PID {pid} not found, might have already finished.")
        except Exception as e:
          logging.error(f"Error killing process {pid}: {e}")
      self.active_processes.clear()


  #############################################################################
  def confirm_and_kill_process(self, progress_bar):
    """Confirms and kills a process, then starts the next file."""

    with self.processes_lock:
      pid = self.progress_bar_to_pid.get(progress_bar)
      if not pid:
        return

      filename = progress_bar.filename_var.get()
      try:
        p = psutil.Process(pid)

        # Check current pause state to avoid double-suspending on Windows
        was_paused = progress_bar.paused.get()
        if not was_paused:
          p.suspend()
          progress_bar.paused.set(True)
          progress_bar.draw_progress_bar()

        if messagebox.askyesno("Cancel Processing?", f"Are you sure you want to Cancel process for {filename}?"):
          # Flag first: the worker must see "cancelled" (not an error) as soon as ffmpeg exits
          progress_bar.cancelled.set(True)
          try:
            p.kill()
            # Wait for the process to terminate to release file locks
            p.wait(timeout=3)
          except psutil.NoSuchProcess:
            # Process already terminated, which is fine.
            pass
          except psutil.TimeoutExpired:
            logging.warning(f"Process {pid} did not terminate within the timeout.")

          progress_bar.draw_progress_bar()
          with self.processed_files_lock:
            self.cancelled_files += 1
          msg = f"Cancelled processing {filename}"
          logging.info(msg)
          self.update_status(msg)

          # The worker renames this file's partial output to '<name>_cancelled<ext>'

          # Remove the process from active tracking
          if pid in self.active_processes:
            del self.active_processes[pid]
          if progress_bar in self.progress_bar_to_pid:
            del self.progress_bar_to_pid[progress_bar]

          # The worker of this progress bar continues with the next queued file
        else:
          if not was_paused:
            p.resume()
            progress_bar.paused.set(False)
            progress_bar.draw_progress_bar()

      except psutil.NoSuchProcess:
        logging.warning(f"Process with PID {pid} not found for cancellation.")
      except Exception as e:
        logging.error(f"Error killing process {pid}: {e}")


  #############################################################################
  def update_taskbar_paused(self):
    """Taskbar button yellow while a file is paused (a cancelled file does not count), green otherwise."""
    self.taskbar.set_paused(any(bar.paused.get() and not bar.cancelled.get() for bar in self.progress_bars))


  #############################################################################
  def toggle_pause(self, progress_bar):
    """Toggles the paused state of a process."""
    with self.processes_lock:
      pid = self.progress_bar_to_pid.get(progress_bar)
      if not pid:
        return

      try:
        p = psutil.Process(pid)
        filename = progress_bar.filename_var.get()
        if not filename:
          # No file loaded yet; nothing to pause/resume in status
          return
        # The file's status line ("Processing: ...", "Overwriting: ..." or "Renaming: ...")
        status_key = self.status_line(progress_bar.relative_path or filename)
        if progress_bar.paused.get():
          p.resume()
          progress_bar.paused.set(False)
          logging.info(f"Resumed processing {filename}")
          paused_key = progress_bar.paused_filename or status_key
          progress_bar.paused_filename = None
          self.update_status("", append_to=paused_key, remove=" | Paused")
        else:
          p.suspend()
          progress_bar.paused.set(True)
          progress_bar.paused_filename = status_key
          logging.info(f"Paused processing {filename}")
          self.update_status(" | Paused", append_to=status_key)
        progress_bar.draw_progress_bar()  # Redraw to reflect color change
        self.next_time_left_update = 0.0  # Remaining times: paused ones go, continued ones come back
        self.update_taskbar_paused()
      except psutil.NoSuchProcess:
        logging.warning(f"Process with PID {pid} not found for pause/resume.")
      except Exception as e:
        logging.error(f"Error toggling pause for process {pid}: {e}")


###############################################################################
if __name__ == "__main__":
  root = tk.Tk()
  app = VideoProcessor(root)
  root.mainloop()
