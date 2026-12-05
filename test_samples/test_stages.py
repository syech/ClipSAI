# -*- coding: utf-8 -*-
"""Smoke test pipeline audio: sub-progress, heartbeat ticker, transkripsi paralel.

Jalankan dari ROOT PROJECT:
    python test_samples/test_stages.py

Sampel: output_clips/clips/20261206_0142_audio_Dakwah_ea0a3749/master_audio.mp3
(24 mnt, 34 MB, hasil cleaning — bisa langsung jadi input kedua stage).
Kriteria lolos:
  1. Sub-progress cleaning muncul berurutan (denoise -> VAD -> filler -> concat).
  2. Transkripsi paralel: chunk 1/N..N/N berurutan + event heartbeat tiap ~25 s.
  3. Tak ada jeda antar event > 40 s selama transkripsi (ticker hidup).
Durasi: ~3-5 menit (GPU). Butuh CUDA + model whisper (medium) sudah tersedia.
"""
import sys, os, time, tempfile

# Konsol Windows default cp1252 — emoji di log akan crash tanpa ini.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "backend"))
os.chdir(ROOT)

import app  # noqa: E402

SAMPLE = os.path.join(
    ROOT, "output_clips", "clips",
    "20261206_0142_audio_Dakwah_ea0a3749", "master_audio.mp3",
)

events = []
T0 = [0.0]

def cb(frac, desc):
    t = round(time.time() - T0[0], 1)
    events.append((t, round(float(frac), 3), desc))
    print(f"  [{t:7.1f}s] {frac:5.0%} {desc}", flush=True)

print("== STAGE 1: clean_audio_full (denoise + VAD + filler + concat) ==")
T0[0] = time.time()
ok = app.clean_audio_full(SAMPLE, tempfile.mktemp(suffix=".mp3"),
                          job_id="TEST", language="id", progress_cb=cb)
assert ok, "clean_audio_full gagal"

print("== STAGE 2: transcribe_audio_full (lokal / paralel) ==")
events.clear()
T0[0] = time.time()
_transcript, words = app.transcribe_audio_full(SAMPLE, "id", job_id="TEST", progress_cb=cb)
dur = app.get_video_duration(SAMPLE)
assert words, "transkripsi menghasilkan 0 kata"
starts = [w["start"] for w in words]
assert min(starts) >= 0 and max(starts) <= dur + 5, f"word start keluar rentang: {min(starts)}..{max(starts)}"

# Cek ticker: jeda antar event progress tak boleh > 40 s.
times = [e[0] for e in events]
big = [(a, b) for a, b in zip(times, times[1:]) if b - a > 40]
assert not big, f"ticker mati — jeda >40s: {big}"

print(f"OK: {len(words)} kata, durasi {dur:.0f}s, {len(events)} event, jeda>40s: {big}")
print("TEST COMPLETE")
