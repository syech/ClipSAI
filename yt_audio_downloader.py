"""
YouTube Audio Downloader Module
Downloads audio-only from YouTube for podcast/voice processing.
"""

import subprocess
import os
import sys
import logging
from pathlib import Path
from typing import Optional

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


class YouTubeAudioDownloader:
    """Professional YouTube audio downloader."""
    
    def __init__(self, output_dir: str = ".", quality: int = 0):
        self.output_dir = Path(output_dir)
        self.quality = quality  # 0 = best, 10 = worst
        self.output_file = self.output_dir / "yt_audio.mp3"
        
    def download(self, url: str) -> Optional[str]:
        """Download audio-only from YouTube."""
        if not url or not url.startswith("http"):
            logger.error("Invalid YouTube URL")
            return None
        
        logger.info(f"Downloading audio from: {url}")
        
        if self.output_file.exists():
            self.output_file.unlink()
        
        command = [
            "yt-dlp",
            "-x",
            "--audio-format", "mp3",
            "--audio-quality", str(self.quality),
            "-o", str(self.output_file),
            "--no-playlist",
            url
        ]
        
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=300)
            
            if self.output_file.exists():
                file_size = self.output_file.stat().st_size / (1024 * 1024)
                logger.info(f"✅ Audio downloaded: {self.output_file.name} ({file_size:.1f} MB)")
                return str(self.output_file)
            else:
                logger.error("Download completed but file not found")
                return None
                
        except Exception as e:
            logger.error(f"Download failed: {e}")
            return None


def main():
    """CLI entry point."""
    if len(sys.argv) < 2:
        print("Usage: python yt_audio_downloader.py <YOUTUBE_URL>")
        sys.exit(1)
    
    url = sys.argv[1]
    downloader = YouTubeAudioDownloader()
    result = downloader.download(url)
    
    if result:
        print(f"\n🚀 Audio ready: {result}")
    else:
        print("\n❌ Download failed.")
        sys.exit(1)


if __name__ == "__main__":
    main()