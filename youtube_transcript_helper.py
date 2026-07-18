# youtube_transcript_helper.py
import re
from youtube_transcript_api import YouTubeTranscriptApi

def extract_video_id(url: str) -> str:
    """Mengambil 11 karakter Video ID dari berbagai format URL YouTube."""
    pattern = r'(?:https?:\/\/)?(?:www\.)?(?:youtube\.com\/(?:[^\/\n\s]+\/\S+\/|(?:v|e(?:mbed)?)\/|\S*?[?&]v=)|youtu\.be\/)([a-zA-Z0-9_-]{11})'
    match = re.search(pattern, url)
    return match.group(1) if match else None

def get_youtube_transcript_hybrid(url: str) -> tuple[str, list]:
    """
    Mengambil transkrip dari YouTube.
    Mengembalikan tuple: (segment_transcript_string, word_level_list)
    """
    video_id = extract_video_id(url)
    if not video_id:
        print("⚠️ URL YouTube tidak valid untuk ekstraksi ID.")
        return None, None

    try:
        # Mencoba mengambil bahasa Indonesia ('id'), jika tidak ada coba bahasa Inggris ('en')
        transcript_list = YouTubeTranscriptApi.get_transcript(video_id, languages=['id', 'en'])
        
        segment_transcript = ""
        word_level_transcript = []

        for entry in transcript_list:
            start = round(entry['start'], 2)
            duration = round(entry['duration'], 2)
            end = round(start + duration, 2)
            text = entry['text'].strip()

            # 1. Format untuk konsumsi Ollama (Segment Level)
            segment_transcript += f"[{start:.2f}s - {end:.2f}s] {text}\n"

            # 2. Format untuk Renderer/Subtitle (Word Level via Estimasi Linear)
            words = text.split()
            if words:
                word_duration = duration / len(words)
                for idx, word in enumerate(words):
                    w_start = round(start + (idx * word_duration), 2)
                    w_end = round(start + ((idx + 1) * word_duration), 2)
                    word_level_transcript.append({
                        "word": word,
                        "start": w_start,
                        "end": w_end
                    })

        print(f"✅ Berhasil mengambil {len(transcript_list)} baris transkrip langsung dari YouTube!")
        return segment_transcript, word_level_transcript

    except Exception as e:
        print(f"⚠️ Gagal mengambil transkrip bawaan YouTube ({e}).")
        return None, None