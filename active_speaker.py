import cv2
import numpy as np
import subprocess
import os
import yaml
from ultralytics import YOLO

# ==========================================
# 1. LOAD KONFIGURASI & MODEL YOLOv8
# ==========================================
CONFIG_PATH = os.path.join(os.path.dirname(__file__), 'config.yaml')
if os.path.exists(CONFIG_PATH):
    with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
        config = yaml.safe_load(f)
else:
    config = {'ai': {'face_interval': 15, 'smoothing': 0.03}}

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
try:
    model.to('cuda')
    DEVICE = 0
except Exception as e:
    print(f"⚠️ Gagal load YOLO ke GPU ({e}), fallback ke CPU (deteksi wajah akan lebih lambat).")
    model.to('cpu')
    DEVICE = 'cpu'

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

    cap = cv2.VideoCapture(input_video)
    width  = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps    = _get_reliable_fps(cap, input_video)

    if width == 0 or height == 0 or fps <= 0:
        return False

    # Aspect ratio target (mis. 1080/1920 = 0.5625 untuk 9:16). Area crop di frame
    # sumber dihitung agar rasionya sama persis dengan dimensi output yang diminta.
    target_aspect = target_w / target_h

    # Koordinat awal diatur di tengah layar video original
    current_x = width / 2
    current_y = height / 2

    # Pipeline Output FFmpeg dipercepat dengan Hardware Accelerated NVIDIA NVENC Encoder
    # Input 0 = frame video hasil crop (dari pipe), Input 1 = video asli (sumber audio).
    # Tanpa input 1 + mapping ini, output TIDAK AKAN PUNYA AUDIO SAMA SEKALI.
    command = [
        "ffmpeg", "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "bgr24",
        "-s", f"{target_w}x{target_h}",
        "-r", str(fps),
        "-i", "-",
        "-i", input_video,
        "-map", "0:v:0",
        "-map", "1:a:0?",       # "?" = opsional, tidak error kalau sumber tidak ada audio
        "-c:v", "h264_nvenc",  # MENGGUNAKAN ENCODER HARDWARE NVIDIA GPU
        "-preset", "p4",        # Keseimbangan kecepatan dan ketajaman gambar
        "-cq", "22",            # Kualitas visual tinggi konstan
        "-rc", "constqp",
        "-pix_fmt", "yuv420p",
        # PENTING: audio di sini TIDAK di-re-encode (bukan "-c:a aac" lagi). Audio sudah
        # di-encode sekali di stage cutting sebelumnya (_cut_clip di app.py) - encode AAC
        # dua kali berturut-turut (encode->decode->encode) menurunkan kualitas audio dan
        # sering terdengar pecah/artifact, apalagi sumbernya (YouTube) sudah lossy dari awal.
        # Di sini kita cuma crop VIDEO-nya, audio harus lewat apa adanya.
        "-c:a", "copy",
        "-shortest",
        output_video
    ]

    ffmpeg_process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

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
                results = model(frame, verbose=False, device=DEVICE)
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
