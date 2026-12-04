// Store in-memory sederhana untuk membawa pilihan upload dari halaman Upload
// ke halaman Settings. Navigasi Next.js (router.push) bersifat client-side,
// jadi state modul ini bertahan antar-halaman selama tidak ada full reload.
//
// Catatan: File tidak bisa diserialisasi ke sessionStorage, jadi disimpan di
// memori. Jika user me-refresh halaman Settings, store kosong → balik ke Upload.

export type Mode = "video" | "audio";

export type PendingUpload = {
  file: File | null;
  url: string;
  label: string; // teks yang ditampilkan (nama file / URL)
  mode: Mode;
};

let pending: PendingUpload | null = null;

export function setPendingUpload(p: PendingUpload) {
  pending = p;
}

export function getPendingUpload(): PendingUpload | null {
  return pending;
}

export function clearPendingUpload() {
  pending = null;
}
