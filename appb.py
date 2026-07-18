"""
ClipSAI Pro - AI Viral Video Clipper
Content-Aware Processing untuk Dakwah, Podcast, dan Lainnya
"""

import gradio as gr
import os
import json
import subprocess
import yaml
import logging
from pathlib import Path
from typing import List, Tuple, Dict
from faster_whisper import WhisperModel
import ollama
from pydantic import BaseModel, Field
import yt_dlp
import gc

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('clipsai.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ==========================================
# 1. CONFIGURATION
# ==========================================
CONFIG_PATH = Path(__file__).parent / "config.yaml"
with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
    config = yaml.safe_load(f)

WHISPER_MODEL_SIZE = config['ai']['whisper_model']
DEFAULT_OLLAMA_MODEL = config['ai']['ollama_model']
TEMPERATURE = config['ai']['temperature']
OUTPUT_DIR = Path(config['app']['output_dir'])

# ==========================================
# 2. CONTENT TYPE PROFILES (BEST PRACTICE)
# ==========================================
CONTENT_PROFILES = {
    "Dakwah": {
        "chunk_size": 12000,      # Chunk besar (dakwah monoton, stabil)
        "overlap": 1500,
        "face_interval": 25,      # Deteksi jarang (pembicara stabil)
        "smoothing": 0.02,        # Smooth sangat halus
        "clips_per_chunk": 2,     # Ambil 2 momen per chunk
        "prompt_style": "dakwah",
        "description": "Video ceramah, kajian, tausiyah"
    },
    "Podcast": {
        "chunk_size": 8000,       # Chunk sedang (banyak pembicara)
        "overlap": 2000,
        "face_interval": 10,      # Deteksi sering (multi-pembicara)
        "smoothing": 0.04,        # Smooth responsif
        "clips_per_chunk": 3,     # Ambil 3 momen per chunk
        "prompt_style": "podcast",
        "description": "Podcast, interview, diskusi"
    },
    "Lainnya": {
        "chunk_size": 10000,      # Default balanced
        "overlap": 2000,
        "face_interval": 15,
        "smoothing": 0.03,
        "clips_per_chunk": 2,
        "prompt_style": "general",
        "description": "Konten lainnya (motivasi, edukasi, dll)"
    }
}

# ==========================================
# 3. GLOBAL MODEL LOADING
# ==========================================
logger.info(f"Loading Whisper model ({WHISPER_MODEL_SIZE}) to GPU...")
try:
    whisper_model = WhisperModel(WHISPER_MODEL_SIZE, device="cuda", compute_type="float16")
    logger.info("✅ Whisper model loaded to GPU successfully")
except Exception as e:
    logger.warning(f"Failed to load to GPU: {e}. Falling back to CPU.")
    whisper_model = WhisperModel(WHISPER_MODEL_SIZE, device="cpu", compute_type="int8")

# ==========================================
# 4. AI SCHEMA
# ==========================================
class Clip(BaseModel):
    reason: str = Field(description="Reason why this clip is viral-worthy")
    score: int = Field(description="Viral potential score (1-100)")
    start_time: float = Field(description="Start time in seconds")
    end_time: float = Field(description="End time in seconds")

class VideoAnalysis(BaseModel):
    clips: List[Clip] = Field(description="List of viral clip moments")

# ==========================================
# 5. PROMPT TEMPLATES (Content-Aware)
# ==========================================
PROMPT_TEMPLATES = {
    "dakwah": """
Anda adalah ahli konten viral untuk video dakwah/kajian Islam.
Dari bagian transkrip ini, temukan {num_clips} momen paling menyentuh dan viral.

CIRI MOMEN VIRAL DAKWAH:
- Penjelasan yang menyentuh hati dan membuat menangis
- Storytelling tentang Nabi, Sahabat, atau kisah inspiratif
- Peringatan tentang akhirat yang menggetarkan
- Nasihat tentang sabar, syukur, atau taubat
- Durasi 20-180 detik

Kirim HASIL dalam format JSON:
{{"clips": [{{"reason": "Penjelasan tentang keutamaan sedekah yang menyentuh hati", "score": 95, "start_time": 125.5, "end_time": 180.0}}]}}

TRANSKRIP (Chunk {chunk_num}/{total_chunks}):
{transcript}
""",
    
    "podcast": """
Anda adalah ahli konten viral untuk podcast dan interview.
Dari bagian transkrip ini, temukan {num_clips} momen paling engaging dan viral.

CIRI MOMEN VIRAL PODCAST:
- Debat atau perbedaan pendapat yang panas
- Cerita personal yang kontroversial
- Jawaban spontan yang lucu atau mengejutkan
- Plot twist atau reveal yang tak terduga
- Durasi 20-180 detik

Kirim HASIL dalam format JSON:
{{"clips": [{{"reason": "Pembicara A dan B berdebat panas tentang AI", "score": 92, "start_time": 125.5, "end_time": 180.0}}]}}

TRANSKRIP (Chunk {chunk_num}/{total_chunks}):
{transcript}
""",
    
    "general": """
Anda adalah ahli konten viral TikTok/Reels.
Dari bagian transkrip ini, temukan {num_clips} momen terbaik.

CIRI MOMEN VIRAL:
- Hook kuat di awal (pertanyaan/provokasi)
- Emosi tinggi (marah, sedih, tertawa, terkejut)
- Informasi mengejutkan atau kontroversial
- Durasi 20-180 detik

Kirim HASIL dalam format JSON:
{{"clips": [{{"reason": "Pembicara menjelaskan fakta mengejutkan", "score": 90, "start_time": 125.5, "end_time": 180.0}}]}}

TRANSKRIP (Chunk {chunk_num}/{total_chunks}):
{transcript}
"""
}

# ==========================================
# 6. SMART CHUNKING SYSTEM
# ==========================================
class SmartChunkProcessor:
    """Memproses video panjang dengan Smart Chunking."""
    
    def __init__(self, max_chars_per_chunk: int, overlap_chars: int):
        self.max_chars = max_chars_per_chunk
        self.overlap = overlap_chars
    
    def split_transcript(self, transcript: str) -> List[Dict]:
        """Bagi transkrip menjadi chunks dengan overlap."""
        lines = transcript.split('\n')
        chunks = []
        current_chunk = ""
        current_start_time = 0
        
        for line in lines:
            if not line.strip():
                continue
            
            if not current_chunk:
                try:
                    timestamp_part = line.split(']')[0].replace('[', '')
                    current_start_time = float(timestamp_part.split(' - ')[0])
                except:
                    pass
            
            if len(current_chunk) + len(line) < self.max_chars:
                current_chunk += line + "\n"
            else:
                if current_chunk:
                    chunks.append({
                        "text": current_chunk.strip(),
                        "start_time": current_start_time
                    })
                # Overlap untuk konteks
                overlap_lines = current_chunk.split('\n')[-10:]
                current_chunk = '\n'.join(overlap_lines) + "\n" + line + "\n"
                
                try:
                    timestamp_part = overlap_lines[0].split(']')[0].replace('[', '')
                    current_start_time = float(timestamp_part.split(' - ')[0])
                except:
                    pass
        
        if current_chunk.strip():
            chunks.append({
                "text": current_chunk.strip(),
                "start_time": current_start_time
            })
        
        return chunks
    
    def analyze_chunk(self, chunk: Dict, chunk_num: int, total_chunks: int, 
                     num_clips: int, prompt_style: str) -> List[Dict]:
        """Analisis satu chunk dengan AI."""
        logger.info(f"Menganalisis chunk {chunk_num}/{total_chunks}...")
        
        prompt_template = PROMPT_TEMPLATES.get(prompt_style, PROMPT_TEMPLATES["general"])
        prompt = prompt_template.format(
            num_clips=num_clips,
            chunk_num=chunk_num,
            total_chunks=total_chunks,
            transcript=chunk['text']
        )
        
        try:
            response = ollama.chat(
                model=DEFAULT_OLLAMA_MODEL,
                messages=[{'role': 'user', 'content': prompt}],
                format=VideoAnalysis.model_json_schema(),
                options={
                    "temperature": TEMPERATURE,
                    "num_ctx": 8192
                }
            )
            
            analysis = VideoAnalysis.model_validate_json(response['message']['content'])
            clips = [clip.model_dump() for clip in analysis.clips]
            
            # Adjust timestamps
            for clip in clips:
                clip['start_time'] += chunk['start_time']
                clip['end_time'] += chunk['start_time']
            
            logger.info(f"  ✅ Ditemukan {len(clips)} momen dari chunk {chunk_num}")
            return clips
            
        except Exception as e:
            logger.error(f"  ❌ Chunk {chunk_num} gagal: {e}")
            return []

# ==========================================
# 7. MAIN PROCESSING PIPELINE
# ==========================================
def process_clip_pipeline(url_or_file: str, num_clips: int, content_type: str, 
                         progress=gr.Progress()) -> Tuple[str, List[str]]:
    """Main pipeline dengan Content-Aware Processing."""
    
    if not url_or_file:
        return "❌ Masukkan YouTube URL atau upload video file.", []
    
    # Get content profile
    profile = CONTENT_PROFILES.get(content_type, CONTENT_PROFILES["Lainnya"])
    logger.info(f"\n🎯 Content Type: {content_type}")
    logger.info(f"   - Chunk Size: {profile['chunk_size']} chars")
    logger.info(f"   - Face Detection Interval: {profile['face_interval']} frames")
    logger.info(f"   - Prompt Style: {profile['prompt_style']}\n")
    
    OUTPUT_DIR.mkdir(exist_ok=True)
    source_file = None
    
    # --- STAGE 1: DOWNLOAD ---
    progress(0.05, desc="📥 Downloading video...")
    
    if isinstance(url_or_file, str) and url_or_file.startswith("http"):
        source_file = str(OUTPUT_DIR / "yt_video.mp4")
        if os.path.exists(source_file):
            os.remove(source_file)
        
        ydl_opts = {
            'format': 'bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b',
            'merge_output_format': 'mp4',
            'outtmpl': source_file,
            'quiet': True,
            'no_warnings': True,
            'no_playlist': True
        }
        
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url_or_file])
            logger.info(f"✅ Video downloaded: {source_file}")
        except Exception as e:
            return f"❌ Failed to download: {str(e)}", []
    else:
        source_file = url_or_file.name if hasattr(url_or_file, 'name') else str(url_or_file)
    
    if not os.path.exists(source_file):
        return " Source file not found!", []
    
    # --- STAGE 2: TRANSCRIPTION ---
    progress(0.15, desc="🎙️ Transcribing audio...")
    
    try:
        segments, info = whisper_model.transcribe(
            source_file,
            beam_size=5,
            word_timestamps=True
        )
        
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
        
        logger.info(f"Transcription complete: {len(segment_transcript)} characters")
        
        with open(OUTPUT_DIR / "full_transcript.txt", 'w', encoding='utf-8') as f:
            f.write(segment_transcript)
        
        progress(0.25, desc=f"🧠 AI analyzing ({content_type} mode)...")
        
    except Exception as e:
        return f"❌ Transcription failed: {str(e)}", []
    
    # --- STAGE 3: SMART CHUNKING & AI ANALYSIS ---
    chunk_processor = SmartChunkProcessor(
        max_chars_per_chunk=profile['chunk_size'],
        overlap_chars=profile['overlap']
    )
    chunks = chunk_processor.split_transcript(segment_transcript)
    
    logger.info(f"\n📊 Transcript dibagi menjadi {len(chunks)} chunks")
    logger.info(f"   - Setiap chunk ≈ {profile['chunk_size']} characters")
    logger.info(f"   - Overlap {profile['overlap']} chars untuk konteks\n")
    
    all_clips_data = []
    
    for i, chunk in enumerate(chunks):
        chunk_progress = 0.25 + (0.40 * (i / len(chunks)))
        progress(chunk_progress, desc=f"Analyzing chunk {i+1}/{len(chunks)}...")
        
        clips_from_chunk = chunk_processor.analyze_chunk(
            chunk=chunk,
            chunk_num=i+1,
            total_chunks=len(chunks),
            num_clips=profile['clips_per_chunk'],
            prompt_style=profile['prompt_style']
        )
        
        all_clips_data.extend(clips_from_chunk)
        gc.collect()
    
    # --- STAGE 4: MERGE & SELECT BEST CLIPS ---
    logger.info(f"\n📊 Total momen ditemukan: {len(all_clips_data)}")
    logger.info("Seleksi klip terbaik berdasarkan score...")
    
    all_clips_data.sort(key=lambda x: x.get('score', 0), reverse=True)
    
    # Hapus duplikat
    unique_clips = []
    for clip in all_clips_data:
        is_duplicate = False
        for existing in unique_clips:
            overlap_start = max(clip['start_time'], existing['start_time'])
            overlap_end = min(clip['end_time'], existing['end_time'])
            overlap_duration = overlap_end - overlap_start
            
            clip_duration = clip['end_time'] - clip['start_time']
            if overlap_duration > 0 and overlap_duration / clip_duration > 0.5:
                is_duplicate = True
                break
        
        if not is_duplicate:
            unique_clips.append(clip)
    
    final_clips = unique_clips[:num_clips]
    
    # Filter durasi
    final_clips = [
        clip for clip in final_clips 
        if 20 <= (clip['end_time'] - clip['start_time']) <= 180
    ]
    
    # Fallback
    if len(final_clips) < num_clips and unique_clips:
        logger.warning(f"Hanya {len(final_clips)} klip valid. Menggunakan fallback...")
        for clip in unique_clips:
            if len(final_clips) >= num_clips:
                break
            duration = clip['end_time'] - clip['start_time']
            if duration < 20:
                clip['end_time'] = clip['start_time'] + max(30, duration + 10)
            elif duration > 180:
                clip['end_time'] = clip['start_time'] + 179
            final_clips.append(clip)
    
    if not final_clips:
        return "⚠️ Tidak ada momen FYP yang valid ditemukan.", []
    
    logger.info(f"✅ {len(final_clips)} klip terbaik dipilih untuk rendering")
    
    # --- STAGE 5: VIDEO RENDERING ---
    progress(0.70, desc="🎬 Rendering clips with face tracking...")
    final_videos = []
    
    try:
        from active_speaker import track_and_crop
        
        for i, clip in enumerate(final_clips):
            start = clip["start_time"]
            end = clip["end_time"]
            duration = end - start
            
            progress(
                0.70 + (0.30 * (i / len(final_clips))),
                desc=f"Rendering clip {i+1}/{len(final_clips)} ({duration:.0f}s)..."
            )
            
            raw_clip_path = str(OUTPUT_DIR / f"raw_clip_{i}.mp4")
            final_clip_path = str(OUTPUT_DIR / f"fyp_clip_{i}_tracked.mp4")
            
            logger.info(f"Cutting clip {i+1}: {start:.1f}s - {end:.1f}s ({duration:.1f}s)")
            subprocess.run([
                "ffmpeg", "-y",
                "-ss", str(start),
                "-i", source_file,
                "-to", str(end),
                "-c:v", "libx264", "-preset", "fast",
                "-c:a", "aac",
                raw_clip_path
            ], capture_output=True, check=True)
            
            success = track_and_crop(raw_clip_path, final_clip_path)
            
            if success and os.path.exists(final_clip_path):
                final_videos.append(final_clip_path)
                if os.path.exists(raw_clip_path):
                    os.remove(raw_clip_path)
                logger.info(f"✅ Clip {i+1} completed: {Path(final_clip_path).name}")
            else:
                logger.warning(f"⚠️ Clip {i+1} tracking failed")
    
    except Exception as e:
        logger.error(f"Rendering failed: {e}")
        return f"❌ Rendering failed: {str(e)}", final_videos
    
    progress(1.0, desc="✅ Complete!")
    
    success_msg = f" Berhasil membuat {len(final_videos)} klip viral ({content_type} mode)!"
    logger.info(f"\n{success_msg}")
    
    return success_msg, final_videos

# ==========================================
# 8. PROFESSIONAL UI
# ==========================================
custom_css = """
.gradio-container {
    max-width: 1400px !important;
    margin: 0 auto;
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
}
.header-banner {
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    padding: 40px;
    border-radius: 16px;
    text-align: center;
    margin-bottom: 30px;
    box-shadow: 0 10px 40px rgba(102, 126, 234, 0.3);
}
.header-banner h1 {
    color: white;
    font-size: 2.5em;
    margin: 0 0 10px 0;
    font-weight: 700;
}
.header-banner p {
    color: rgba(255, 255, 255, 0.9);
    font-size: 1.1em;
    margin: 0;
}
"""

with gr.Blocks(css=custom_css, title="ClipSAI Pro - Content-Aware Clipper") as app:
    
    gr.HTML("""
    <div class="header-banner">
        <h1>🎬 ClipSAI Pro</h1>
        <p>AI-Powered Viral Clipper dengan Content-Aware Processing</p>
    </div>
    """)
    
    with gr.Row():
        with gr.Column(scale=1):
            gr.Markdown("### 📥 1. Input Source")
            
            input_source = gr.Textbox(
                label="YouTube URL",
                placeholder="https://www.youtube.com/watch?v=...",
                lines=1
            )
            
            input_file = gr.File(
                label="Or Upload Video File",
                file_types=["video"],
                type="filepath"
            )
            
            gr.Markdown("###  2. Content Type (PENTING!)")
            
            content_type = gr.Radio(
                choices=["Dakwah", "Podcast", "Lainnya"],
                value="Lainnya",
                label="Pilih Jenis Konten",
                info="Sistem akan menyesuaikan AI prompt dan tracking untuk jenis konten ini"
            )
            
            gr.Markdown("### ⚙️ 3. AI Settings")
            
            num_clips = gr.Slider(
                minimum=1,
                maximum=10,
                value=5,
                step=1,
                label="Number of Clips to Generate"
            )
            
            with gr.Accordion("Advanced Settings", open=False):
                gr.Markdown(f"""
                **Current Configuration:**
                - AI Model: {DEFAULT_OLLAMA_MODEL}
                - Whisper Model: {WHISPER_MODEL_SIZE}
                - Output: 1080x1920 (9:16 Vertical)
                - Audio: Normalized to -16 LUFS
                - Tracking: YOLOv8-Face + Smart Lock
                
                **Content Profiles:**
                - Dakwah: Chunk 12K chars, interval 25 frames
                - Podcast: Chunk 8K chars, interval 10 frames
                - Lainnya: Chunk 10K chars, interval 15 frames
                """)
            
            run_btn = gr.Button(
                "🚀 Generate Viral Clips",
                variant="primary",
                size="lg"
            )
        
        with gr.Column(scale=1):
            gr.Markdown("###  4. Processing Status")
            
            status_text = gr.Textbox(
                label="Status",
                interactive=False,
                placeholder="Waiting for input...",
                lines=6
            )
            
            gr.Markdown("### 🎬 5. Generated Clips")
            
            output_gallery = gr.Gallery(
                label="Your Viral Clips",
                columns=2,
                rows=2,
                height="auto",
                object_fit="cover",
                preview=True
            )
            
            gr.Markdown("""
            ### 💡 Tips Content-Aware:
            - **Dakwah**: Fokus momen menyentuh hati, storytelling
            - **Podcast**: Fokus debat, cerita kontroversial, plot twist
            - **Lainnya**: Balanced untuk semua jenis konten
            """)
    
    # Event Handler
    def run_pipeline_wrapper(url, file, content, num):
        source = url if url else file
        return process_clip_pipeline(source, num, content)
    
    run_btn.click(
        fn=run_pipeline_wrapper,
        inputs=[input_source, input_file, content_type, num_clips],
        outputs=[status_text, output_gallery]
    )

# ==========================================
# 9. APPLICATION LAUNCH
# ==========================================
if __name__ == "__main__":
    app.launch(
        server_name=config['app']['server_host'],
        server_port=config['app']['server_port'],
        theme=gr.themes.Soft(primary_hue="indigo"),
        show_error=True
    )