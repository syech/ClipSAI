import json
import os
import sys
import argparse
from faster_whisper import WhisperModel
import ollama
from pydantic import BaseModel, Field

# --- 1. DEFINISI SCHEMA ---
class Clip(BaseModel):
    reason: str = Field(description="Alasan kenapa ini FYP/Viral (misal: 'Hook kontroversial di 3 detik pertama')")
    score: int = Field(description="Skor viral 1-100")
    start_time: float = Field(description="Waktu mulai (detik)")
    end_time: float = Field(description="Waktu akhir (detik)")

class VideoAnalysis(BaseModel):
    clips: list[Clip] = Field(description="Daftar klip viral")

WHISPER_MODEL_SIZE = "medium" 
DEFAULT_OLLAMA_MODEL = "qwen2.5:14b"  

def process_video(video_path: str, ollama_model: str, num_clips: int):
    print(f"🔄 Memuat Faster-Whisper ({WHISPER_MODEL_SIZE}) ke RTX 3070...")
    model = WhisperModel(WHISPER_MODEL_SIZE, device="cuda", compute_type="float16")
    
    print("🎙️ Mentranskripsi audio...")
    segments, info = model.transcribe(video_path, beam_size=5, word_timestamps=True)
    
    word_level_transcript = []
    segment_transcript = ""
    for seg in segments:
        segment_transcript += f"[{seg.start:.2f}s - {seg.end:.2f}s] {seg.text.strip()}\n"
        for word in seg.words:
            word_level_transcript.append({
                "word": word.word.strip(),
                "start": round(word.start, 2),
                "end": round(word.end, 2)
            })

    print(f"🧠 Menganalisis dengan {ollama_model} (Mencari {num_clips} klip FYP)...")
    
    # --- PROMPT VIRAL HUNTER ---
    prompt = f"""
    Anda adalah Ahli Algoritma TikTok/Reels/Shorts. Tugas Anda mencari momen FYP (For You Page).
    Analisis transkrip ini dan temukan TEPAT {num_clips} momen dengan RETENSI TERTINGGI.
    
    KRITERIA WAJIB FYP:
    1. HARUS ada HOOK kuat di 3 detik pertama (pertanyaan provokatif, pernyataan kontroversial, atau fakta mengejutkan).
    2. Durasi WAJIB antara 15 hingga 59 DETIK. JANGAN lebih, JANGAN kurang.
    3. Cari emosi: Marah, Sedih, Ketawa, atau Plot Twist.
    4. Buang bagian pembuka yang bertele-tele. Langsung ke inti.
    5. Pastikan klip TIDAK SALING TUMPANG TINDIH (overlap) waktunya.

    TRANSKRIP:
    {segment_transcript}
    """

    response = ollama.chat(
        model=ollama_model, 
        messages=[{'role': 'user', 'content': prompt}],
        format=VideoAnalysis.model_json_schema(),
        options={"temperature": 0.4} # Sedikit lebih kreatif agar bisa cari banyak momen
    )
    
    ai_output = response['message']['content']
    
    try:
        analysis = VideoAnalysis.model_validate_json(ai_output)
        clips_data = [clip.model_dump() for clip in analysis.clips]
    except Exception as e:
        print(f"⚠️ Validasi Pydantic gagal: {e}")
        clips_data = []

    # --- HARD FILTER: PAKSA DURASI MAKSIMAL 60 DETIK ---
    final_clips = []
    for clip in clips_data:
        duration = clip['end_time'] - clip['start_time']
        if duration > 60:
            print(f"⚠️ AI berhalusinasi durasi ({duration:.1f}s). Memotong paksa menjadi 59s...")
            clip['end_time'] = clip['start_time'] + 59.0
        if duration < 10:
            print(f"⏭️ Melewati klip terlalu pendek ({duration:.1f}s)")
            continue
        final_clips.append(clip)

    project_state = {
        "source_video": os.path.basename(video_path),
        "duration": info.duration,
        "words": word_level_transcript,
        "ai_clips": final_clips
    }

    with open("project_state.json", "w", encoding="utf-8") as f:
        json.dump(project_state, f, indent=2, ensure_ascii=False)

    print(f"\n✅ SUKSES! Ditemukan {len(final_clips)} klip FYP potensial.")
    for i, clip in enumerate(final_clips, 1):
        dur = clip['end_time'] - clip['start_time']
        print(f"🔥 Klip {i} ({dur:.1f}s): {clip['reason']}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ClipSAI - Viral Clipper")
    parser.add_argument("input_file", type=str, help="Path file video/audio")
    parser.add_argument("--model", type=str, default=DEFAULT_OLLAMA_MODEL, help="Model AI")
    parser.add_argument("--num_clips", type=int, default=3, help="Jumlah klip yang ingin dicari (default: 3)")
    args = parser.parse_args()
    
    if not os.path.exists(args.input_file):
        print(f"❌ File '{args.input_file}' tidak ditemukan!")
        sys.exit(1)
    
    process_video(args.input_file, args.model, args.num_clips)