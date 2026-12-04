import cv2
import numpy as np
import subprocess
import os
import threading
import time
import yaml
import json
from ultralytics import YOLO

# ==========================================
# 1. LOAD KONFIGURASI & MODEL YOLOv8
# ==========================================
# Root project = satu level di atas folder backend/ (tempat config.yaml berada).
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(_PROJECT_ROOT, 'config.yaml')
if os.path.exists(CONFIG_PATH):
    with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
        config = yaml.safe_load(f)
else:
    config = {'ai': {'face_interval': 15, 'smoothing': 0.03}}

# --- Runtime settings (panel Settings) ---
# settings_runtime.json menyimpan key FLAT ("video.yolo_conf", "stt_backend", dst).
# Cache per-mtime: file hanya dibaca ulang saat user menyimpan Settings, jadi
# loop deteksi per-frame tidak menyentuh disk.
_RT_CACHE = {"mtime": None, "data": {}}


def _runtime_cfg() -> dict:
    p = os.path.join(_PROJECT_ROOT, 'settings_runtime.json')
    try:
        mtime = os.path.getmtime(p)
    except OSError:
        return {}
    if _RT_CACHE["mtime"] != mtime:
        try:
            with open(p, encoding='utf-8') as f:
                _RT_CACHE["data"] = json.load(f)
            _RT_CACHE["mtime"] = mtime
        except (OSError, json.JSONDecodeError):
            return {}
    return _RT_CACHE["data"]


def _cfg_get(dot_path: str, default=None):
    """Prioritas setelan: settings_runtime.json (key flat) > config.yaml > default."""
    v = _runtime_cfg().get(dot_path)
    if v is not None:
        return v
    cur = config
    for part in dot_path.split('.'):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur

YOLO_MODEL_PATH = os.path.join(os.path.dirname(__file__), 'yolov8n-face.pt')

if not os.path.exists(YOLO_MODEL_PATH):
    print("="*70)
    print("❌ FATAL: File 'yolov8n-face.pt' tidak ditemukan di folder ClipSAI!")
    print("💡 SILAKAN DOWNLOAD TERLEBIH DAHULU!")
    print("="*70)
    raise FileNotFoundError("Model YOLOv8-Face tidak ditemukan.")

# Muat model ke GPU untuk pemrosesan instan, fallback ke CPU kalau CUDA bermasalah
# (lebih baik lambat daripada seluruh app crash saat startup).
model = YOLO(YOLO_MODEL_PATH)

# Satu lock GPU untuk SEMUA render wajah (job utama & recut per klip).
# Dulu recut (backend/api.py) memakai lock sendiri, jadi dua render berat bisa
# jalan bersamaan di GPU 8 GB yang sama dan saling memperlambat / rebutan VRAM.
render_lock = threading.Lock()
try:
    model.to('cuda')
    DEVICE = 0
except Exception as e:
    print(f"⚠️ Gagal load YOLO ke GPU ({e}), fallback ke CPU (deteksi wajah akan lebih lambat).")
    model.to('cpu')
    DEVICE = 'cpu'


def _detect_faces(frame):
    """Deteksi wajah YOLO; confidence dari Settings (video.yolo_conf)."""
    return model(frame, conf=float(_cfg_get('video.yolo_conf', 0.25)),
                 verbose=False, device=DEVICE)

# ==========================================
# 2. ACTIVE SPEAKER HEURISTIC - KONSTANTA
# ==========================================
# PENTING soal batasan pendekatan ini:
# Ini BUKAN active-speaker-detection berbasis audio (semacam TalkNet/Light-ASD yang
# mencocokkan gerak bibir dengan gelombang suara aktual). Itu butuh model terlatih
# khusus + sinkronisasi audio-video yang jauh lebih berat secara komputasi.
#
# Pendekatan di sini adalah heuristik ringan berbasis MOTION di area mulut: untuk
# setiap wajah yang terdeteksi YOLO, kita lacak posisinya antar-frame (tracking by
# IOU), lalu ukur seberapa besar perubahan piksel di crop area mulut/dagu tiap
# frame. Wajah yang areanya paling "ribut" secara konsisten dianggap sedang bicara,
# dengan hysteresis (SWITCH_MARGIN + SWITCH_HOLD_SECONDS) supaya kamera tidak
# lompat-lompat hanya karena satu orang mengangguk atau tertawa sebentar.
#
# Ini cukup efektif untuk setting podcast/interview yang duduk relatif diam (motion
# tubuh minim di luar area mulut), tapi bisa keliru kalau: pencahayaan sangat
# rendah, wajah gerak besar (menoleh cepat), atau dua orang tertawa/bicara
# bersamaan. Untuk akurasi setara produk seperti Opus Clip/Descript, langkah
# berikutnya adalah active speaker detection berbasis audio yang disinkronkan.
MOUTH_CROP_SIZE = (48, 32)       # ukuran resize crop mulut untuk hitung motion (kecil = murah)
MOTION_EMA_ALPHA = 0.35          # seberapa cepat skor motion tiap wajah mengikuti nilai baru
SWITCH_MARGIN = 1.25             # kandidat harus "ribut" >= sekian kali lipat dari speaker aktif
SWITCH_HOLD_SECONDS = 0.5        # kandidat harus unggul selama ini (detik) sebelum kamera pindah
TRACK_IOU_THRESHOLD = 0.3        # ambang IOU untuk mencocokkan wajah antar-frame deteksi
TRACK_MAX_MISSED_DETECTIONS = 3  # wajah dianggap hilang kalau gagal match sekian kali deteksi YOLO berturut-turut

# --- Split-screen (multispeaker) ---
# Untuk konten podcast/interview 2 orang, gaya Opus Clip: kedua wajah tampil
# BERSAMAAN dalam panel terpisah (atas-bawah untuk 9:16, kiri-kanan untuk
# landscape/square) alih-alih kamera memotong bergantian ke active speaker.
SPLIT_PANEL_GAP = 0              # jarak antar-panel dalam piksel (0 = mepet)
SPLIT_MIN_FACE_FRACTION = 0.05   # wajah lebih kecil dari sekian x lebar frame diabaikan (noise)


class _FaceTrack:
    """Satu wajah yang dilacak lintas frame. Bisa ada banyak track aktif sekaligus
    (beda dengan versi lama yang cuma melacak 1 wajah)."""

    __slots__ = ("track_id", "box", "prev_mouth_gray", "motion_ema", "missed_detections")

    def __init__(self, track_id: int, box: np.ndarray):
        self.track_id = track_id
        self.box = box
        self.prev_mouth_gray = None
        self.motion_ema = 0.0
        self.missed_detections = 0

    def box_area(self) -> float:
        return max(0.0, self.box[2] - self.box[0]) * max(0.0, self.box[3] - self.box[1])


def _iou(box_a: np.ndarray, box_b: np.ndarray) -> float:
    xa1, ya1 = max(box_a[0], box_b[0]), max(box_a[1], box_b[1])
    xa2, ya2 = min(box_a[2], box_b[2]), min(box_a[3], box_b[3])
    inter_w, inter_h = max(0.0, xa2 - xa1), max(0.0, ya2 - ya1)
    inter = inter_w * inter_h
    if inter <= 0:
        return 0.0
    area_a = max(0.0, box_a[2] - box_a[0]) * max(0.0, box_a[3] - box_a[1])
    area_b = max(0.0, box_b[2] - box_b[0]) * max(0.0, box_b[3] - box_b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _update_tracks_with_detections(tracks: list, boxes_xyxy: list) -> list:
    """Cocokkan deteksi YOLO baru ke track yang sudah ada (greedy IOU matching).
    Wajah baru yang tak cocok ke track manapun jadi track baru. Track lama yang
    tak match cukup lama (TRACK_MAX_MISSED_DETECTIONS) dibuang, supaya kamera
    tidak "nge-lock" ke wajah yang sudah lama keluar frame."""
    unmatched_boxes = list(range(len(boxes_xyxy)))
    for track in tracks:
        best_iou, best_j = 0.0, -1
        for j in unmatched_boxes:
            iou_val = _iou(track.box, boxes_xyxy[j])
            if iou_val > best_iou:
                best_iou, best_j = iou_val, j
        if best_iou >= TRACK_IOU_THRESHOLD:
            track.box = boxes_xyxy[best_j]
            track.missed_detections = 0
            unmatched_boxes.remove(best_j)
        else:
            track.missed_detections += 1

    tracks = [t for t in tracks if t.missed_detections <= TRACK_MAX_MISSED_DETECTIONS]

    next_id = (max((t.track_id for t in tracks), default=-1)) + 1
    for j in unmatched_boxes:
        tracks.append(_FaceTrack(next_id, boxes_xyxy[j]))
        next_id += 1

    return tracks


def _mouth_region_gray(frame: np.ndarray, box: np.ndarray):
    """Ambil crop area mulut/dagu (bagian bawah bounding box wajah), grayscale, resize kecil.
    Dipakai sebagai proxy murah untuk 'seberapa banyak wajah ini bergerak bicara',
    tanpa perlu model landmark wajah terpisah."""
    x1, y1, x2, y2 = box
    h = y2 - y1
    mouth_y1 = y1 + h * 0.55   # mulai dari ~55% tinggi wajah ke bawah (lewati hidung)
    mouth_y2 = y2 + h * 0.08   # sedikit melebihi dagu, menoleransi jitter box
    x1i, x2i = int(max(0, x1)), int(max(0, x2))
    y1i, y2i = int(max(0, mouth_y1)), int(max(0, mouth_y2))
    if x2i <= x1i or y2i <= y1i:
        return None
    crop = frame[y1i:y2i, x1i:x2i]
    if crop.size == 0:
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, MOUTH_CROP_SIZE, interpolation=cv2.INTER_AREA)


def _update_motion_scores(tracks: list, frame: np.ndarray) -> None:
    """Update skor motion (EMA) tiap track berdasarkan frame saat ini. Dipanggil TIAP
    frame (bukan cuma saat YOLO jalan) supaya sinyal gerak mulut cukup rapat untuk
    bisa dibedakan antar wajah."""
    for track in tracks:
        mouth_gray = _mouth_region_gray(frame, track.box)
        if mouth_gray is None:
            continue
        if track.prev_mouth_gray is not None:
            diff = cv2.absdiff(mouth_gray, track.prev_mouth_gray)
            motion = float(np.mean(diff))
            track.motion_ema = track.motion_ema * (1 - MOTION_EMA_ALPHA) + motion * MOTION_EMA_ALPHA
        track.prev_mouth_gray = mouth_gray


def _pick_active_speaker(tracks: list, current_active_id, candidate_state: dict, hold_frames: int):
    """Pilih track mana yang jadi 'active speaker' sekarang, dengan hysteresis supaya
    kamera tidak lompat-lompat tiap ada gerak kecil (mis. mengangguk sebentar)."""
    if not tracks:
        return current_active_id, candidate_state

    by_id = {t.track_id: t for t in tracks}

    if current_active_id not in by_id:
        # Speaker aktif sebelumnya sudah hilang dari frame -> pilih wajah terbesar
        # (paling dekat kamera / paling menonjol) sebagai titik awal baru.
        best = max(tracks, key=lambda t: t.box_area())
        return best.track_id, {}

    current_score = by_id[current_active_id].motion_ema
    best_candidate = max(tracks, key=lambda t: t.motion_ema)

    if best_candidate.track_id == current_active_id:
        return current_active_id, {}

    if best_candidate.motion_ema > current_score * SWITCH_MARGIN:
        streak = candidate_state.get(best_candidate.track_id, 0) + 1
        if streak >= hold_frames:
            return best_candidate.track_id, {}
        return current_active_id, {best_candidate.track_id: streak}

    return current_active_id, {}


class _PanelCam:
    """Kamera virtual satu panel split-screen: menyimpan pusat crop yang dihaluskan
    (EMA) untuk SATU wajah yang ditugaskan ke panel ini. Kalau wajahnya sedang
    hilang dari frame, panel tetap menahan posisi terakhir (panel dipertahankan),
    bukan melompat ke tengah — sesuai perilaku yang diinginkan untuk podcast."""

    __slots__ = ("track_id", "cx", "cy", "locked")

    def __init__(self, track_id):
        self.track_id = track_id
        self.cx = None
        self.cy = None
        self.locked = False

    def update(self, box, smoothing: float) -> None:
        x1, y1, x2, y2 = box
        w, h = x2 - x1, y2 - y1
        tx = x1 + w / 2
        ty = y1 + h / 2 - (h * 0.2)  # angkat sedikit ke dahi (samakan gaya single-cam)
        if not self.locked or self.cx is None:
            self.cx, self.cy = tx, ty
            self.locked = True
        else:
            self.cx = self.cx * (1 - smoothing) + tx * smoothing
            self.cy = self.cy * (1 - smoothing) + ty * smoothing


def _panel_layout(n: int, portrait: bool) -> list:
    """Kembalikan daftar baris, tiap baris = jumlah panel di baris itu. Tiap baris
    bisa beda jumlah panel (mis. 3 orang di potret = [1, 2] → 1 atas, 2 bawah).

      - 2 panel: potret → [1, 1] (atas-bawah); landscape → [2] (kiri-kanan)
      - 3 panel: potret → [1, 2] (1 atas, 2 bawah); landscape → [2, 1]
      - 4 panel: grid 2x2 → [2, 2]
    """
    if n <= 2:
        return [1, 1] if portrait else [2]
    if n == 3:
        return [1, 2] if portrait else [2, 1]
    return [2, 2]  # 4


def _panel_rects(n: int, target_w: int, target_h: int, gap: int = 0) -> list:
    """Hitung persegi (x, y, w, h) untuk n panel di dalam kanvas target, mengikuti
    _panel_layout. Baris bisa punya jumlah panel berbeda. Sisa piksel akibat
    pembagian tak bulat diserap panel/baris terakhir supaya menutupi kanvas penuh."""
    portrait = target_h >= target_w
    layout = _panel_layout(n, portrait)
    rows = len(layout)

    rects = []
    for r, cols in enumerate(layout):
        y = r * (target_h // rows)
        h = (target_h - y) if r == rows - 1 else (target_h // rows)
        if gap and r < rows - 1:
            h -= gap
        for c in range(cols):
            x = c * (target_w // cols)
            w = (target_w - x) if c == cols - 1 else (target_w // cols)
            if gap and c < cols - 1:
                w -= gap
            rects.append((x, y, w, h))
    return rects


def _crop_panel(frame, cx, cy, panel_w: int, panel_h: int):
    """Crop area dari frame sumber dengan rasio panel target, berpusat di (cx, cy),
    lalu resize ke ukuran panel. Crop dijaga selalu muat di dalam frame sumber."""
    fh, fw = frame.shape[:2]
    panel_aspect = panel_w / panel_h
    crop_h = fh
    crop_w = int(round(fh * panel_aspect))
    if crop_w > fw:
        crop_w = fw
        crop_h = int(round(fw / panel_aspect))
    if cx is None:
        cx = fw / 2
    if cy is None:
        cy = fh / 2
    x1 = int(max(0, min(cx - crop_w / 2, fw - crop_w)))
    y1 = int(max(0, min(cy - crop_h / 2, fh - crop_h)))
    crop = frame[y1:y1 + crop_h, x1:x1 + crop_w]
    if crop.size == 0:
        crop = frame
    return cv2.resize(crop, (panel_w, panel_h), interpolation=cv2.INTER_AREA)


def _assign_panels(tracks: list, panels: list, frame_w: int) -> None:
    """Tugaskan wajah ke panel secara stabil. Panel yang track-nya masih ada
    dibiarkan. Panel yang track-nya hilang diisi wajah lain yang belum punya panel
    (dipilih dari yang terbesar). Assignment 'lengket' supaya orang tidak
    tiba-tiba tukar posisi panel di tengah klip."""
    by_id = {t.track_id: t for t in tracks}
    min_area_side = frame_w * SPLIT_MIN_FACE_FRACTION
    valid = [
        t for t in tracks
        if (t.box[2] - t.box[0]) >= min_area_side
    ]
    assigned_ids = {p.track_id for p in panels if p.track_id in by_id}

    for panel in panels:
        if panel.track_id in by_id:
            continue  # track masih ada → pertahankan panel (jangan reset posisi)
        # cari wajah bebas terbesar untuk mengisi panel yang kosong
        free = [t for t in valid if t.track_id not in assigned_ids]
        if free:
            newcomer = max(free, key=lambda t: t.box_area())
            panel.track_id = newcomer.track_id
            panel.locked = False  # snap ke wajah baru, jangan seret dari posisi lama
            assigned_ids.add(newcomer.track_id)


def _get_reliable_fps(cap: cv2.VideoCapture, video_path: str) -> float:
    """cv2.CAP_PROP_FPS kadang mengembalikan nilai tidak valid (0 atau negatif,
    mis. -1.0) untuk file hasil potong ffmpeg yang metadata durasinya "aneh"
    (biasanya klip yang sangat pendek atau start/end-nya mepet ujung video
    sumber). Kalau itu terjadi, fallback ke ffprobe yang jauh lebih reliable
    untuk baca frame rate stream video. Kalau semua gagal, pakai default aman."""
    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps and fps > 0:
        return fps

    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=r_frame_rate",
             "-of", "default=noprint_wrappers=1:nokey=1", video_path],
            capture_output=True, text=True, timeout=15
        )
        raw = result.stdout.strip()
        if "/" in raw:
            num_str, den_str = raw.split("/")
            den = float(den_str)
            if den > 0:
                return float(num_str) / den
        elif raw:
            parsed = float(raw)
            if parsed > 0:
                return parsed
    except Exception as e:
        print(f"⚠️ Gagal baca fps via ffprobe fallback ({video_path}): {e}")

    print(f"⚠️ FPS tidak terbaca sama sekali untuk {video_path}, pakai default 30fps.")
    return 30.0


def track_and_crop(input_video: str, output_video: str, face_interval: int = 4,
                   smoothing: float = 0.03, target_w: int = 1080, target_h: int = 1920) -> bool:
    """
    Melacak SEMUA wajah dengan YOLOv8 (Smart Frame-Skipping untuk kecepatan render),
    memilih "active speaker" lewat heuristik motion area mulut + hysteresis, lalu
    crop kamera mengikuti wajah tersebut dengan Exponential Moving Average (EMA)
    untuk kelancaran gerakan.

    Dimensi output diatur lewat target_w x target_h (mendukung 9:16, 16:9, 1:1, 4:5).
    Area crop di frame sumber dihitung mengikuti aspect ratio target tersebut.
    """
    if not os.path.exists(input_video):
        print(f"❌ Input video tidak ditemukan: {input_video}")
        return False

    # Windows: ffmpeg bisa belum melepas file handle saat subprocess.run kembali.
    # Retry buka VideoCapture beberapa kali dengan jeda singkat.
    cap = None
    for attempt in range(10):
        cap = cv2.VideoCapture(input_video)
        width  = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps    = _get_reliable_fps(cap, input_video)
        if width > 0 and height > 0 and fps > 0:
            break
        cap.release()
        time.sleep(0.2)

    if width == 0 or height == 0 or fps <= 0:
        if cap:
            cap.release()
        print(f"❌ Gagal baca metadata video (mungkin file masih terkunci): {input_video}")
        return False

    # Serialkan render wajah lintas job utama & recut (lock GPU bersama).
    with render_lock:
        return _track_and_crop(
            input_video, output_video, face_interval, smoothing,
            target_w, target_h, width, height, fps,
        )


def _track_and_crop(input_video: str, output_video: str, face_interval: int = 4,
                    smoothing: float = 0.03, target_w: int = 1080, target_h: int = 1920,
                    width: int = 0, height: int = 0, fps: float = 0.0) -> bool:
    """Inti kamera tunggal; pemanggil sudah memegang render_lock."""
    # Aspect ratio target (mis. 1080/1920 = 0.5625 untuk 9:16). Area crop di frame
    # sumber dihitung agar rasionya sama persis dengan dimensi output yang diminta.
    target_aspect = target_w / target_h

    # Koordinat awal diatur di tengah layar video original
    current_x = width / 2
    current_y = height / 2

    # Pipeline Output FFmpeg dipercepat dengan Hardware Accelerated NVIDIA NVENC Encoder
    # Input 0 = frame video hasil crop (dari pipe), Input 1 = video asli (sumber audio).
    # Tanpa input 1 + mapping ini, output TIDAK AKAN PUNYA AUDIO SAMA SEKALI.
    # Encoder & audio dipakai bersama dengan track_and_split lewat _build_nvenc_command
    # (auto-deteksi NVENC → fallback libx264 di mesin tanpa GPU NVIDIA).
    command = _build_nvenc_command(input_video, output_video, target_w, target_h, fps)

    ffmpeg_process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    # Buka video untuk membaca frame
    cap = cv2.VideoCapture(input_video)

    frame_count = 0
    has_locked = False  # True setelah wajah pertama kali terdeteksi & kamera "snap" ke sana
    # Menghitung seberapa sering YOLO dijalankan (Default: tiap 4 frame sekali untuk boost 3-4x kecepatan)
    frame_skip_interval = int(face_interval) if face_interval > 0 else 4
    hold_frames = max(1, int(round(SWITCH_HOLD_SECONDS * fps)))

    tracks: list = []          # semua wajah yang sedang dilacak saat ini (bisa >1 untuk podcast)
    active_track_id = None     # id track yang sedang dianggap "active speaker"
    candidate_state: dict = {} # streak counter untuk hysteresis switch speaker

    frame_loop_error = None
    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            # --- STRATEGI OPTIMASI: SMART FRAME SKIPPING ---
            if frame_count % frame_skip_interval == 0:
                # Deteksi wajah (SEMUA wajah, bukan cuma 1) hanya dilakukan pada interval tertentu
                results = _detect_faces(frame)
                boxes = results[0].boxes
                boxes_xyxy = [b.xyxy[0].cpu().numpy() for b in boxes] if len(boxes) > 0 else []
                tracks = _update_tracks_with_detections(tracks, boxes_xyxy)

            # Skor motion mulut diupdate TIAP frame (bukan cuma saat YOLO jalan) supaya
            # sinyal "siapa yang lagi ribut mulutnya" cukup rapat untuk dibedakan.
            _update_motion_scores(tracks, frame)

            active_track_id, candidate_state = _pick_active_speaker(
                tracks, active_track_id, candidate_state, hold_frames
            )
            active_box = None
            if active_track_id is not None:
                active_box = next((t.box for t in tracks if t.track_id == active_track_id), None)

            # Terapkan pergerakan kamera halus jika ada active speaker terdeteksi
            if active_box is not None:
                x1_f, y1_f, x2_f, y2_f = active_box
                w_f = x2_f - x1_f
                h_f = y2_f - y1_f

                target_x = x1_f + w_f / 2
                target_y = y1_f + h_f / 2 - (h_f * 0.2)  # Mengangkat kamera sedikit ke atas dahi pembicara

                if not has_locked:
                    # Deteksi pertama kali: langsung snap ke posisi wajah, jangan
                    # merangkak pelan-pelan dari tengah frame (itu yang bikin kamera
                    # kelihatan "tidak fokus ke pembicara" di awal klip).
                    current_x, current_y = target_x, target_y
                    has_locked = True
                else:
                    # Selanjutnya baru dihaluskan dengan Exponential Moving Average
                    current_x = current_x * (1 - smoothing) + target_x * smoothing
                    current_y = current_y * (1 - smoothing) + target_y * smoothing

            # Tentukan batas bounding box crop mengikuti aspect ratio target.
            # Mulai dari crop setinggi frame, lalu lebar mengikuti rasio target.
            # Kalau lebar hasil melebihi frame sumber (mis. target landscape 16:9
            # pada sumber yang lebih sempit), balik: kunci lebar ke frame lalu
            # turunkan tingginya. Ini menjaga crop selalu muat di dalam frame sumber.
            crop_w = int(round(height * target_aspect))
            crop_h = height
            if crop_w > width:
                crop_w = width
                crop_h = int(round(width / target_aspect))

            x1 = int(max(0, min(current_x - crop_w / 2, width - crop_w)))
            y1 = int(max(0, min(current_y - crop_h / 2, height - crop_h)))
            x2 = x1 + crop_w
            y2 = y1 + crop_h

            cropped = frame[y1:y2, x1:x2]
            resized = cv2.resize(cropped, (target_w, target_h), interpolation=cv2.INTER_AREA)

            # Tulis frame matriks langsung ke pipe stream FFmpeg
            ffmpeg_process.stdin.write(resized.tobytes())
            frame_count += 1

    except Exception as e:
        frame_loop_error = e
        print(f"⚠️ Kesalahan komputasi frame aktif: {e}")

    finally:
        cap.release()
        stderr_output = b""
        if ffmpeg_process.stdin:
            try:
                ffmpeg_process.stdin.close()
            except Exception:
                pass
        try:
            _, stderr_output = ffmpeg_process.communicate(timeout=60)
        except Exception:
            ffmpeg_process.kill()
            ffmpeg_process.wait()

    if frame_loop_error is not None:
        return False

    if ffmpeg_process.returncode != 0:
        err_text = stderr_output.decode(errors='ignore')[-2000:] if stderr_output else "(tidak ada output stderr)"
        print(f"❌ FFmpeg gagal (exit code {ffmpeg_process.returncode}) untuk {output_video}:\n{err_text}")
        return False

    if not has_locked:
        print(f"⚠️ Tidak ada wajah terdeteksi sama sekali di {input_video} - kamera diam di tengah frame sepanjang klip.")

    return True


def _video_encoder() -> str:
    """Deteksi encoder hardware sekali (h264_nvenc bila ada, selain itu libx264).

    Dulu NVENC di-hardcode → di mesin tanpa NVIDIA (atau NVENC tak tersedia)
    seluruh render wajah gagal. Hasil deteksi di-cache di modul.
    """
    global _CACHED_ENCODER
    if _CACHED_ENCODER is not None:
        return _CACHED_ENCODER
    try:
        out = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=10,
        ).stdout
        _CACHED_ENCODER = "h264_nvenc" if "h264_nvenc" in out else "libx264"
    except Exception:
        _CACHED_ENCODER = "libx264"
    return _CACHED_ENCODER


_CACHED_ENCODER: str | None = None


def _encoder_args() -> list:
    """Argumen ffmpeg untuk encoder video yang tersedia.
    Preset & CRF/CQ bisa diatur dari Settings (video.video_preset / video.video_crf)."""
    preset = str(_cfg_get('video.video_preset', 'p4'))
    crf = str(int(_cfg_get('video.video_crf', 22)))
    if _video_encoder() == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", preset, "-cq", crf, "-rc", "constqp"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", crf]


def _build_nvenc_command(input_video: str, output_video: str, target_w: int,
                         target_h: int, fps: float) -> list:
    """Perintah ffmpeg untuk menerima rawvideo dari pipe + audio dari sumber.
    Dipakai bersama oleh track_and_crop (kamera tunggal) & track_and_split
    (split-screen) — sama-sama menulis frame BGR mentah ke stdin ffmpeg."""
    return [
        "ffmpeg", "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "bgr24",
        "-s", f"{target_w}x{target_h}",
        "-r", str(fps),
        "-i", "-",
        "-i", input_video,
        "-map", "0:v:0",
        "-map", "1:a:0?",
        *_encoder_args(),
        "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        "-shortest",
        output_video,
    ]


def track_and_split(input_video: str, output_video: str, face_interval: int = 4,
                    smoothing: float = 0.03, target_w: int = 1080, target_h: int = 1920,
                    max_panels: int = 2) -> bool:
    """Render SPLIT-SCREEN multispeaker: sampai `max_panels` wajah ditampilkan
    BERSAMAAN dalam panel terpisah (bukan kamera memotong bergantian).

    Tata letak panel mengikuti aspect ratio output:
      - potret (target lebih tinggi dari lebar, mis. 9:16) → panel ditumpuk vertikal
      - selain itu (landscape / square) → panel bersebelahan horizontal

    Tiap panel punya kamera virtual sendiri (_PanelCam) yang mengikuti satu wajah
    dengan penghalusan EMA. Kalau seseorang keluar frame, panelnya menahan posisi
    terakhir sampai ada wajah lain yang mengisinya. Kalau hanya satu wajah
    terdeteksi, sisa panel menampilkan wajah yang sama (tetap simetris) — untuk
    konten yang memang cuma satu orang, pakai track_and_crop saja.
    """
    if not os.path.exists(input_video):
        print(f"❌ Input video tidak ditemukan: {input_video}")
        return False

    max_panels = max(2, int(max_panels))

    # Serialkan render wajah lintas job utama & recut (lock GPU bersama).
    with render_lock:
        return _track_and_split(
            input_video, output_video, face_interval, smoothing,
            target_w, target_h, max_panels,
        )


def _track_and_split(input_video: str, output_video: str, face_interval: int = 4,
                     smoothing: float = 0.03, target_w: int = 1080, target_h: int = 1920,
                     max_panels: int = 2) -> bool:
    """Inti split-screen; pemanggil sudah memegang render_lock."""
    # Windows: ffmpeg bisa belum melepas file handle saat subprocess.run kembali.
    cap = None
    for attempt in range(10):
        cap = cv2.VideoCapture(input_video)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = _get_reliable_fps(cap, input_video)
        if width > 0 and height > 0 and fps > 0:
            break
        cap.release()
        time.sleep(0.2)

    if width == 0 or height == 0 or fps <= 0:
        if cap:
            cap.release()
        print(f"❌ Gagal baca metadata video (mungkin file masih terkunci): {input_video}")
        return False

    # Geometri tiap panel (mendukung 2 split & grid 3-4 orang).
    rects = _panel_rects(max_panels, target_w, target_h, SPLIT_PANEL_GAP)

    command = _build_nvenc_command(input_video, output_video, target_w, target_h, fps)
    ffmpeg_process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )

    frame_count = 0
    frame_skip_interval = int(face_interval) if face_interval > 0 else 4
    tracks: list = []
    panels = [_PanelCam(None) for _ in range(max_panels)]
    any_face = False

    frame_loop_error = None
    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                break

            if frame_count % frame_skip_interval == 0:
                results = _detect_faces(frame)
                boxes = results[0].boxes
                boxes_xyxy = [b.xyxy[0].cpu().numpy() for b in boxes] if len(boxes) > 0 else []
                tracks = _update_tracks_with_detections(tracks, boxes_xyxy)
                _assign_panels(tracks, panels, width)

            by_id = {t.track_id: t for t in tracks}
            if by_id:
                any_face = True

            # Fallback: panel yang belum punya wajah valid diisi wajah terbesar yang
            # ada, supaya layar tidak pernah menampilkan panel kosong/hitam.
            fallback_box = None
            if tracks:
                fallback_box = max(tracks, key=lambda t: t.box_area()).box

            # Render tiap panel lalu tempel ke kanvas output.
            canvas = np.zeros((target_h, target_w, 3), dtype=np.uint8)
            for idx, panel in enumerate(panels):
                box = by_id[panel.track_id].box if panel.track_id in by_id else None
                if box is not None:
                    panel.update(box, smoothing)
                    use_cx, use_cy = panel.cx, panel.cy
                elif panel.locked:
                    use_cx, use_cy = panel.cx, panel.cy  # tahan posisi terakhir
                elif fallback_box is not None:
                    fb = fallback_box
                    use_cx = fb[0] + (fb[2] - fb[0]) / 2
                    use_cy = fb[1] + (fb[3] - fb[1]) / 2
                else:
                    use_cx, use_cy = width / 2, height / 2

                px, py, pw, ph = rects[idx]
                sub = _crop_panel(frame, use_cx, use_cy, pw, ph)
                canvas[py:py + ph, px:px + pw] = sub

            ffmpeg_process.stdin.write(canvas.tobytes())
            frame_count += 1

    except Exception as e:
        frame_loop_error = e
        print(f"⚠️ Kesalahan komputasi frame split-screen: {e}")
    finally:
        cap.release()
        stderr_output = b""
        if ffmpeg_process.stdin:
            try:
                ffmpeg_process.stdin.close()
            except Exception:
                pass
        try:
            _, stderr_output = ffmpeg_process.communicate(timeout=60)
        except Exception:
            ffmpeg_process.kill()
            ffmpeg_process.wait()

    if frame_loop_error is not None:
        return False

    if ffmpeg_process.returncode != 0:
        err_text = stderr_output.decode(errors='ignore')[-2000:] if stderr_output else "(tidak ada output stderr)"
        print(f"❌ FFmpeg gagal (exit code {ffmpeg_process.returncode}) untuk {output_video}:\n{err_text}")
        return False

    if not any_face:
        print(f"⚠️ Tidak ada wajah terdeteksi di {input_video} - split-screen menampilkan frame tengah.")

    return True


def count_speakers(input_video: str, sample_frames: int = 20, max_panels: int = 4) -> int:
    """Perkirakan jumlah pembicara (wajah) menonjol di klip, untuk mode AUTO.

    Mengambil beberapa frame merata sepanjang klip, menjalankan YOLO, dan menghitung
    berapa banyak wajah cukup besar (>= SPLIT_MIN_FACE_FRACTION lebar frame) yang
    muncul secara konsisten (di mayoritas sampel). Ini murah — hanya `sample_frames`
    kali inferensi, bukan tiap frame. Return dibatasi ke [1, max_panels].
    """
    if not os.path.exists(input_video):
        return 1
    # Windows: ffmpeg bisa belum melepas file handle saat subprocess.run kembali.
    cap = None
    for attempt in range(10):
        cap = cv2.VideoCapture(input_video)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        if total > 0 and width > 0:
            break
        cap.release()
        time.sleep(0.2)

    if total <= 0 or width <= 0:
        if cap:
            cap.release()
        return 1

    min_side = width * SPLIT_MIN_FACE_FRACTION
    step = max(1, total // max(1, sample_frames))
    counts = []
    idx = 0
    while idx < total and len(counts) < sample_frames:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ret, frame = cap.read()
        if not ret:
            break
        results = _detect_faces(frame)
        boxes = results[0].boxes
        big = 0
        for b in boxes:
            x1, y1, x2, y2 = b.xyxy[0].cpu().numpy()
            if (x2 - x1) >= min_side:
                big += 1
        counts.append(big)
        idx += step
    cap.release()

    if not counts:
        return 1
    # Median cenderung UNDERCOUNT untuk podcast: kalau salah satu orang sesaat
    # menoleh/tertutup, banyak frame turun ke 1 wajah dan median ikut jadi 1.
    # Sebagai gantinya ambil jumlah wajah TERBANYAK yang masih muncul di porsi
    # frame cukup signifikan (>= CONSISTENCY). Ini menganggap "orang ke-N ada"
    # kalau dia terlihat di sebagian besar klip, bukan harus di tiap frame.
    CONSISTENCY = 0.4
    n_samples = len(counts)
    best = 1
    for c in range(2, max_panels + 1):
        seen = sum(1 for x in counts if x >= c)
        if seen / n_samples >= CONSISTENCY:
            best = c
    return max(1, min(best, max_panels))


def render_clip(input_video: str, output_video: str, mode: str = "single",
                face_interval: int = 4, smoothing: float = 0.03,
                target_w: int = 1080, target_h: int = 1920,
                max_panels: int = 4) -> bool:
    """Dispatcher tunggal yang dipakai pipeline. `mode`:
      - "single" : kamera tunggal mengikuti active speaker (track_and_crop)
      - "split"  : paksa split-screen (track_and_split); jumlah panel = jumlah
                   wajah terdeteksi, dibatasi [2, max_panels]
      - "auto"   : deteksi jumlah wajah → 1 orang pakai single, >=2 pakai split

    Selalu fallback aman ke single kalau split gagal atau wajah < 2.
    """
    mode = (mode or "single").lower()

    if mode == "auto":
        n = count_speakers(input_video, max_panels=max_panels)
        mode = "split" if n >= 2 else "single"
        panels = n
    elif mode == "split":
        panels = count_speakers(input_video, max_panels=max_panels)
        if panels < 2:
            mode = "single"
    else:
        panels = 1

    if mode == "split":
        ok = track_and_split(
            input_video, output_video,
            face_interval=face_interval, smoothing=smoothing,
            target_w=target_w, target_h=target_h,
            max_panels=max(2, min(panels, max_panels)),
        )
        if ok:
            return True
        # Split gagal → jangan biarkan klip hilang, coba kamera tunggal.
        print(f"⚠️ Split-screen gagal untuk {input_video}, fallback ke kamera tunggal.")

    return track_and_crop(
        input_video, output_video,
        face_interval=face_interval, smoothing=smoothing,
        target_w=target_w, target_h=target_h,
    )
