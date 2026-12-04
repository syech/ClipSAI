// Klien API tipis untuk backend FastAPI. Semua request lewat /api/* (di-proxy
// oleh next.config rewrites ke http://localhost:8000).

export type Options = {
  content_types: string[];
  durations: string[];
  aspect_ratios: string[];
  stt?: { backend: string; device?: string; model?: string };
  defaults: { duration: string; aspect_ratio: string; content_type: string };
};

export type AudioClip = {
  id: number;
  title: string;
  score: number;
  reason: string;
  caption: string;
  start_time: number;
  end_time: number;
  duration: number;
  audio_url: string;
  available: boolean;
  transcript: string;
  transcript_file: string;
  key_quote?: string;
};

export type AudioJobResult = {
  message: string;
  master_audio: {
    path: string;
    url: string | null;
    duration: number | null;
    available: boolean;
  };
  full_transcript: string;
  full_transcript_file: string;
  word_timestamps_file: string | null;
  auto_clips: AudioClip[];
  project: Project;
};

export type TrimResult = {
  path: string;
  url: string;
  transcript: string;
  transcript_file: string;
  start: number;
  end: number;
  duration: number;
  source: string;
};

export type GenerateVideoResult = {
  video_url: string;
  filename: string;
  clip_id: number;
  title: string;
  start_time: number;
  end_time: number;
};

export type Clip = {
  id: number;
  title: string;
  score: number;
  reason: string;
  caption: string;
  video_url: string;
  // Metadata editor per-klip (trim + render ulang). Bisa null utk job lama.
  start_time?: number | null;
  end_time?: number | null;
  speaker_mode?: SpeakerMode | null;
};

export async function getOptions(): Promise<Options> {
  const res = await fetch("/api/options", { cache: "no-store" });
  if (!res.ok) throw new Error("Gagal memuat opsi");
  return res.json();
}

// --- Setelan user (API key Groq, backend STT/LLM) — tersimpan per instalasi
// --- di backend (settings_runtime.json) dan langsung aktif tanpa restart.
export type AppSettings = {
  stt_backend: string;
  llm_backend: string;
  groq_api_key_masked: string;
  has_groq_key: boolean;
  stt_status: { backend: string; device?: string; model?: string };
  llm_status: { backend: string; note?: string };
};

export async function getSettings(): Promise<AppSettings> {
  const res = await fetch("/api/settings", { cache: "no-store" });
  if (!res.ok) throw new Error("Gagal memuat setelan");
  return res.json();
}

export async function saveSettings(input: {
  groq_api_key?: string;
  stt_backend?: string;
  llm_backend?: string;
}): Promise<AppSettings> {
  const res = await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.detail || "Gagal menyimpan setelan");
  }
  return res.json();
}

export type SpeakerMode = "single" | "split" | "auto";

// Bahasa STT (transkripsi) yang dipilih sebelum generate.
export type Language = "id" | "en" | "ar";

export type CreateJobInput = {
  url?: string;
  file?: File;
  duration_mode?: string;
  content_type?: string;
  aspect_ratio?: string;
  speaker_mode?: SpeakerMode;
  language?: Language;
};

export async function createJob(input: CreateJobInput): Promise<{ job_id: string }> {
  const fd = new FormData();
  if (input.url) fd.append("url", input.url);
  if (input.file) fd.append("file", input.file);
  if (input.duration_mode) fd.append("duration_mode", input.duration_mode);
  if (input.content_type) fd.append("content_type", input.content_type);
  if (input.aspect_ratio) fd.append("aspect_ratio", input.aspect_ratio);
  if (input.speaker_mode) fd.append("speaker_mode", input.speaker_mode);
  if (input.language) fd.append("language", input.language);

  const res = await fetch("/api/jobs", { method: "POST", body: fd });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail || "Gagal memulai job");
  }
  return res.json();
}

export type CreateAudioJobInput = {
  url?: string;
  file?: File;
  duration_mode?: string;
  content_type?: string;
  language?: Language;
};

export async function createAudioJob(input: CreateAudioJobInput): Promise<{ job_id: string }> {
  const fd = new FormData();
  if (input.url) fd.append("url", input.url);
  if (input.file) fd.append("file", input.file);
  if (input.duration_mode) fd.append("duration_mode", input.duration_mode);
  if (input.content_type) fd.append("content_type", input.content_type);
  if (input.language) fd.append("language", input.language);

  const res = await fetch("/api/jobs/audio", { method: "POST", body: fd });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail || "Gagal memulai audio job");
  }
  return res.json();
}

// Ambil hasil audio job.
export async function getAudioJobResult(jobId: string): Promise<AudioJobResult> {
  const res = await fetch(`/api/jobs/audio/${jobId}/result`, { cache: "no-store" });
  if (!res.ok) throw new Error("Gagal ambil hasil audio");
  return res.json();
}

// Manual trim audio dari master atau auto clip.
export async function trimAudio(
  jobId: string,
  body: { start: number; end: number; source: string; label?: string }
): Promise<TrimResult> {
  const res = await fetch(`/api/jobs/audio/${jobId}/trim`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail || "Gagal memotong audio");
  }
  return res.json();
}

// Generate video on-demand dari auto clip audio.
export async function generateVideoFromAudio(
  jobId: string,
  body: { clip_id: number; aspect_ratio?: string; speaker_mode?: SpeakerMode }
): Promise<GenerateVideoResult> {
  const res = await fetch(`/api/jobs/audio/${jobId}/generate-video`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail || "Gagal generate video");
  }
  return res.json();
}

// URL video hasil (di-serve backend lewat proxy).
export function clipUrl(videoUrl: string): string {
  return `/api${videoUrl}`;
}

// Base backend langsung — dipakai untuk SSE agar tidak kena buffering proxy
// rewrite Next.js (yang menahan stream sampai koneksi tutup → progress "melompat").
const DIRECT_API =
  process.env.NEXT_PUBLIC_API_BASE || "http://localhost:8000";

export function streamUrl(jobId: string): string {
  return `${DIRECT_API}/jobs/${jobId}/stream`;
}

// Ambil hasil job (dipakai halaman Hasil & Editor).
export async function getResult(
  jobId: string,
): Promise<{
  message: string;
  clips: Clip[];
  project: Project;
  source: SourceInfo;
}> {
  const res = await fetch(`/api/jobs/${jobId}/result`, { cache: "no-store" });
  if (!res.ok) throw new Error("Gagal ambil hasil");
  return res.json();
}

// Info video sumber. `available` false bila source.mp4 sudah dibersihkan
// (project lama) → ganti layout (recut) dinonaktifkan; trim tetap bisa.
export type SourceInfo = {
  available: boolean;
};

// Potong klip hasil secara langsung (buang awal/akhir). Cepat, tak render ulang
// & tak butuh sumber. start/end RELATIF ke klip saat ini (detik).
export async function trimClip(
  jobId: string,
  clipId: number,
  body: { start: number; end: number },
): Promise<Clip> {
  const res = await fetch(`/api/jobs/${jobId}/clips/${clipId}/trim`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail || "Gagal memotong klip");
  }
  return res.json();
}

// Simpan edit title/caption satu klip (tanpa render ulang).
export async function patchClip(
  jobId: string,
  clipId: number,
  patch: { title?: string; caption?: string },
): Promise<Clip> {
  const res = await fetch(`/api/jobs/${jobId}/clips/${clipId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) throw new Error("Gagal menyimpan perubahan");
  return res.json();
}

// Render ulang satu klip dengan trim baru + layout pembicara. Memotong ulang
// dari video sumber di server (berat, butuh source.mp4 masih ada → 409 jika
// sudah dibersihkan). Mengembalikan klip terbaru.
export async function recutClip(
  jobId: string,
  clipId: number,
  body: { start_time?: number; end_time?: number; speaker_mode?: SpeakerMode },
): Promise<Clip> {
  const res = await fetch(`/api/jobs/${jobId}/clips/${clipId}/recut`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail || "Gagal render ulang klip");
  }
  return res.json();
}

export type Project = {
  id: string;
  title: string;
  saved: boolean;
  created_at: number;
  expires_at: number | null; // epoch detik; null jika sudah disave
  clip_count?: number;
};

// Rename project dan/atau tandai tersimpan (batal auto-hapus 24 jam).
export async function patchProject(
  jobId: string,
  patch: { title?: string; saved?: boolean },
): Promise<Project> {
  const res = await fetch(`/api/jobs/${jobId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) throw new Error("Gagal memperbarui project");
  return res.json();
}

export async function listProjects(): Promise<Project[]> {
  const res = await fetch("/api/projects", { cache: "no-store" });
  if (!res.ok) throw new Error("Gagal memuat daftar project");
  return (await res.json()).projects;
}
