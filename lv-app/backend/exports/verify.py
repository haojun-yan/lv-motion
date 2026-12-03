"""Verify encoded video against the requested frame schedule."""
import json
from pathlib import Path
import sys


def verify_video(path, request):
    import math
    import subprocess
    from fractions import Fraction
    opts = request["output"]
    exe = Path(sys.executable).parent / "Library" / "bin" / "ffprobe.exe"
    command = [str(exe), "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
               "stream=codec_name,nb_read_frames,r_frame_rate,width,height", "-of", "json", str(path)]
    completed = subprocess.run(command, capture_output=True, text=True, timeout=120, check=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    stream = json.loads(completed.stdout)["streams"][0]
    expected = math.floor(opts["duration"] * opts["fps"] + .5)
    codec = "h264" if path.suffix.lower() == ".mp4" else "mjpeg"
    if ((stream["width"], stream["height"]) != (1300, 1000) or stream["codec_name"] != codec or
            Fraction(stream["r_frame_rate"]) != opts["fps"] or int(stream["nb_read_frames"]) != expected):
        raise ValueError("FFprobe could not verify the requested dimensions, codec, frame rate and frame count.")
