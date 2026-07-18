"""
ClipSAI Pro - AI Viral Video Clipper (Fully Optimized & High-Retention Version)
Content-Aware Processing untuk Dakwah, Podcast, dan Lainnya dengan Smart Chunking
"""

import gradio as gr
import os
import json
import subprocess
import yaml
import logging
import gc
from pathlib import Path
from typing import List, Tuple, Dict
from faster_whisper import WhisperModel
import ollama
from pydantic import BaseModel, Field
import yt_dlp

# --- CONFIGURE LOGGING ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('clipsai.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# --- CONFIGURATION LOADING ---
CONFIG_PATH = Path(__file__).parent / "config.yaml"
with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
    config = yaml.safe_load(f)

WHISPER_MODEL_SIZE = config['ai']['whisper_model']
DEFAULT_OLLAMA_MODEL = config['ai']['ollama_model']
TEMPERATURE = float(config['ai']['temperature'])
OUTPUT_DIR = Path(config['app']['output_dir'])
STATE_FILE = "project_state.json"

# --- CONTENT TYPE PROFILES (VIRAL LOGIC TUNED) ---
CONTENT_PROFILES = {
    "Dakwah": {
        "chunk_size": 10000,      
        "overlap_lines": 5,
        "face_interval": 25,      
        "smoothing": 0.02,        
        "clips_per_chunk": 2,     
        "prompt_style": "dakwah",
        "min_duration": 25,
        "max_duration": 90,
        "instruction": "Cari momen 'Klimaks Spiritual' atau 'Storytelling Menyentuh Hati'. Hook 3 detik pertama harus langsung berupa kutipan tegas atau kalimat bermakna dalam. Hindari salam pembuka panjang."
    },
    "Podcast": {
        "chunk_size": 7000,       
        "overlap_lines": 8,
        "face_interval": 10,      
        "smoothing": 0.04,        
        "clips_per_chunk": 2,     
        "prompt_style": "podcast",
        "min_duration": 15,
        "max_duration": 60,
        "instruction": "Cari momen 'High-Conflict', 'Pernyataan Kontroversial', atau 'Plot Twist Kejutan'. Langsung potong ke bagian inti perdebatan panas tanpa menyertakan tawa basa-basi di awal klip."
    },
    "Lainnya": {
        "chunk_size": 8500,       
        "overlap_lines": 6,
        "face_interval": 15,
        "smoothing": 0.03,
        "clips_per_chunk": 2,
        "prompt_style": "general",
        "min_duration": 15,
        "max_duration": 60,
        "instruction": "Cari momen 'Golden Nugget' atau 'Edukasi Solutif Tempo Cepat'. Kalimat awal wajib berupa pernyataan pemancing masalah yang membuat audiens penasaran (High Retention Hook)."
    }
}

# --- GLOBAL MODEL LOADING ---
logger.info(f"Loading Whisper model ({WHISPER_MODEL_SIZE}) to GPU...")
try:
    whisper_model = WhisperModel(WHISPER_MODEL_SIZE, device="cuda", compute_type="float16")
    logger.info("✅ Whisper model loaded to GPU successfully")
except Exception as e:
    logger.warning(f"Failed to load to GPU: {e}. Falling back to CPU.")
    whisper_model = WhisperModel(WHISPER_MODEL_SIZE, device="cpu", compute_type="int8")

# --- AI SCHEMA (MENCEGAH HALUSINASI DENGAN INDEKS ID) ---
class ClipAnalysis(BaseModel):
    reason: str = Field(description="Analisis psikologi audiens mengapa momen ini FYP")
    score: int = Field(description="Skor viralitas potensial total 1-100")
    start_segment_id: int = Field(description="ID segmen awal dari transkrip chunk yang diberikan")
    end_segment_id: int = Field(description="ID segmen akhir dari transkrip chunk yang diberikan")

class VideoAnalysis(BaseModel):
    clips: List[ClipAnalysis] = Field(description="Daftar potongan momen terbaik")

def format_time(seconds: float) -> str:
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    centiseconds = int((seconds - int(seconds)) * 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{centiseconds:02d}"

# --- SMART CHUNKING SYSTEM (FIXED & STRIPPED TOKEN) ---
class SmartChunkProcessor:
    """Memproses berkas transkrip secara terfragmentasi untuk kestabilan token LLM."""
    def __init__(self, max_chars: int, overlap_lines_count: int):
        self.max_chars = max_chars
        self.overlap_lines_count = overlap_lines_count
        
    def split_segments(self, segments_list: List) -> List[Dict]:
        chunks = []
        current_chunk_segments = []
        current_chars = 0
        
        for idx, seg in enumerate(segments_list):
            clean_text = seg.text.strip()
            if not clean_text:
                continue
            
            line_str = f"ID_{idx}: {clean_text}\n"
            if current_chars + len(line_str) > self.max_chars and current_chunk_segments:
                chunks.append({
                    "segments": current_chunk_segments
                })
                # Membuat overlap berbasis baris kalimat terakhir demi menjaga konteks narasi
                current_chunk_segments = current_chunk_segments[-self.overlap_lines_count:]
                current_chars = sum(len(f"ID_{s['id']}: {s['text']}\n") for s in current_chunk_segments)
                
            current_chunk_segments.append({
                "id": idx,
                "text": clean_text,
                "start": seg.start,
                "end": seg.end
            })
            current_chars += len(line_str)
            
        if current_chunk_segments:
            chunks.append({"segments": current_chunk_segments})
            
        return chunks

    def analyze_chunk(self, chunk: Dict, chunk_num: int, total_chunks: int, 
                      num_clips: int, profile: Dict) -> List[Dict]:
        logger.info(f"Menganalisis fragmentasi transkrip chunk {chunk_num}/{total_chunks}...")
        
        # Susun transkrip bersih khusus untuk prompt AI
        transcript_prompt = "".join([f"ID_{s['id']}: {s['text']}\n" for s in chunk['segments']])
        
        system_instruction = f"""Anda adalah Kurator Konten Shorts/TikTok berskala Internasional.
Tugas Anda mencari bagian video terbaik yang DIJAMIN memicu interaksi tinggi dan FYP berdasarkan petunjuk profil:
{profile['instruction']}

ATURAN UTAMA:
1. Anda WAJIB merujuk penuh pada rentang 'start_segment_id' dan 'end_segment_id' yang tersedia di teks transkrip. Jangan mengarang ID di luar teks.
2. Klip terpilih wajib berdurasi padat, memiliki retensi tinggi, dan tanpa ada kalimat pembuka basa-basi.
3. Kembalikan data mutlak dalam skema JSON yang valid."""

        prompt = f"""Temukan maksimal {num_clips} momen terbaik dari transkrip berindeks di bawah ini.
        
TRANSKRIP (Chunk {chunk_num}/{total_chunks}):
{transcript_prompt}
"""
        try:
            response = ollama.chat(
                model=DEFAULT_OLLAMA_MODEL,
                messages=[
                    {'role': 'system', 'content': system_instruction},
                    {'role': 'user', 'content': prompt}
                ],
                format=VideoAnalysis.model_json_schema(),
                options={"temperature": TEMPERATURE, "num_ctx": 8192}
            )
            
            analysis = VideoAnalysis.model_validate_json(response['message']['content'])
            valid_clips = []
            
            # Konversi balik dari ID Segmen ke Timestamp Asli secara aman
            chunk_ids = [s['id'] for s in chunk['segments']]
            segment_lookup = {s['id']: s for s in chunk['segments']}
            
            for clip in analysis.clips:
                s_id = clip.start_segment_id
                e_id = clip.end_segment_id
                
                if s_id in segment_lookup and e_id in segment_lookup:
                    if s_id > e_id:
                        s_id, e_id = e_id, s_id
                        
                    start_time = segment_lookup[s_id]['start']
                    end_time = segment_lookup[e_id]['end']
                    duration = end_time - start_time
                    
                    if profile['min_duration'] <= duration <= profile['max_duration']:
                        valid_clips.append({
                            "reason": clip.reason,
                            "score": clip.score,
                            "start_time": round(start_time, 2),
                            "end_time": round(end_time, 2)
                        })
            return valid_clips
        except Exception as e:
            logger.error(f"❌ Fragmentasi analisis AI pada chunk {chunk_num} gagal: {e}")
            return []

# --- MAIN AUTOMATION PIPELINE ---
def process_clip_pipeline(url_or_file: str, num_clips: int, content_type: str, 
                         progress=gr.Progress()) -> Tuple[str, List[str]]:
    
    if not url_or_file:
        return "❌ Masukkan link YouTube URL atau unggah file video Anda.", []
    
    profile = CONTENT_PROFILES.get(content_type, CONTENT_PROFILES["Lainnya"])
    OUTPUT_DIR.mkdir(exist_ok=True)
    source_file = None
    
    # --- STAGE 1: DOWNLOAD ---
    progress(0.05, desc="📥 Mengunduh aset video...")
    if isinstance(url_or_file, str) and url_or_file.startswith("http"):
        source_file = str(OUTPUT_DIR / "yt_downloaded_target.mp4")
        if os.path.exists(source_file):
            os.remove(source_file)
            
        ydl_opts = {
            'format': 'bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b',
            'merge_output_format': 'mp4',
            'outtmpl': source_file,
            'quiet': True,
            'no_warnings': True
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url_or_file])
            logger.info("✅ Proses download video YouTube selesai.")
        except Exception as e:
            return f"❌ Proses download gagal: {str(e)}", []
    else:
        source_file = url_or_file.name if hasattr(url_or_file, 'name') else str(url_or_file)
        
    if not os.path.exists(source_file):
        return "❌ File sumber video utama tidak ditemukan!", []
    
    # --- STAGE 2: TRANSCRIPTION (WHISPER) ---
    progress(0.15, desc="🎙️ Melakukan transkripsi audio per kata...")
    try:
        segments, info = whisper_model.transcribe(source_file, beam_size=5, word_timestamps=True)
        word_level_transcript = []
        segments_list = []
        
        for seg in segments:
            if not seg.text.strip():
                continue
            segments_list.append(seg)
            for word in seg.words:
                word_level_transcript.append({
                    "word": word.word.strip(),
                    "start": round(word.start, 2),
                    "end": round(word.end, 2)
                })
        logger.info(f"Transkripsi sukses. Total terkumpul {len(segments_list)} kalimat.")
    except Exception as e:
        return f"❌ Proses transkripsi AI gagal: {str(e)}", []
    
    # --- STAGE 3: SMART CHUNKING VIA INDEX REFERENCE ---
    chunk_processor = SmartChunkProcessor(
        max_chars=profile['chunk_size'],
        overlap_lines_count=profile['overlap_lines']
    )
    chunks = chunk_processor.split_segments(segments_list)
    logger.info(f"Transkrip berhasil dipecah menjadi {len(chunks)} chunks.")
    
    all_clips_data = []
    for i, chunk in enumerate(chunks):
        chunk_progress = 0.25 + (0.40 * (i / len(chunks)))
        progress(chunk_progress, desc=f"Menganalisis segmen klip {i+1}/{len(chunks)}...")
        
        clips_from_chunk = chunk_processor.analyze_chunk(
            chunk=chunk,
            chunk_num=i+1,
            total_chunks=len(chunks),
            num_clips=profile['clips_per_chunk'],
            profile=profile
        )
        all_clips_data.extend(clips_from_chunk)
        gc.collect()
        
    # --- STAGE 4: MERGE & DE-DUPLICATION ENGINE ---
    all_clips_data.sort(key=lambda x: x.get('score', 0), reverse=True)
    unique_clips = []
    
    for clip in all_clips_data:
        is_duplicate = False
        for existing in unique_clips:
            overlap_start = max(clip['start_time'], existing['start_time'])
            overlap_end = min(clip['end_time'], existing['end_time'])
            overlap_duration = overlap_end - overlap_start
            
            clip_dur = clip['end_time'] - clip['start_time']
            if overlap_duration > 0 and (overlap_duration / clip_dur) > 0.4:
                is_duplicate = True
                break
        if not is_duplicate:
            unique_clips.append(clip)
            
    final_clips = unique_clips[:num_clips]
    if not final_clips:
        return "⚠️ Tidak ditemukan momen bernilai viral yang memenuhi batas durasi profil.", []
        
    # --- STAGE 5: VIDEO RENDERING, AUTO TRANSCRIPT BURNING, & SMART CROP ---
    progress(0.70, desc="🎬 Memulai rendering video vertikal (9:16) & burning subtitle...")
    final_videos = []
    
    try:
        from active_speaker import track_and_crop
        
        for i, clip in enumerate(final_clips):
            start = clip["start_time"]
            end = clip["end_time"]
            duration = end - start
            
            progress(0.70 + (0.30 * (i / len(final_clips))), desc=f"Rendering klip FYP {i+1}/{len(final_clips)}...")
            
            raw_clip_path = str(OUTPUT_DIR / f"raw_clip_{i}.mp4")
            cropped_clip_path = str(OUTPUT_DIR / f"cropped_clip_{i}.mp4")
            ass_file = str(OUTPUT_DIR / f"captions_{i}.ass")
            final_clip_path = str(OUTPUT_DIR / f"fyp_final_{i}.mp4")
            
            # A. Potong Lossless
            subprocess.run([
                "ffmpeg", "-y", "-ss", str(start), "-i", source_file, "-to", str(duration),
                "-c:v", "libx264", "-preset", "fast", "-c:a", "aac", raw_clip_path
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            
            # B. Jalankan Active Speaker Face Tracking dengan Parameter Profil Adaptif
            # Catatan: Melewatkan interval dan smoothing bawaan profil agar cropping presisi
            success = track_and_crop(
                raw_clip_path, 
                cropped_clip_path
            )
            
            if not success or not os.path.exists(cropped_clip_path):
                logger.warning(f"⚠️ Klip {i+1} pelacakan wajah gagal, beralih ke center crop.")
                subprocess.run([
                    "ffmpeg", "-y", "-i", raw_clip_path, "-vf", "crop=ih*(9/16):ih", 
                    "-c:a", "copy", cropped_clip_path
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            # C. Buat File Subtitle Dinamis (.ass) Khas Shorts
            with open(ass_file, "w", encoding="utf-8") as f_ass:
                f_ass.write("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n")
                f_ass.write("[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n")
                f_ass.write("Style: Default,Arial,62,&H00FFFFFF,&H0000FFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,4,0,2,20,20,280,1\n\n")
                f_ass.write("[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
                
                for word_data in word_level_transcript:
                    w_start = word_data["start"]
                    w_end = word_data["end"]
                    if w_start >= start and w_end <= end:
                        adj_start = max(0.0, w_start - start)
                        adj_end = max(0.1, w_end - start)
                        f_ass.write(f"Dialogue: 0,{format_time(adj_start)},{format_time(adj_end)},Default,,0,0,0,,{word_data['word'].upper()}\n")

            # D. Render Final Canvas Layout (Blur Background Canvas + Burn Subtitle)
            vf_filter = (
                f"[0:v]split[orig][blur]; "
                f"[blur]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=30:5[bg]; "
                f"[orig]scale=1080:-1[fg]; "
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2,subtitles={ass_file}"
            )
            
            subprocess.run([
                "ffmpeg", "-y", "-i", cropped_clip_path, "-vf", vf_filter,
                "-c:v", "libx264", "-crf", "21", "-c:a", "aac", "-b:a", "192k", final_clip_path
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            
            # Bersihkan berkas sampah temporer
            for path in [raw_clip_path, cropped_clip_path, ass_file]:
                if os.path.exists(path):
                    os.remove(path)
                    
            if os.path.exists(final_clip_path):
                final_videos.append(final_clip_path)
                
    except Exception as e:
        logger.error(f"❌ Tahap akhir rendering gagal: {e}")
        return f"❌ Proses rendering terhenti: {str(e)}", final_videos
        
    return f"✨ Berhasil mengekspor {len(final_videos)} video siap viral untuk FYP!", final_videos

# --- PROFESSIONAL GRADIO UI ---
custom_css = """
.gradio-container { max-width: 1400px !important; margin: 0 auto; font-family: 'Inter', sans-serif; }
.header-banner { background: linear-gradient(135deg, #4f46e5 0%, #7c3aed 100%); padding: 35px; border-radius: 12px; text-align: center; margin-bottom: 25px; color: white; }
.header-banner h1 { margin: 0; font-size: 2.3em; font-weight: 800; }
"""

with gr.Blocks(css=custom_css, title="ClipSAI Pro - High Retention Clipper") as app:
    gr.HTML("""
    <div class="header-banner">
        <h1>🎬 ClipSAI Pro (High-Retention Edition)</h1>
        <p>Sistem Pemotong Video Pendek Otomatis Menggunakan Deteksi Segmentasi Waktu Presisi</p>
    </div>
    """)
    
    with gr.Row():
        with gr.Column(scale=1):
            gr.Markdown("### 📥 1. Sumber Aset Video")
            input_source = gr.Textbox(label="YouTube Video Link URL", placeholder="https://www.youtube.com/watch?v=...")
            input_file = gr.File(label="Atau Seret File Video Lokal Sini", file_types=["video"], type="filepath")
            
            gr.Markdown("### 🎯 2. Profil Strategi Algoritma")
            content_type = gr.Radio(choices=["Dakwah", "Podcast", "Lainnya"], value="Lainnya", label="Tipe Konten Video")
            num_clips = gr.Slider(minimum=1, maximum=10, value=3, step=1, label="Jumlah Target Potongan Klip")
            
            run_btn = gr.Button("🔥 Mulai Ekstraksi Klip FYP", variant="primary", size="lg")
            
        with gr.Column(scale=1):
            gr.Markdown("### 📊 3. Hasil Pemrosesan AI")
            status_text = gr.Textbox(label="Laporan Log Analisis", interactive=False, placeholder="Menunggu input data...", lines=5)
            output_gallery = gr.Gallery(label="Koleksi Video Portrait 9:16 Siap Upload", columns=2, height="auto", object_fit="cover")

    def run_pipeline_wrapper(url, file, content, num):
        source = url.strip() if (url and url.strip()) else file
        return process_clip_pipeline(source, num, content)
        
    run_btn.click(
        fn=run_pipeline_wrapper,
        inputs=[input_source, input_file, content_type, num_clips],
        outputs=[status_text, output_gallery]
    )

if __name__ == "__main__":
    app.launch(
        server_name=config['app']['server_host'],
        server_port=int(config['app']['server_port']),
        theme=gr.themes.Soft(primary_hue="indigo"),
        show_error=True
    )