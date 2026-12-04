"use client";

import { useCallback, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { UploadCloud, Link2, ArrowRight, Music, Video, Settings } from "lucide-react";
import { setPendingUpload } from "@/lib/store";
import SettingsButton from "@/components/SettingsButton";

type Mode = "video" | "audio";

export default function UploadPage() {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("video");

  const onDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const f = e.dataTransfer.files?.[0];
    if (f) {
      setFile(f);
      setUrl("");
    }
  }, []);

  function next() {
    setError(null);
    if (!file && !url.trim()) {
      setError(mode === "video" 
        ? "Drop file video atau tempel YouTube URL dulu." 
        : "Drop file audio/video atau tempel YouTube URL dulu.");
      return;
    }
    // Simpan pilihan, lalu lanjut ke Settings. Job baru dimulai di sana (Generate).
    setPendingUpload({
      file: file ?? null,
      url: url.trim(),
      label: file ? file.name : url.trim(),
      mode,
    });
    router.push("/settings");
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col items-center justify-center px-6 py-16">
      <div className="mb-10 text-center">
        <h1 className="text-3xl font-bold tracking-tight text-white sm:text-4xl">
          ✦ ClipSAI Pro
        </h1>
        <p className="mt-2 text-sm text-white/40">AI-Powered Viral Clipper</p>
        <button
          onClick={() => router.push("/projects")}
          className="mt-3 text-xs text-white/40 underline-offset-2 transition hover:text-brand-to hover:underline"
        >
          Lihat project tersimpan
        </button>
      </div>

      <SettingsButton />

      {/* Mode Selector */}
      <div className="mb-6 w-full flex gap-3">
        <button
          onClick={() => setMode("video")}
          className={[
            "flex-1 flex items-center justify-center gap-2 rounded-xl border px-4 py-3 text-sm font-medium transition",
            mode === "video"
              ? "border-brand-to bg-brand-to/10 text-white shadow-glow"
              : "border-line bg-ink-800 text-white/70 hover:border-white/20",
          ].join(" ")}
        >
          <Video className="h-4 w-4" />
          Video Clipper
        </button>
        <button
          onClick={() => setMode("audio")}
          className={[
            "flex-1 flex items-center justify-center gap-2 rounded-xl border px-4 py-3 text-sm font-medium transition",
            mode === "audio"
              ? "border-brand-to bg-brand-to/10 text-white shadow-glow"
              : "border-line bg-ink-800 text-white/70 hover:border-white/20",
          ].join(" ")}
        >
          <Music className="h-4 w-4" />
          Audio Mode
        </button>
      </div>

      {/* Dropzone */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => inputRef.current?.click()}
        className={[
          "group w-full cursor-pointer rounded-2xl border border-dashed p-12 text-center transition",
          dragging
            ? "border-brand-to bg-brand-to/5 shadow-glow"
            : "border-line bg-ink-800 hover:border-white/20",
        ].join(" ")}
      >
        <input
          ref={inputRef}
          type="file"
          accept={mode === "video" ? "video/*" : "audio/*,video/*"}
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) {
              setFile(f);
              setUrl("");
            }
          }}
        />
        <div className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-brand-to/10 text-brand-to shadow-glow">
          {mode === "video" ? <UploadCloud className="h-8 w-8" /> : <Music className="h-8 w-8" />}
        </div>
        <p className="text-base font-medium text-white/90">
          {file ? file.name : mode === "video" 
            ? "Drop a video file or paste YouTube URL" 
            : "Drop an audio/video file or paste YouTube URL"}
        </p>
        <p className="mt-1 text-xs text-white/35">
          {file ? "Klik untuk ganti file" : mode === "video" 
            ? "MP4, MOV, MKV — atau tempel link di bawah" 
            : "MP3, WAV, M4A, AAC, MP4 — atau tempel link di bawah"}
        </p>
      </div>

      {/* URL input */}
      <div className="mt-4 flex w-full items-center gap-2 rounded-xl border border-line bg-ink-800 px-4 focus-within:border-brand-to">
        <Link2 className="h-4 w-4 shrink-0 text-white/30" />
        <input
          value={url}
          onChange={(e) => {
            setUrl(e.target.value);
            if (e.target.value) setFile(null);
          }}
          placeholder="https://www.youtube.com/watch?v=..."
          className="w-full bg-transparent py-3 text-sm text-white placeholder:text-white/25 focus:outline-none"
        />
      </div>

      {error && <p className="mt-4 text-sm text-red-400">{error}</p>}

      {/* Buttons */}
      <div className="mt-6 flex w-full gap-3">
        <button
          onClick={() => inputRef.current?.click()}
          className="flex-1 rounded-xl border border-line bg-ink-700 py-3 text-sm font-medium text-white/80 transition hover:bg-ink-600"
        >
          Browse
        </button>
        <button
          onClick={next}
          className="flex flex-1 items-center justify-center gap-2 rounded-xl bg-brand-gradient py-3 text-sm font-semibold text-white shadow-glow transition hover:opacity-90"
        >
          Lanjut <ArrowRight className="h-4 w-4" />
        </button>
      </div>
    </main>
  );
}
