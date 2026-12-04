"use client";

import { useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import RegionsPlugin from "wavesurfer.js/dist/plugins/regions.esm.js";
import { X, Scissors, Play, Pause, Volume2, VolumeX, Loader2 } from "lucide-react";

interface WaveformTrimProps {
  audioUrl: string;
  transcript: string;
  wordTimestampsUrl?: string;
  onTrim: (start: number, end: number) => void;
  onPlay?: (playing: boolean) => void;
  initialRegion?: { start: number; end: number };
  readOnly?: boolean;
  label?: string;
}

export default function WaveformTrim({
  audioUrl,
  transcript,
  wordTimestampsUrl,
  onTrim,
  onPlay,
  initialRegion,
  readOnly = false,
  label,
}: WaveformTrimProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const wavesurferRef = useRef<WaveSurfer | null>(null);
  const regionsPluginRef = useRef<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [duration, setDuration] = useState(0);
  const [currentTime, setCurrentTime] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const [volume, setVolume] = useState(1);
  const [selectedRegion, setSelectedRegion] = useState<{ start: number; end: number } | null>(initialRegion || null);
  const [wordTimestamps, setWordTimestamps] = useState<Array<{ word: string; start: number; end: number }>>([]);
  const [showTranscript, setShowTranscript] = useState(true);
  const [zoomLevel, setZoomLevel] = useState(1);
  const [isMuted, setIsMuted] = useState(false);

  // Simpan prop di ref agar effect init (yang recreate WaveSurfer) tak perlu
  // bergantung padanya: identitas onPlay/objek initialRegion baru tiap render
  // parent akan menghancurkan & membuat ulang WaveSurfer tanpa perlu.
  const onPlayRef = useRef(onPlay);
  onPlayRef.current = onPlay;
  const initialRegionRef = useRef(initialRegion);
  const zoomRef = useRef(zoomLevel);
  zoomRef.current = zoomLevel;

  // Load word timestamps
  useEffect(() => {
    if (wordTimestampsUrl) {
      fetch(wordTimestampsUrl)
        .then((r) => r.json())
        .then((data) => setWordTimestamps(data))
        .catch(() => {});
    }
  }, [wordTimestampsUrl]);

  // Initialize wavesurfer
  // CATATAN: effect ini hanya boleh recreate WaveSurfer saat audioUrl/readOnly
  // berubah. Container SELALU ter-mount (loading jadi overlay), jadi
  // containerRef.current pasti tersedia saat effect berjalan.
  useEffect(() => {
    if (!containerRef.current) return;

    setLoading(true);

    const ws = WaveSurfer.create({
      container: containerRef.current,
      waveColor: "#6366f1",
      progressColor: "#a5b4fc",
      cursorColor: "#fff",
      cursorWidth: 2,
      barWidth: 2,
      barGap: 1,
      barRadius: 2,
      height: 120,
      normalize: true,
      url: audioUrl,
      backend: "WebAudio",
      mediaControls: false,
      interact: !readOnly,
      autoCenter: true,
      minPxPerSec: 20 * zoomRef.current,
    });

    wavesurferRef.current = ws;

    // Register Regions plugin
    regionsPluginRef.current = ws.registerPlugin(RegionsPlugin.create());

    // Add initial region if provided
    const initRegion = initialRegionRef.current;
    if (initRegion && regionsPluginRef.current) {
      regionsPluginRef.current.addRegion({
        id: "selection",
        start: initRegion.start,
        end: initRegion.end,
        color: "rgba(99, 102, 241, 0.3)",
        drag: !readOnly,
        resize: !readOnly,
      });
    }

    ws.on("ready", () => {
      setDuration(ws.getDuration());
      setLoading(false);
    });

    ws.on("error", (e) => {
      setError("Gagal memuat audio: " + e);
      setLoading(false);
    });

    ws.on("audioprocess", () => {
      setCurrentTime(ws.getCurrentTime());
    });

    ws.on("play", () => {
      setIsPlaying(true);
      onPlayRef.current?.(true);
    });

    ws.on("pause", () => {
      setIsPlaying(false);
      onPlayRef.current?.(false);
    });

    ws.on("finish", () => {
      setIsPlaying(false);
      onPlayRef.current?.(false);
    });

    // Region events
    if (regionsPluginRef.current) {
      regionsPluginRef.current.on("region-updated", (region: any) => {
        if (region.id === "selection") {
          setSelectedRegion({ start: region.start, end: region.end });
        }
      });

      regionsPluginRef.current.on("region-click", (region: any, e: Event) => {
        e.stopPropagation();
        if (region.id === "selection") {
          setSelectedRegion({ start: region.start, end: region.end });
        }
      });
    }

    // Click on waveform to create/update region
    ws.on("click", (progress: number) => {
      if (readOnly) return;

      const time = ws.getDuration() * progress;
      const dur = ws.getDuration();
      const regionDur = Math.min(10, dur * 0.1); // Default 10s or 10% of duration

      if (regionsPluginRef.current) {
        // Remove existing selection first
        regionsPluginRef.current.removeRegion("selection");
        
        regionsPluginRef.current.addRegion({
          id: "selection",
          start: Math.max(0, time - regionDur / 2),
          end: Math.min(dur, time + regionDur / 2),
          color: "rgba(99, 102, 241, 0.3)",
          drag: true,
          resize: true,
        });
      }
    });

    return () => {
      ws.destroy();
    };
  }, [audioUrl, readOnly]);

  // Handle zoom - only apply after wavesurfer is ready (has duration > 0)
  useEffect(() => {
    if (wavesurferRef.current && duration > 0) {
      wavesurferRef.current.zoom(zoomLevel * 20);
    }
  }, [zoomLevel, duration]);

  const togglePlay = () => {
    if (!wavesurferRef.current) return;
    if (isPlaying) {
      wavesurferRef.current.pause();
    } else {
      wavesurferRef.current.play();
    }
  };

  const handleSeek = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!wavesurferRef.current || loading) return;
    const rect = containerRef.current?.getBoundingClientRect();
    if (!rect) return;
    const x = e.clientX - rect.left;
    const percent = Math.max(0, Math.min(1, x / rect.width));
    wavesurferRef.current.seekTo(percent);
  };

  const handleVolumeChange = (v: number) => {
    setVolume(v);
    setIsMuted(v === 0);
    wavesurferRef.current?.setVolume(v);
  };

  const toggleMute = () => {
    if (!wavesurferRef.current) return;
    if (isMuted) {
      wavesurferRef.current.setVolume(volume);
      setIsMuted(false);
    } else {
      wavesurferRef.current.setVolume(0);
      setIsMuted(true);
    }
  };

  const handleZoomIn = () => setZoomLevel((z) => Math.min(10, z * 1.5));
  const handleZoomOut = () => setZoomLevel((z) => Math.max(0.1, z / 1.5));

  const handleClearRegion = () => {
    if (regionsPluginRef.current) {
      regionsPluginRef.current.removeRegion("selection");
    }
    setSelectedRegion(null);
  };

  const handleSaveTrim = () => {
    if (selectedRegion) {
      onTrim(selectedRegion.start, selectedRegion.end);
    }
  };

  const formatTime = (sec: number) => {
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    const ms = Math.floor((sec % 1) * 100);
    return `${m}:${s.toString().padStart(2, "0")}.${ms.toString().padStart(2, "0")}`;
  };

  // PENTING: container WaveSurfer (containerRef) harus SELALU ter-mount.
  // Kalau disembunyikan via early-return saat loading, ref-nya null saat effect
  // init berjalan → WaveSurfer.create tak pernah dipanggil → stuck "Memuat
  // waveform..." selamanya. Loading/error kini jadi overlay/penyisipan, bukan
  // penggantian seluruh tree.
  return (
    <div className="space-y-4">
      {/* Label */}
      {label && (
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-medium text-white/80">{label}</h3>
          <span className="text-xs text-white/40">
            {formatTime(currentTime)} / {formatTime(duration)}
          </span>
        </div>
      )}

      {/* Waveform Container — selalu ter-mount; loading jadi overlay di atasnya */}
      <div className="relative">
        <div
          ref={containerRef}
          onClick={handleSeek}
          className="rounded-xl border border-line bg-ink-800 overflow-hidden cursor-pointer"
          style={{ height: 140 }}
        />
        {loading && !error && (
          <div className="absolute inset-0 flex flex-col items-center justify-center rounded-xl bg-ink-800/70">
            <Loader2 className="h-6 w-6 animate-spin text-brand-to" />
            <p className="mt-2 text-xs text-white/50">Memuat waveform...</p>
          </div>
        )}
        {error && (
          <div className="absolute inset-0 flex items-center justify-center rounded-xl bg-red-500/10 px-4 text-center text-sm text-red-400">
            {error}
          </div>
        )}
      </div>

      {/* Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <button
            onClick={togglePlay}
            disabled={loading}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-line bg-ink-700 text-white/80 transition hover:bg-ink-600 disabled:opacity-50"
            aria-label={isPlaying ? "Pause" : "Play"}
          >
            {isPlaying ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
          </button>
          <button
            onClick={toggleMute}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-line bg-ink-700 text-white/80 transition hover:bg-ink-600"
            aria-label={isMuted ? "Unmute" : "Mute"}
          >
            {isMuted ? <VolumeX className="h-4 w-4" /> : <Volume2 className="h-4 w-4" />}
          </button>
          <input
            type="range"
            min="0"
            max="1"
            step="0.1"
            value={isMuted ? 0 : volume}
            onChange={(e) => handleVolumeChange(Number(e.target.value))}
            className="h-2 w-24 accent-brand-to"
            aria-label="Volume"
          />
        </div>

        {!readOnly && selectedRegion && (
          <div className="flex items-center gap-2 text-xs text-white/60">
            <span>Trim: {formatTime(selectedRegion.start)} – {formatTime(selectedRegion.end)}</span>
            <span className="text-brand-to">({formatTime(selectedRegion.end - selectedRegion.start)})</span>
            <button
              onClick={handleClearRegion}
              className="text-white/40 hover:text-white/70"
              aria-label="Hapus selection"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        <div className="flex items-center gap-2">
          <button
            onClick={handleZoomOut}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-line bg-ink-700 text-white/80 transition hover:bg-ink-600"
            aria-label="Zoom out"
          >
            <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <circle cx="11" cy="11" r="8" />
              <line x1="21" y1="21" x2="16.65" y2="16.65" />
              <line x1="8" y1="11" x2="14" y2="11" />
            </svg>
          </button>
          <span className="text-xs text-white/50 w-16 text-center">{Math.round(zoomLevel * 100)}%</span>
          <button
            onClick={handleZoomIn}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-line bg-ink-700 text-white/80 transition hover:bg-ink-600"
            aria-label="Zoom in"
          >
            <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <circle cx="11" cy="11" r="8" />
              <line x1="21" y1="21" x2="16.65" y2="16.65" />
              <line x1="11" y1="8" x2="11" y2="14" />
              <line x1="8" y1="11" x2="14" y2="11" />
            </svg>
          </button>
        </div>

        {!readOnly && selectedRegion && (
          <button
            onClick={handleSaveTrim}
            className="flex items-center gap-1.5 rounded-lg bg-brand-gradient px-3 py-1.5 text-xs font-medium text-white shadow-glow transition hover:opacity-90"
          >
            <Scissors className="h-3.5 w-3.5" />
            Simpan Trim
          </button>
        )}
      </div>

      {/* Transcript with word highlights */}
      {showTranscript && transcript && (
        <details className="group">
          <summary className="flex items-center gap-2 cursor-pointer text-sm font-medium text-white/70 hover:text-white">
            <svg className="h-4 w-4 text-white/40 transition-transform group-open:rotate-90" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <polyline points="6 9 12 15 18 9" />
            </svg>
            Transkrip ({transcript.length} karakter)
          </summary>
          <div className="mt-3 max-h-64 overflow-y-auto rounded-lg border border-line bg-ink-800 p-3 text-sm text-white/70 whitespace-pre-wrap font-mono text-[12px] leading-relaxed">
            {transcript}
          </div>
        </details>
      )}
    </div>
  );
}