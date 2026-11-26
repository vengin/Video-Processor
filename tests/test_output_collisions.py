"""Rename: output names are chosen once, at scan time, so two files never write the same output
(neither two workers racing for the same free name, nor a renamed output that is also a source's
own output name)."""
from conftest import read_output


def outputs(env):
  return sorted(p.name for p in env.dst.iterdir())


def test_renamed_output_does_not_collide_with_another_source(make_app):
  env = make_app({"overwrite_option": "Rename existing files", "n_threads": 2})
  (env.dst / "a.mp4").write_text("old")
  env.video("a.mp4")
  env.video("a(1).mp4")  # Its own output name is the first free rename of a.mp4
  env.run()
  assert "2 Files Total: 2 Processed" in env.status(), env.status()
  assert outputs(env) == ["a(1).mp4", "a(2).mp4", "a.mp4"]
  assert (env.dst / "a.mp4").read_text() == "old"
  inputs = {read_output(env.dst / n)["inputs"][0].rsplit("\\", 1)[-1] for n in ("a(1).mp4", "a(2).mp4")}
  assert inputs == {"a.mp4", "a(1).mp4"}


def test_parallel_renames_get_distinct_names(make_app):
  env = make_app({"overwrite_option": "Rename existing files", "n_threads": 4})
  for i in range(4):
    (env.dst / f"v{i}.mp4").write_text("old")
    (env.dst / f"v{i}(1).mp4").write_text("old")
    env.video(f"v{i}.mp4", steps=6)
  env.run()
  assert "4 Files Total: 4 Processed" in env.status(), env.status()
  for i in range(4):
    assert read_output(env.dst / f"v{i}(2).mp4")["complete"]
