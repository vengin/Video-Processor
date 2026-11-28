"""The failed files are listed after the summary line (status window and log), one line each with a reason.

Skipped and cancelled files are not listed; without failures there is no list.
"""
import logging

from test_cancel import cancel_when, running


def failed_list(text):
  """Lines of the "Failed files (N):" block (header first), or [] if there is none."""
  lines = text.splitlines()
  for i, line in enumerate(lines):
    if line.startswith("Failed files ("):
      block = [line]
      for item in lines[i + 1:]:
        if not item.startswith("  "):
          break
        block.append(item)
      return block
  return []


def test_failed_files_are_listed_with_their_reasons(make_app, caplog):
  caplog.set_level(logging.INFO)
  env = make_app({"n_threads": 4})
  env.video("good.mp4")
  env.video("sub/fails.mp4", exit_code=1)
  (env.src / "broken.mkv").write_text("not a video", encoding="utf-8")
  env.run()

  status = env.status()
  block = failed_list(status)
  assert block == [
    "Failed files (2):",
    "  broken.mkv: ffprobe could not read the file",
    "  sub\\fails.mp4: ffmpeg exited with code 1: fake ffmpeg: conversion failed with code 1",
  ], status
  # Right after the summary line
  lines = status.splitlines()
  assert lines[lines.index(block[0]) - 1].startswith("3 Files Total: 1 Processed, 2 Errors")
  assert "\n".join(block) in caplog.messages  # Also logged (pytest captures the log records)


def test_no_list_without_failures(make_app, caplog):
  caplog.set_level(logging.INFO)
  env = make_app()
  env.video("a.mp4")
  env.run()
  env.run()  # Second run: skipped, not failed
  assert env.app.skipped_files == 1
  assert failed_list(env.status()) == []
  assert not any("Failed files" in m for m in caplog.messages)


def test_list_is_reset_for_every_run(make_app):
  env = make_app({"overwrite_option": "Overwrite existing files"})
  f = env.video("a.mp4", exit_code=1)
  env.run()
  assert failed_list(env.status())[0] == "Failed files (1):"
  f.unlink()
  env.video("a.mp4")  # Fixed: converts on the next run
  env.run()
  assert failed_list(env.status().split("Starting processing")[-1]) == []


def test_cancelled_files_are_not_listed(make_app):
  env = make_app({"n_threads": 1})
  env.video("a.mp4", exit_code=1)
  env.video("b.mp4", steps=40, step_delay=0.1)
  env.video("c.mp4")
  app = env.app
  cancel_when(env, lambda: running(app, "b.mp4"))
  env.run()
  assert app.cancel_requested
  assert failed_list(env.status()) == ["Failed files (1):",
                                       "  a.mp4: ffmpeg exited with code 1: fake ffmpeg: conversion failed with code 1"]
