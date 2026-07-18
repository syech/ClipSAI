"""
Caption Burn-in Module
Adds word-by-word captions to video clips with professional styling.
"""

import json
import os
import subprocess
import logging
from pathlib import Path
from typing import List, Dict

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


class CaptionBurner:
    """Professional caption burn-in with ASS subtitle format."""
    
    def __init__(self, output_dir: str = "output_clips", state_file: str = "project_state.json"):
        self.output_dir = Path(output_dir)
        self.state_file = Path(state_file)
        
        # Caption styling (ASS format)
        self.font_name = "Arial"
        self.font_size = 48
        self.primary_color = "&H00FFFFFF"  # White
        self.outline_color = "&H00000000"  # Black
        self.bold = 1
        self.outline = 3
        self.alignment = 2  # Bottom center
        self.margin_v = 150  # Distance from bottom
        
    def _format_time(self, seconds: float) -> str:
        """Convert seconds to ASS time format: H:MM:SS.cc"""
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        centiseconds = int((seconds - int(seconds)) * 100)
        return f"{hours}:{minutes:02d}:{secs:02d}.{centiseconds:02d}"
    
    def _load_state(self) -> Dict:
        """Load project state from JSON file."""
        if not self.state_file.exists():
            raise FileNotFoundError(f"State file not found: {self.state_file}")
        
        with open(self.state_file, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def _generate_ass_file(self, clip_index: int, words: List[Dict], start_time: float, end_time: float) -> str:
        """Generate ASS subtitle file for a clip."""
        ass_file = self.output_dir / f"clip_{clip_index}_captions.ass"
        
        with open(ass_file, 'w', encoding='utf-8') as f:
            # Header
            f.write("[Script Info]\n")
            f.write("Title: ClipSAI Auto Captions\n")
            f.write("ScriptType: v4.00+\n")
            f.write("PlayResX: 1080\n")
            f.write("PlayResY: 1920\n\n")
            
            # Styles
            f.write("[V4+ Styles]\n")
            f.write("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n")
            f.write(f"Style: Default,{self.font_name},{self.font_size},{self.primary_color},{self.outline_color},{self.outline_color},{self.outline_color},{self.bold},0,0,0,100,100,0,0,1,{self.outline},0,{self.alignment},20,20,{self.margin_v},1\n\n")
            
            # Events
            f.write("[Events]\n")
            f.write("Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
            
            # Add word-by-word captions
            for word_data in words:
                w_start = word_data["start"]
                w_end = word_data["end"]
                word_text = word_data["word"]
                
                # Only include words within clip duration
                if w_start >= start_time and w_end <= end_time:
                    adj_start = w_start - start_time
                    adj_end = w_end - start_time
                    
                    t_start = self._format_time(adj_start)
                    t_end = self._format_time(adj_end)
                    
                    f.write(f"Dialogue: 0,{t_start},{t_end},Default,,0,0,0,,{word_text}\n")
        
        return str(ass_file)
    
    def _burn_captions(self, input_video: str, ass_file: str, output_video: str) -> bool:
        """Burn captions into video using FFmpeg."""
        vf_filter = (
            f"[0:v]split[original][blur]; "
            f"[blur]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=40:5[bg]; "
            f"[original]scale=1080:-1[fg]; "
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,subtitles={ass_file}:force_style='FontName={self.font_name},FontSize={self.font_size},PrimaryColour={self.primary_color},OutlineColour={self.outline_color},Bold={self.bold},Outline={self.outline},Alignment={self.alignment},MarginV={self.margin_v}'"
        )
        
        command = [
            "ffmpeg", "-y",
            "-i", input_video,
            "-vf", vf_filter,
            "-c:v", "libx264", "-preset", "fast", "-crf", "23",
            "-c:a", "aac", "-b:a", "128k",
            output_video
        ]
        
        try:
            subprocess.run(command, check=True, capture_output=True, text=True)
            return True
        except subprocess.CalledProcessError as e:
            logger.error(f"FFmpeg error: {e.stderr}")
            return False
    
    def add_captions_to_all_clips(self) -> int:
        """Process all clips and add captions."""
        if not self.state_file.exists():
            logger.error("No project state found. Run AI analysis first.")
            return 0
        
        state = self._load_state()
        words = state.get("words", [])
        clips = state.get("ai_clips", [])
        
        if not words or not clips:
            logger.warning("No words or clips data found")
            return 0
        
        logger.info(f"Processing {len(clips)} clips with captions...")
        success_count = 0
        
        for i, clip in enumerate(clips, 1):
            start_time = clip["start_time"]
            end_time = clip["end_time"]
            
            # Find clip file
            clip_files = [
                f for f in self.output_dir.iterdir()
                if f.name.startswith(f"clip_{i}_") and not f.name.endswith("_FINAL.mp4")
            ]
            
            if not clip_files:
                logger.warning(f"Clip {i} file not found, skipping")
                continue
            
            input_video = str(clip_files[0])
            output_video = str(self.output_dir / f"clip_{i}_FINAL_9x16.mp4")
            
            logger.info(f"Processing clip {i}/{len(clips)}...")
            
            # Generate ASS file
            ass_file = self._generate_ass_file(i, words, start_time, end_time)
            
            # Burn captions
            if self._burn_captions(input_video, ass_file, output_video):
                # Cleanup
                Path(input_video).unlink(missing_ok=True)
                Path(ass_file).unlink(missing_ok=True)
                
                logger.info(f"✅ Clip {i} completed: {Path(output_video).name}")
                success_count += 1
            else:
                logger.error(f"❌ Clip {i} failed")
        
        logger.info(f"\n🎉 Completed: {success_count}/{len(clips)} clips with captions")
        return success_count


def main():
    """CLI entry point."""
    burner = CaptionBurner()
    success_count = burner.add_captions_to_all_clips()
    
    if success_count > 0:
        print(f"\n✅ Successfully processed {success_count} clips with captions!")
    else:
        print("\n No clips were processed. Check logs for details.")


if __name__ == "__main__":
    main()