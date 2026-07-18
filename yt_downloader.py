"""
YouTube Video Downloader Module
Downloads YouTube videos with optimal settings for AI processing.
"""

import subprocess
import os
import sys
import logging
from pathlib import Path
from typing import Optional

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


class YouTubeDownloader:
    """Professional YouTube video downloader with error handling."""
    
    def __init__(self, output_dir: str = ".", max_height: int = 1080):
        self.output_dir = Path(output_dir)
        self.max_height = max_height
        self.output_file = self.output_dir / "yt_video.mp4"
        
    def cleanup_old_files(self) -> None:
        """Remove old download files to prevent conflicts."""
        for file in self.output_dir.glob("yt_video.*"):
            file.unlink()
            logger.info(f"Removed old file: {file.name}")
    
    def download(self, url: str) -> Optional[str]:
        """
        Download YouTube video with optimal settings for AI processing.
        
        Args:
            url: YouTube video URL
            
        Returns:
            Path to downloaded file or None if failed
        """
        if not url or not url.startswith("http"):
            logger.error("Invalid YouTube URL provided")
            return None
        
        logger.info(f"Starting download from: {url}")
        logger.info(f"Quality: Max {self.max_height}p for optimal AI processing")
        
        self.cleanup_old_files()
        
        command = [
            "yt-dlp",
            "-f", f"bv*[height<={self.max_height}]+ba/b[height<={self.max_height}]/bv*+ba/b",
            "--merge-output-format", "mp4",
            "-o", str(self.output_file),
            "--no-playlist",
            "--ignore-errors",
            url
        ]
        
        try:
            result = subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                timeout=600  # 10 minutes timeout
            )
            
            if self.output_file.exists():
                file_size = self.output_file.stat().st_size / (1024 * 1024)  # MB
                logger.info(f"✅ Download successful: {self.output_file.name} ({file_size:.1f} MB)")
                return str(self.output_file)
            else:
                logger.error("Download completed but file not found")
                return None
                
        except subprocess.TimeoutExpired:
            logger.error("Download timed out (10 minutes limit)")
            return None
        except subprocess.CalledProcessError as e:
            logger.error(f"Download failed: {e.stderr}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error: {e}")
            return None


def main():
    """CLI entry point."""
    if len(sys.argv) < 2:
        print("Usage: python yt_downloader.py <YOUTUBE_URL>")
        print("Example: python yt_downloader.py https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        sys.exit(1)
    
    url = sys.argv[1]
    downloader = YouTubeDownloader()
    result = downloader.download(url)
    
    if result:
        print(f"\n🚀 File ready: {result}")
        print("Next step: python app.py")
    else:
        print("\n❌ Download failed. Please check the URL and try again.")
        sys.exit(1)


if __name__ == "__main__":
    main()