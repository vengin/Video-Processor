"""Skip: an output that appears after the scan (before its file is processed) makes that file
count as skipped (not as an error), and the existing file is left alone."""


def test_output_appearing_after_scan_is_skipped(make_app, monkeypatch):
  env = make_app({"n_threads": 1})
  env.video("a.mp4")
  env.video("b.mp4")
  original = env.app.start_process_files_threads

  def start_after_creating_output():
    (env.dst / "b.mp4").write_text("someone else's file")
    original()

  monkeypatch.setattr(env.app, "start_process_files_threads", start_after_creating_output)
  env.run()
  assert "2 Files Total: 1 Processed, 1 Skipped" in env.status(), env.status()
  assert "Error" not in env.status()
  assert (env.dst / "b.mp4").read_text() == "someone else's file"
