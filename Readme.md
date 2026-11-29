# Video Compression Processor

A Python GUI application for video files batch processing, with compression and tempo (speed) change, to reduce file size. The application uses FFmpeg (and FFprobe) for video processing in multi-threading mode and supports multiple video formats.

![Video Compression Processor while processing: per-file and overall progress with remaining time](./docs/Video-Compression-Processor(GUI).png)

## Features

- Video compression
- Batch processing with multi-threading support
- Change video files tempo (with preserving the pitch)
- Supports multiple video formats (MP4, MKV, AVI, WEBM, FLV, WMV, TS); videos without an audio track too
- WebM files stay WebM: the H.264 presets encode them with VP9 and Opus (see [WebM](#webm))
- Automatic FPS adjustment for Tempo > 1 to keep output smooth (e.g. 24 fps at Tempo 1.5 becomes 36 fps)
- Manual FPS override via FPS checkbox + FPS entry
- Subtitles and chapters are kept and retimed to the new tempo (see [Subtitles and chapters](#subtitles-and-chapters))
- Dynamic progress tracking for individual files and overall progress, based on processed time feedback from FFMPEG
- Remaining time for every file being converted and for the whole run (optional, see [Progress and remaining time](#progress-and-remaining-time))
- **Cancel** button: stops the run, keeps the finished files
- List of the failed files with the reasons at the end of a run (see [Summary](#summary))
- File processsing Cancelation🔴 (left double-click) or Pausing🟡 / Resuming🟢 (right-click)
- Optional preserving of the original modification time
- Configurable file overwrite behavior (Skip/Overwrite/Rename)
- Unicode (e.g. Cyrillic) file names, also in the log file (UTF-8)
- Resizable window; its size and position (also maximized) are remembered between sessions
- Settings persistence between sessions (saves its configuration in a config file)

## Requirements

- Python 3.x
- FFmpeg and FFprobe executables
- Python packages:
  - tkinter (usually comes with Python)
  - configparser
  - psutil

## Installation

1. Ensure Python 3.x is installed on your system
2. Download and install FFmpeg (with FFprobe)
3. Download `video_processor.py` and run it

## Configuration

The application saves its configuration in `video_processor_config.ini`. This file is always resolved relative to the directory where the script is located.

The configuration includes:
- **FFmpeg path**: This must be an **absolute path** to the FFmpeg executable. If there is no ffmpeg at this path, an ffmpeg found on the `PATH` (with ffprobe next to it) is used instead, and the status window says so.
- Last used input (source) and output (destination) directories
- Tempo value, Adjust FPS and FPS settings
- Number of processing threads
- Overwrite options
- Encoding preset and the Preset3: Custom options
- Preserve original modification time and Show remaining time preferences
- Window size and position (`window_geometry`) and whether it is maximized (`window_state`). If the saved position is on no monitor any more (e.g. a monitor was disconnected), the window opens at the default position with the saved size

The configuration is saved when the application is closed. To edit `video_processor_config.ini` by hand (e.g. the FFmpeg path, which has no field in the window), close the application first; otherwise it writes its own values back when it closes.

## Usage

1. **Set FFmpeg path**: Provide the absolute path to your FFmpeg executable.
2. **Select Source/Destination Directories**:
   - Both **absolute** and **relative paths** are supported for source and destination directories.
   - Relative paths are resolved starting from the directory where the script itself is located.
3. Adjust tempo value (0.1-2.0, where 1.0 is normal speed)
4. Enable "Adjust FPS" when Tempo > 1 to keep the output smooth by increasing FPS proportionally (for example, 24 fps @ Tempo 1.5 -> 36 fps)
5. Choose number of processing threads (1-16); the number of logical processors of the PC is shown next to it
6. Select file overwrite behavior:
   - Skip existing files
   - Overwrite existing files
   - Rename existing files
7. Select Encoding Preset (Slow, Fast, or Custom)
8. Optionally enable "Preserve Original Modification Time" and "Show remaining time"
9. Click "Run" to start processing
10. Optionally click "Cancel" to stop the run, or pause/cancel single files (see [Interaction](#interaction))

The settings are taken when "Run" is clicked: changing them during a run affects the next run only ("Show remaining time" is locked until the run ends).

## Summary

When a run ends, the status window shows a summary line, e.g. `12 Files Total: 9 Processed, 1 Skipped, 2 Errors in 3 min 5 sec. Compression ratio 4.20.` If files failed, they are listed below it in name order, each with the reason (ffmpeg's error message or the application's own), e.g.:

```
Failed files (2):
  broken.mkv: ffprobe could not read the file
  sub\lecture 07.mp4: ffmpeg exited with code 1: Invalid data found when processing input
```

Skipped and cancelled files are not listed. The summary and the list are also written to the log file.

## Progress and remaining time

Each thread has its own progress bar showing the file it converts; the overall progress bar shows the progress of the whole run (by video duration) and the number of finished files.

With **Show remaining time** enabled (default), every progress bar shows the remaining time at its right edge: the time until that file is finished, and on the overall bar the time until the whole run is finished. The times are simple estimates from the encoding speed measured over the last few seconds:
- a file: its remaining video / its own recent speed
- overall: once every file left is converting and shows its own time, the longest file time (with one file left, exactly its time); before that (files waiting, or a file that just started): all remaining video / the recent speed of all files together (but at least the longest file time)

Speed changes are not predicted (e.g. files getting faster when other files finish, which depends on the CPU): the times follow them within a few seconds. A file's time appears about 3 seconds after it starts; the overall time, once shown, stays until the run is finished. The times change once a second and are rounded up: a file shows at least 0:01 until it is finished. A paused file shows no remaining time, and neither does the overall bar while a file is paused; after a pause the file's speed is measured again (its time is back about 3 seconds later). With the option disabled, nothing is calculated.

## Interaction

- **Cancel button** (next to "Run", enabled while processing): after confirmation stops the whole run. Finished files are kept; files being converted (also paused ones) are stopped and their unfinished outputs deleted (their progress bars turn red: "Cancelled: ..."); waiting files are not started. A later run with "Skip existing files" continues with the files that were not finished.
- **Pause/Resume**: Right-click on a file progress bar in processing list to Pause🟡 or Resume🟢 its processing.
- **Cancel one file**: Double-click on a file progress bar in processing list to Cancel🔴 its processing. Its partial output is kept as `<name>_cancelled<ext>`, and the next waiting file starts on that bar.

![Video Compression Processor: a paused file (yellow) and a cancelled file (red)](./docs/Video-Compression-Processor_Pause-Cancel(GUI).png)

| File Processing Status      | Progress Bar Color      |
| ------------- | ------------- |
| Normal processing; Resumed; next after Canceled | 🟢 Green |
| Paused (right-click); or when "Cancel Processing?" message box is shown after a left double-click | 🟡 Yellow |
| Canceled (and there are no next files to schedule); stopped by the Cancel button | 🔴 Red |

## Processing Options

- **Encoding Presets**:
  - **Preset1: Slow**: High efficiency AV1 encoding (`libaom-av1`, CRF 30) configured for smaller file sizes.
  - **Preset2: Fast**: Faster H.264 encoding (`libx264`, fast preset, CRF 25) configured for speed.
  - **Preset3: Custom**: Fully customizable H.264 encoding where you can change core FFMPEG options (more details in [Preset3: Custom](#preset3-custom)).
- **Tempo**: Value between 0.1 and 2.0
  - < 1.0: Slower playback
  - 1.0: Normal speed
  - \> 1.0: Faster playback
- **Threads**: 1-16 concurrent processing threads ("N Logical Processors" next to it shows how many the CPU can run at once)
- **Adjust FPS**: when enabled and Tempo > 1, the output framerate is increased proportionally to avoid jerkiness (e.g. 24 → 36 fps at 1.5× speed)
- **FPS**: enable the FPS checkbox to set a specific output framerate via the FPS entry
- **Preserve Original Modification Time**: If checked, each output file gets the modification time of its source file
- **Show remaining time**: If checked (default), the progress bars show the remaining time (see [Progress and remaining time](#progress-and-remaining-time))
- **Overwrite Options**:
  - Skip: Preserve existing files
  - Overwrite: Replace existing files
  - Rename: Add number suffix to new files

## FFMPEG parameters

The FFMPEG command used for **Preset1: Slow compression (without tempo)** is the following:

```
# Cmd example:
# ffmpeg.exe -i i.mp4 -filter:v setpts=0.66666667*PTS,scale=640:360 -filter:a atempo=1.5 -vf scale=640:360 -pix_fmt yuv420p -c:v libaom-av1 -b:v 70k -crf 30 -cpu-used 8 -row-mt 1 -g 240 -aq-mode 0 -c:a aac -b:a 80k o.mp4 -y -progress pipe:1 -nostats -hide_banner -loglevel error
ffmpeg_command = [
  str(self.ffmpeg_path.get()),
  # General options
  "-i", src_file_path,            # Input file
  # Filter options
  "-vf", "scale=640:360",         # Video filter for scaling
  "-pix_fmt", "yuv420p",          # Pixel format for compatibility
  # Video options
  "-c:v", "libaom-av1",           # Video codec: AV1
  "-b:v", "70k",                  # Video bitrate
  "-crf", "30",                   # Constant Rate Factor (quality)
  "-row-mt", "1",                 # Enable row-based multithreading
  "-g", "240",                    # Group of pictures (GOP) size
  "-aq-mode", "0",                # Adaptive quantization mode
  # Audio options
  "-c:a", "aac",                  # Audio codec: AAC
  "-b:a", "80k",                  # Audio bitrate
  # Output options
  dst_file_path,
  "-y",                           # Force overwrite output file
  # Progress reporting
  "-progress", "pipe:1",          # Pipe progress to stdout
  "-nostats",                     # Disable default stats output
  # Logging options
  "-hide_banner",                 # Hide FFmpeg banner
  "-loglevel", "error",           # Set log level to error
]
```

When **Tempo** is used (Tempo != 1), additional parameters are added:

```
# If tempo is not 1, we need to adjust both video and audio streams
# For video files we need to use tempo value for audio stream and PTS=1/tempo for video
PTS = 1 / self.tempo.get() # PTS is 1/tempo
ffmpeg_tempo_params = [
  "-filter:v", f"setpts={PTS:.8f}*PTS,scale=640:360", # Video filter for changing speed and scaling
  "-filter:a", f"atempo={self.tempo.get()}",          # Audio filter for changing tempo
]
# Replace ["-vf", "scale=640:360"], use single combined video filter
# Cmd example:
# ffmpeg.exe -i i.mp4 -filter:v setpts=0.66666667*PTS,scale=640:360 -filter:a atempo=1.5 -vf scale=640:360 -pix_fmt yuv420p -c:v libaom-av1 -b:v 70k -crf 30 -cpu-used 8 -row-mt 1 -g 240 -aq-mode 0 -c:a aac -b:a 80k o.mp4 -y -progress pipe:1 -nostats -hide_banner -loglevel error
ffmpeg_command[3:5] = ffmpeg_tempo_params
```

ffmpeg writes into a temporary `<name>.part<ext>` file in the destination folder, which is renamed to `<name><ext>` only when ffmpeg succeeds (exit code 0). A failed or stopped conversion leaves no partial output with the final name, so "Skip existing files" never skips it on the next run.

### WebM

WebM can only hold VP8/VP9/AV1 video, Opus/Vorbis audio and WebVTT subtitles. For `.webm` files the H.264 presets (Preset2: Fast and Preset3: Custom) therefore encode the video with VP9 (`libvpx-vp9`, `-b:v 0` constant quality); the CRF is converted to the VP9 scale (e.g. CRF 23 becomes 31) and the `-preset` to VP9's `-cpu-used` speed. Audio is encoded with Opus (all presets). VP9 encodes slower than H.264.

## Subtitles and chapters

With a tempo other than 1:
- **Text subtitles** (SRT, ASS/SSA, ...) are extracted, retimed to the new tempo and added back (MP4: `mov_text`, WebM: WebVTT, other containers: unchanged format).
- **Image subtitles** (PGS, DVD, DVB) are kept in MKV outputs, with their start times rescaled by ffmpeg (`-itsscale`); their display durations are not rescaled. Other containers cannot hold them, so they are dropped, with a note in the status window.
- **Chapters** keep their source times in ffmpeg's output, so the application passes them with their times divided by the tempo as a temporary FFMETADATA input (`-map_metadata 0 -map_chapters N`); the other metadata comes from the source.

Temporary subtitle and chapter files are always removed.

## Logging

The application logs processing details and errors to `video_processor.log` file ('INFO' or 'DEBUG' modes). The log file is written in UTF-8, so non-ASCII (e.g. Cyrillic) file names appear as they are.

## Preset3: Custom

**Preset3: Custom**: Fully customizable H.264 encoding where you can chose the core FFMPEG options:
- **-preset** option: from `ultrafast` to `placebo`
- **-tune** option (optional): `film`, `animation`, `grain`, `stillimage`, `psnr`, `ssim`, `fastdecode`, `zerolatency`
- **Constant Rate Factor (CRF)**: range 10-51
- **Fixed Height**: Set `fixed height` for output video, automatically calculating `VF Scale` parameter for each video (GUI `Video Filter (VF) Scale` is ignored)
- **Video Filter (VF) Scale**: range 0.25-1.0
- **Audio Bitrate (-b:a)**: e.g. 64k, 96K, 1M
![Video Compression Processor - Preset3: Custom](./docs/Video-Compression-Processor_Preset3-Custom(GUI).png)
