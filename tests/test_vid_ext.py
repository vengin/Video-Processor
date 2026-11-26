"""VID_EXT entries are real extensions: '.avi' files are processed, names merely ending in 'avi' are not."""
import video_processor as vp


def test_all_extensions_have_a_dot():
  assert all(ext.startswith(".") for ext in vp.VID_EXT)


def test_name_ending_in_avi_is_not_a_video(make_app):
  env = make_app()
  env.video("clip.avi")
  env.video("notes_avi")  # no extension
  env.run()
  assert (env.dst / "clip.avi").exists()
  assert not (env.dst / "notes_avi").exists()
  assert "1 Files Total: 1 Processed" in env.status()
