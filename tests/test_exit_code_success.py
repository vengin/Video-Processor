"""A conversion succeeds only if ffmpeg exits with code 0 (a non-empty output is not enough)."""
from conftest import read_output


def test_nonzero_exit_is_an_error_even_with_output(make_app):
  env = make_app({"n_threads": 1})
  env.video("a_good.mp4")
  env.video("b_fail.mp4", exit_code=1)  # Leaves a non-empty partial output
  env.run()
  status = env.status()
  assert "2 Files Total: 1 Processed, 1 Errors" in status
  assert "b_fail.mp4" in status and "code 1" in status
  assert read_output(env.dst / "a_good.mp4")["complete"]
  assert not (env.dst / "b_fail.mp4").exists()  # Incomplete output removed


def test_exit_code_zero_is_success(make_app):
  env = make_app()
  env.video("a.mp4")
  env.run()
  assert "1 Files Total: 1 Processed" in env.status()
  assert "Error" not in env.status()
