"""The compression ratio only covers files that were converted successfully in this run."""
import re


def reported_ratio(status):
  m = re.search(r"Compression ratio ([0-9.]+)\.", status)
  return m and m.group(1)


def test_ratio_ignores_failed_files_and_their_old_outputs(make_app):
  env = make_app({"n_threads": 1, "overwrite_option": "Overwrite existing files"})
  good = env.video("a_good.mp4", pad="x" * 3000)
  env.video("b_fail.mp4", exit_code=1, pad="y" * 20000)
  (env.dst / "b_fail.mp4").write_text("z" * 50)  # Older output: kept, but not part of this run
  env.video("c_probe.mp4", probe_fail=True, pad="z" * 30000)
  env.run()
  expected = f"{good.stat().st_size / (env.dst / 'a_good.mp4').stat().st_size:.2f}"
  assert reported_ratio(env.status()) == expected, env.status()


def test_no_ratio_when_nothing_converted(make_app):
  env = make_app({"n_threads": 1, "overwrite_option": "Overwrite existing files"})
  env.video("a_fail.mp4", exit_code=1, pad="y" * 20000)
  (env.dst / "a_fail.mp4").write_text("z" * 50)
  env.run()
  assert "0 Processed" in env.status()
  assert reported_ratio(env.status()) is None, env.status()
