"""One recorded chapter as a stand-alone video with its voice-over, the music bed and subtitles (the same mix as assemble.py).

    python3 demo/assemble_short.py <chapter> <output-dir> [<file name without extension>]

Needs demo/out/<chapter>.mp4 + .json (node demo/record.js <chapter>) and the narration files in demo/out/vo."""
import json
import os
import subprocess
import sys
import wave

import numpy as np

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
VO_SR, LEAD = 24000, 0.3
name, dest = sys.argv[1], sys.argv[2]
base = sys.argv[3] if len(sys.argv) > 3 else name
os.makedirs(dest, exist_ok=True)
run = lambda *a: subprocess.run(a, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)   # noqa: E731
video = os.path.join(OUT, name + ".mp4")
meta = json.load(open(os.path.join(OUT, name + ".json")))
total = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video]).decode())

buf = np.zeros(int((total + 2) * VO_SR), dtype=np.float32)
for c in meta.get("cues", []):
    with wave.open(c["file"]) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
    i = int((c["t"] + LEAD) * VO_SR)
    buf[i:i + len(x)] += x[:len(buf) - i]
voice = os.path.join(OUT, name + "-voice.wav")
with wave.open(voice, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(VO_SR)
    w.writeframes((np.clip(buf, -1, 1) * 32767).astype("<i2").tobytes())
music = os.path.join(OUT, name + "-music.wav")
run(sys.executable, os.path.join(os.path.dirname(OUT), "music.py"), str(total + 1), music)
out = os.path.join(dest, base + ".mp4")
run("ffmpeg", "-y", "-i", video, "-i", music, "-i", voice, "-filter_complex",
    "[1:a]volume=0.6[m];[2:a]aformat=sample_rates=44100:channel_layouts=stereo,asplit=2[v1][v2];"
    "[m][v2]sidechaincompress=threshold=0.01:ratio=10:attack=15:release=450[duck];"
    "[duck][v1]amix=inputs=2:duration=first:normalize=0[mix];[mix]loudnorm=I=-16:TP=-1.5:LRA=11[a]",
    "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out)
ts = lambda s: f"{int(s // 3600):02d}:{int(s % 3600 // 60):02d}:{int(s % 60):02d},{int(s % 1 * 1000):03d}"   # noqa: E731
with open(os.path.join(dest, base + ".srt"), "w", encoding="utf-8") as f:
    for i, c in enumerate(meta.get("cues", []), 1):
        f.write(f"{i}\n{ts(c['t'] + LEAD)} --> {ts(c['t'] + LEAD + c['dur'])}\n{c['text'].replace('**', '')}\n\n")
print(f"{out}: {total:.0f} s, {len(meta.get('cues', []))} narrated sentences")
