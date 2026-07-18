import json
import os
import subprocess

INPUT_VIDEO = "test_video.mp4"  # Akan di-override oleh argumen
STATE_FILE = "project_state.json"
OUTPUT_DIR = "output_clips"

def debug_cutter():
    # 1. Cek File Input
    if not os.path.exists(STATE_FILE):
        print(f" FATAL: File '{STATE_FILE}' tidak ditemukan. Jalankan core_engine.py dulu!")
        return

    # 2. Baca State untuk mendapatkan nama file sumber
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)
    
    input_video = state.get("source_video", INPUT_VIDEO)
    
    if not os.path.exists(input_video):
        print(f"❌ FATAL: File video '{input_video}' tidak ditemukan di folder ini!")
        return

    # 3. Cek Durasi Asli Video (Mencegah AI Hallucination)
    print(f"🔍 Mengecek durasi asli video '{input_video}'...")
    probe_cmd = ['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=noprint_wrappers=1:nokey=1', input_video]
    try:
        result = subprocess.run(probe_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        actual_duration = float(result.stdout.strip())
        print(f"✅ Durasi asli video: {actual_duration:.2f} detik.\n")
    except Exception as e:
        print(f"⚠️ Gagal cek durasi video. Melanjutkan tanpa cek...")
        actual_duration = 99999

    # 4. Buat Folder Output
    if not os.path.exists(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)
        print(f"📁 Folder '{OUTPUT_DIR}' dibuat.\n")

    clips = state.get("ai_clips", [])
    print(f"📋 Ditemukan {len(clips)} klip dari AI. Memulai pemotongan...\n")

    # 5. Proses Potong (TANPA MENYEMBUNYIKAN ERROR)
    for i, clip in enumerate(clips, 1):
        start = clip["start_time"]
        end = clip["end_time"]
        reason = clip.get("reason", "tanpa_alasan")
        duration = end - start

        print(f"--- Memproses Klip {i} ---")
        print(f"Reason: {reason}")
        print(f"Timestamp: {start}s -> {end}s (Durasi: {duration:.2f}s)")

        # Validasi Durasi & Batas Video
        if duration < 3.0:
            print("⏭️ Dilewati: Durasi terlalu pendek (< 3 detik).\n")
            continue
        if start >= actual_duration or end > actual_duration:
            print(f"⏭️ Dilewati: Timestamp melewati durasi asli video ({actual_duration}s). AI berhalusinasi!\n")
            continue

        # Siapkan nama file
        safe_reason = "".join(c for c in reason if c.isalnum() or c in (' ', '_')).rstrip()[:30]
        output_path = os.path.join(OUTPUT_DIR, f"clip_{i}_{safe_reason}.mp4")

        # Perintah FFmpeg (DIBUAT VERBOSE/TERBUKA)
        command = [
            "ffmpeg", "-y", 
            "-ss", str(start), 
            "-i", input_video, 
            "-to", str(end), 
            "-c:v", "libx264", "-preset", "fast", 
            "-c:a", "aac",
            output_path
        ]

        print("⚙️ Menjalankan FFmpeg...")
        # HAPUS capture_output=True agar error FFmpeg muncul di layar!
        result = subprocess.run(command, text=True) 
        
        if result.returncode == 0:
            print(f"✅ SUKSES! File tersimpan di: {output_path}\n")
        else:
            print(f"❌ GAGAL! FFmpeg mengembalikan error. Lihat log di atas.\n")

if __name__ == "__main__":
    debug_cutter()