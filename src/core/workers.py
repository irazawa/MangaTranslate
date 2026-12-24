# Manga OCR & Typeset Tool v14.9.9.16
# ==============================
# ?? Import modul bawaan Python (hanya yang digunakan di workers)
# ==============================
import os
import sys
import time
import json
import re
import copy
import base64
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

# ==============================
# ?? Library pihak ketiga (hanya yang digunakan)
# ==============================
import warnings
warnings.filterwarnings("ignore", category=FutureWarning, message=".*resume_download.*")
warnings.filterwarnings("ignore", message=r".*You are using `torch.load` with `weights_only=False`.*")

import numpy as np
import cv2
import requests
from PIL import Image

# ==============================
# ?? PyQt5 (hanya yang digunakan)
# ==============================
from PyQt5.QtGui import QPolygon, QImage, QPainter
from PyQt5.QtCore import Qt, QRect, QPoint, pyqtSignal, QThread, QObject

from src.core.config import *
from src.utils.helpers import *
from src.utils.geometry import *
from src.core.models import EnhancedResult
from src.core.cache import ocr_translation_cache, ResultCache
from src.core.prompts import indonesian_slang_rule
from src.core.project_archive import (
    ProjectWriteCancelledError,
    decode_cleaned_image,
    safe_open_pil,
    write_project_archive,
    write_typeset_cbz,
    write_typeset_pdf,
)

class WorkerSignals(QObject):
    finished = pyqtSignal()      # Sinyal jika proses selesai
    error = pyqtSignal(str)      # Sinyal jika terjadi error, membawa pesan error
    progress = pyqtSignal(int, str) # Sinyal progress dengan persentase dan pesan status


# Sinyal untuk detektor otomatis (Bubble atau Teks)
class AutoDetectorSignals(WorkerSignals):
    detection_complete = pyqtSignal(str, list) # Sinyal jika deteksi selesai: image_path, list of dicts {'polygon': QPolygon, 'text': str|None}
    overall_progress = pyqtSignal(int, str)      # Sinyal progress keseluruhan (persentase & status)


# Sinyal khusus untuk pemrosesan antrian pekerjaan
class QueueProcessorSignals(WorkerSignals):
    job_complete = pyqtSignal(str, object, str, str)  # image_path, new_area, original_text, translated_text
    queue_status = pyqtSignal(int)          # Sinyal jumlah item dalam antrian
    worker_finished = pyqtSignal(int)           # Sinyal saat 1 worker selesai (dengan ID worker)
    status_update = pyqtSignal(str)     # Sinyal update status bar (aman dari thread)
    stage = pyqtSignal(int, str, str, str)  # worker_id, tahap (job/ocr/translate/api_wait), detail, label model


# Sinyal khusus untuk pemrosesan batch (sekumpulan pekerjaan)
class BatchProcessorSignals(WorkerSignals):
    batch_job_complete = pyqtSignal(str, object, str, str)  # image_path, new_area, original_text, translated_text
    batch_finished = pyqtSignal()           # Sinyal jika semua batch selesai
    batch_progress = pyqtSignal(int, int, str, str)  # selesai, total, nama halaman berjalan, label model
    info = pyqtSignal(str)                  # Pesan informasi non-fatal untuk status bar


# Sinyal khusus untuk penyimpanan hasil batch
class BatchSaveSignals(WorkerSignals):
    file_saved = pyqtSignal(str)            # Sinyal jika file berhasil disimpan


def _atomic_save_qimage(
    qimage: QImage,
    target_path: str,
    fmt: str,
    quality: int = -1,
    cancel_check=None,
) -> bool:
    """Save a QImage atomically via a unique temp file; returns False if cancelled."""
    if cancel_check is not None and cancel_check():
        return False
    qt_fmt = (fmt or "PNG").upper()
    if qt_fmt == "JPG":
        qt_fmt = "JPEG"
    tmp_path = f"{target_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        if not qimage.save(tmp_path, qt_fmt, quality):
            raise Exception(f"Failed to save image to {target_path} as {qt_fmt}")
        if cancel_check is not None and cancel_check():
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
            return False
        os.replace(tmp_path, target_path)
        return True
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        raise


# Worker untuk menyimpan project di background agar UI tidak menjadi not responding
class ProjectSaveWorker(QObject):
    finished = pyqtSignal(bool, str)  # success, message
    progress = pyqtSignal(int, str)
    error = pyqtSignal(str)

    def __init__(self, target_path, snapshot):
        super().__init__()
        self.target_path = target_path
        self.snapshot = snapshot
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        try:
            write_project_archive(
                self.target_path,
                self.snapshot,
                convert_legacy=True,
                check_cancel=lambda: bool(self._is_cancelled),
            )
            self.finished.emit(True, "Project saved.")
        except ProjectWriteCancelledError:
            self.finished.emit(False, "Project save cancelled.")
        except Exception as exc:
            self.error.emit(str(exc))
            self.finished.emit(False, f"Failed to save project: {exc}")



# Worker untuk menyimpan gambar (save image) di background
class ImageSaveWorker(QObject):
    finished = pyqtSignal(bool, str)  # success, message
    error = pyqtSignal(str)

    def __init__(self, qimage: QImage, target_path: str, fmt: str = None, quality: int = -1):
        super().__init__()
        self.qimage = qimage
        self.target_path = target_path
        self.fmt = fmt
        self.quality = quality

    def run(self):
        # Determine format from path if not provided
        fmt = self.fmt
        if not fmt:
            _, ext = os.path.splitext(self.target_path)
            if ext:
                fmt = ext.lstrip('.').upper()
                if fmt == 'JPG': fmt = 'JPEG'
            else:
                fmt = 'PNG'

        try:
            # QImage.save is reentrant and can be used from worker thread
            _atomic_save_qimage(self.qimage, self.target_path, fmt, self.quality)
            self.finished.emit(True, f"Image saved to:\n{self.target_path}")
        except Exception as exc:
            self.error.emit(str(exc))
            self.finished.emit(False, f"Failed to save image: {exc}")

class QueueProcessorWorker(QObject):
    def __init__(self, main_app, worker_id: int):
        super().__init__()
        self.main_app = main_app
        self.worker_id = worker_id
        self.is_running = True
        self.signals = QueueProcessorSignals()

    # --- Instrumentasi untuk tab Workers (stage & model per job) ---
    def _model_label(self, settings: dict) -> str:
        ai_model = settings.get('ai_model') if isinstance(settings, dict) else None
        if isinstance(ai_model, (tuple, list)) and len(ai_model) == 2:
            return f"{ai_model[0]} · {ai_model[1]}"
        return str(settings.get('ai_model_label') or '') if isinstance(settings, dict) else ''

    def _stage(self, key: str, detail: str = '', model_label: str = ''):
        self.signals.stage.emit(self.worker_id, key, detail, model_label)

    # Fungsi utama yang dijalankan oleh thread worker
    def apply_auto_font(self, translated_text, settings):
        if not settings.get('auto_font_enabled', False):
            return None
        from src.core.fonts import get_font_manager, resolve_smart_font_for_text
        font_groups = getattr(self.main_app, 'font_groups', {})
        return resolve_smart_font_for_text(font_groups, translated_text, get_font_manager())

    def run(self):
        print(f"Worker {self.worker_id} started.")
        while self.is_running:
            try:
                job = self.main_app.get_job_from_queue()
                if not job:
                    break  # hentikan worker jika tidak ada pekerjaan

                self.signals.queue_status.emit(self.main_app.get_queue_length())

                image_path = job['image_path']
                cropped_cv_img = job['cropped_cv_img']
                settings = job['settings']
                # Teks dari fase deteksi (opsional, untuk menghemat panggilan OCR)
                pre_detected_text = job.get('text')

                self._stage('job', os.path.basename(str(image_path)), self._model_label(settings))

                original_text, translated_text = self.process_job(cropped_cv_img, settings, pre_detected_text)

                if translated_text:
                    # Terapkan Auto-Font
                    auto_font_name = self.apply_auto_font(translated_text, settings)
                    if auto_font_name:
                        settings['auto_font'] = auto_font_name

                    area_payload = {
                        'rect': job['rect'],
                        'text': translated_text,
                        'settings': settings,
                        'polygon': job.get('polygon'),
                        'original_text': original_text,
                        'ai_model_label': settings.get('ai_model_label')
                    }
                    self.signals.job_complete.emit(image_path, area_payload, original_text, translated_text)

            except Exception as e:
                print(f"Error in Worker {self.worker_id}: {e}")
                self.signals.error.emit(str(e))
                continue

        print(f"Worker {self.worker_id} finished.")
        self.signals.worker_finished.emit(self.worker_id)

    def apply_safe_mode(self, text: str) -> str:
        """Menerapkan filter Safe Mode pada teks terjemahan."""
        if not text:
            return text
        # Gunakan re.sub dengan flag IGNORECASE untuk penggantian yang tidak sensitif huruf besar/kecil
        text = re.sub(r'vagina', 'meong', text, flags=re.IGNORECASE)
        text = re.sub(r'penis', 'burung', text, flags=re.IGNORECASE)
        # Tambahkan kata lain di sini jika diperlukan
        return text

    # Menentukan pipeline mana yang akan dipakai (standar / enhanced)
    def process_job(self, cropped_cv_img, settings: dict, pre_detected_text: str = None):
        # --- Cache lookup: skip OCR+translate if we've seen this image crop before ---
        image_hash = ''
        try:
            img_bytes = ResultCache.image_to_bytes(cropped_cv_img)
            if img_bytes:
                image_hash = ResultCache.compute_hash(img_bytes)
                cached = ocr_translation_cache.get(image_hash)
                if cached is not None:
                    original_text, translated_text = cached
                    # Still apply safe mode on cached results
                    if settings.get('safe_mode') and translated_text:
                        translated_text = self.apply_safe_mode(translated_text)
                    return original_text, translated_text
        except Exception:
            pass  # cache miss or error — proceed normally

        original_text, translated_text = (
            self.run_enhanced_pipeline(cropped_cv_img, settings)
            if settings.get('enhanced_pipeline')
            else self.run_standard_pipeline(cropped_cv_img, settings, pre_detected_text)
        )

        # Terapkan Safe Mode setelah semua proses translasi dan naturalisasi selesai
        if settings.get('safe_mode') and translated_text:
            translated_text = self.apply_safe_mode(translated_text)

        # --- Cache store: save result for future lookups ---
        if image_hash and translated_text:
            try:
                ocr_translation_cache.put(image_hash, original_text or '', translated_text)
            except Exception:
                pass

        return original_text, translated_text


    # Melakukan OCR sesuai engine yang dipilih
    def perform_ocr(self, image_to_process, settings: dict) -> str:
        # Panggil metode OCR dari main app yang sudah terpusat
        self._stage('ocr', str(settings.get('ocr_engine', '')), self._model_label(settings))
        return self.main_app.perform_ocr(image_to_process, settings)


    # Pipeline standar: OCR ? Cleaning ? Translate ? Naturalize (opsional)
    def run_standard_pipeline(self, cropped_cv_img, settings: dict, pre_detected_text: str = None):
        # Jika teks sudah dideteksi sebelumnya (mode Text Detect), lewati OCR
        if pre_detected_text:
            raw_text = pre_detected_text
        else:
            # Decide whether to run preprocessing first: only for English and non-Manga engines
            ocr_engine = settings.get('ocr_engine', '')
            ocr_lang = settings.get('ocr_lang', '')
            # If engine is Manga-OCR, always pass the RAW crop (possibly rotated by orientation) because
            # Manga-OCR expects unmodified PIL images and preprocessing often harms its results.
            # Special-case: AI-based OCR engines should receive the pure raw crop without any preprocessing or contrast/threshold changes.
            if ocr_engine in ('AI_OCR', 'MOFRL-GPT'):
                raw_text = self.perform_ocr(cropped_cv_img, settings)
                # skip the rest of preprocessing logic
                processed_text = self.main_app.clean_and_join_text(raw_text)
                if not processed_text or "[ERROR:" in raw_text or "[TESSERACT ERROR:" in raw_text:
                    return raw_text, ""
                # If user requested AI-only translation (or an AI model is configured), use the selected AI model
                ai_model_cfg = settings.get('ai_model') if isinstance(settings, dict) else None
                use_ai_translate = bool(settings.get('use_ai_only_translate')) or bool(ai_model_cfg)
                if use_ai_translate and ai_model_cfg:
                    provider, model_name = ai_model_cfg
                    if not self.wait_for_api_slot(provider, model_name):
                        return processed_text, None
                    self._stage('translate', f"{provider} · {model_name}", self._model_label(settings))
                    try:
                        translated_text = self.main_app.translate_with_ai(processed_text, settings['target_lang'], provider, model_name, settings)
                    except Exception as exc:
                        # fallback to DeepL if AI translate fails
                        try:
                            translated_text = self.main_app.translate_text(processed_text, settings['target_lang'])
                        except Exception:
                            translated_text = f"[TRANSLATE ERROR: {exc}]"
                    return processed_text, translated_text
                else:
                    translated_text = self.main_app.translate_text(processed_text, settings['target_lang'])
                    return processed_text, translated_text
            
            if ocr_engine.lower() in ('manga-ocr', 'mangaocr'):
                # Apply only orientation-based rotation (preserve raw pixel data otherwise)
                orientation = get_effective_orientation(settings, ocr_lang)
                raw_crop = cropped_cv_img
                h, w = raw_crop.shape[:2]
                if orientation == "Vertical" and w > h:
                    raw_crop = cv2.rotate(raw_crop, cv2.ROTATE_90_CLOCKWISE)
                elif orientation == "Horizontal" and h > w:
                    raw_crop = cv2.rotate(raw_crop, cv2.ROTATE_90_COUNTERCLOCKWISE)
                raw_text = self.perform_ocr(raw_crop, settings)
            else:
                needs_preprocessing = (ocr_lang and 'en' in ocr_lang.lower()) and (ocr_engine.lower() not in ('manga-ocr', 'mangaocr'))
                if needs_preprocessing:
                    preprocessed_image, _ = self.main_app.preprocess_for_ocr(cropped_cv_img, get_effective_orientation(settings, ocr_lang))
                    raw_text = self.perform_ocr(preprocessed_image, settings)
                    # fallback to raw crop if preprocessing produced empty/whitespace-only result
                    def is_empty_result(r):
                        if r is None:
                            return True
                        if isinstance(r, (list, tuple)):
                            return all((not (t or '').strip() for t in r))
                        return not (str(r) or '').strip()
                    if is_empty_result(raw_text):
                        # pass raw crop with orientation-only rotation
                        orientation = get_effective_orientation(settings, ocr_lang)
                        raw_crop = cropped_cv_img
                        h, w = raw_crop.shape[:2]
                        if orientation == "Vertical" and w > h:
                            raw_crop = cv2.rotate(raw_crop, cv2.ROTATE_90_CLOCKWISE)
                        elif orientation == "Horizontal" and h > w:
                            raw_crop = cv2.rotate(raw_crop, cv2.ROTATE_90_COUNTERCLOCKWISE)
                        raw_text = self.perform_ocr(raw_crop, settings)
                else:
                    preprocessed_image, _ = self.main_app.preprocess_for_ocr(cropped_cv_img, get_effective_orientation(settings, ocr_lang))
                    raw_text = self.perform_ocr(preprocessed_image, settings)

        processed_text = self.main_app.clean_and_join_text(raw_text)

        if not processed_text or "[ERROR:" in raw_text or "[TESSERACT ERROR:" in raw_text:
            return raw_text, "" # Kembalikan pesan error jika ada
        
        # --- [DIUBAH] Logika terjemahan yang lebih fleksibel ---
        provider, model_name = settings['ai_model']
        self._stage('translate', f"{provider} · {model_name}", self._model_label(settings))

        # Opsi 1: AI-Only Translate
        if settings.get('use_ai_only_translate'):
            if not self.wait_for_api_slot(provider, model_name):
                return processed_text, None
            
            # Dapatkan hasil terjemahan dari AI yang dipilih (Gemini atau OpenAI)
            try:
                translated_text = self.main_app.translate_with_ai(processed_text, settings['target_lang'], provider, model_name, settings)
            except Exception as exc:
                translated_text = f"[AI TRANSLATION FAILED: {exc}]"
            return processed_text, translated_text

        # Opsi 2: DeepL-Only Translate
        if settings.get('use_deepl_only_translate'):
            translated_text = self.main_app.translate_text(processed_text, settings['target_lang'])
            return processed_text, translated_text

        # Opsi 3: Alur Standar (DeepL sebagai fallback/penerjemah utama non-AI)
        # Fitur koreksi dan naturalisasi AI dinonaktifkan sementara untuk alur standar yang lebih cepat
        translated_text = self.main_app.translate_text(processed_text, settings['target_lang'])

        return processed_text, translated_text

    # Pipeline enhanced: gabungkan hasil Manga-OCR + Tesseract ? AI Pilihan
    def run_enhanced_pipeline(self, cropped_cv_img, settings: dict):
        # For the enhanced pipeline, prefer Manga-OCR on the raw crop (orientation applied only),
        # while Tesseract uses the preprocessed image.
        preprocessed_image, _ = self.main_app.preprocess_for_ocr(cropped_cv_img, "Auto-Detect")

        # Prepare raw crop for Manga-OCR with orientation-only rotation
        orientation = "Auto-Detect"
        raw_crop = cropped_cv_img
        h, w = raw_crop.shape[:2]
        if orientation == "Vertical" and w > h:
            raw_crop = cv2.rotate(raw_crop, cv2.ROTATE_90_CLOCKWISE)
        elif orientation == "Horizontal" and h > w:
            raw_crop = cv2.rotate(raw_crop, cv2.ROTATE_90_COUNTERCLOCKWISE)

        # Paksa penggunaan engine yang sesuai untuk pipeline ini
        manga_ocr_settings = {**settings, 'ocr_engine': 'Manga-OCR', 'ocr_lang': 'ja'}
        tesseract_settings = {**settings, 'ocr_engine': 'Tesseract', 'ocr_lang': 'jpn'}

        manga_ocr_text = self.perform_ocr(raw_crop, manga_ocr_settings)
        tesseract_text = self.perform_ocr(preprocessed_image, tesseract_settings)

        original_text = manga_ocr_text if len(manga_ocr_text) > len(tesseract_text) else tesseract_text

        provider, model_name = settings['ai_model']
        if not self.wait_for_api_slot(provider, model_name):
            return original_text, None

        self._stage('translate', f"{provider} · {model_name}", self._model_label(settings))
        # [DIUBAH] Gunakan fungsi abstrak translate_with_ai
        try:
            translated_text = self.main_app.translate_with_ai(
                original_text, 
                settings['target_lang'], 
                provider, 
                model_name, 
                settings,
                is_enhanced=True, 
                ocr_results={'manga_ocr': manga_ocr_text, 'tesseract': tesseract_text}
            )
        except Exception as exc:
            translated_text = f"[AI TRANSLATION FAILED: {exc}]"
        return original_text, translated_text


    # Mekanisme tunggu jika API slot penuh (rate limit)
    def wait_for_api_slot(self, provider: str, model_name: str) -> bool:
        while self.is_running:
            if self.main_app.check_and_increment_usage(provider, model_name):
                return True
            now = time.time()
            wait_sec = 61 - int(time.strftime('%S', time.localtime(now)))
            self.signals.status_update.emit(f"API limit {model_name} tercapai. Tunggu {wait_sec}s...")
            self._stage('api_wait', f"Menunggu slot API ({wait_sec}s)", f"{provider} · {model_name}")
            time.sleep(wait_sec)
        return False

    # Hentikan worker
    def stop(self):
        self.is_running = False

class AutoDetectorWorker(QObject):
    def __init__(self, main_app, jobs, settings, detection_mode):
        super().__init__()
        self.main_app = main_app
        self.jobs = jobs # List of tuples (data_key, PIL image atau None untuk dibuka dari path)
        self.settings = settings
        self.detection_mode = detection_mode # "Bubble" atau "Text"
        self.signals = AutoDetectorSignals()
        self.is_cancelled = False

    def run(self):
        total_jobs = len(self.jobs)
        for i, (data_key, image_pil) in enumerate(self.jobs):
            if self.is_cancelled:
                break

            display_name = os.path.basename(data_key.split('::page::')[0]) if data_key else '?'
            self.signals.overall_progress.emit(int((i / total_jobs) * 100), f"Detecting in {display_name}...")

            try:
                if image_pil is None:
                    image_pil = Image.open(data_key)
                cv_image = cv2.cvtColor(np.array(image_pil.convert('RGB')), cv2.COLOR_RGB2BGR)

                detections = [] # List of dicts {'polygon': QPolygon, 'text': str|None}

                if self.detection_mode == "Bubble":
                    combined_mask = self.main_app.detect_bubble_with_dl_model(cv_image, self.settings)
                    if combined_mask is not None:
                        img_h, img_w = cv_image.shape[:2]
                        contours, _ = cv2.findContours(combined_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                        for cnt in contours:
                            x, y, cw, ch = cv2.boundingRect(cnt)
                            # Mask yang menutupi hampir seluruh halaman berarti output model tidak valid
                            if cw * ch >= 0.9 * img_w * img_h:
                                continue
                            polygon = QPolygon([QPoint(p[0][0], p[0][1]) for p in cnt])
                            detections.append({'polygon': polygon, 'text': None})

                elif self.detection_mode == "Text":
                    # Panggil fungsi deteksi teks baru
                    text_results = self.main_app.detect_text_with_ocr_engine(cv_image, self.settings)
                    for text, polygon in text_results:
                        detections.append({'polygon': polygon, 'text': text})

                self.signals.detection_complete.emit(data_key, detections)

            except Exception as e:
                self.signals.error.emit(f"Error during {self.detection_mode} detection in {display_name}: {e}")
                continue

        self.signals.finished.emit()

    def cancel(self):
        self.is_cancelled = True

class BatchProcessorWorker(QObject):
    def __init__(self, main_app, batch_queue, settings):
        super().__init__()
        self.main_app = main_app
        self.batch_queue = batch_queue
        self.settings = settings
        self.is_cancelled = False
        self.signals = BatchProcessorSignals()

    def cancel(self):
        self.is_cancelled = True

    def _model_label(self) -> str:
        ai_model = self.settings.get('ai_model') if isinstance(self.settings, dict) else None
        if isinstance(ai_model, (tuple, list)) and len(ai_model) == 2:
            return f"{ai_model[0]} · {ai_model[1]}"
        return str(self.settings.get('ai_model_label') or '')

    # Mekanisme tunggu jika API slot penuh (rate limit), kooperatif terhadap cancel
    def wait_for_api_slot(self, provider: str, model_name: str) -> bool:
        while not self.is_cancelled:
            if self.main_app.check_and_increment_usage(provider, model_name):
                return True
            now = time.time()
            wait_sec = 61 - int(time.strftime('%S', time.localtime(now)))
            self.signals.info.emit(f"API limit {model_name} tercapai. Batch menunggu {wait_sec}s...")
            time.sleep(wait_sec)
        return False

    def apply_auto_font(self, translated_text, settings):
        if not settings.get('auto_font_enabled', False):
            return None
        from src.core.fonts import get_font_manager, resolve_smart_font_for_text
        font_groups = getattr(self.main_app, 'font_groups', {})
        return resolve_smart_font_for_text(font_groups, translated_text, get_font_manager())

    def run(self):
        try:
            jobs_by_image = {}
            for job in self.batch_queue:
                jobs_by_image.setdefault(job['image_path'], []).append(job)

            total_images = len(jobs_by_image)
            model_label = self._model_label()
            for idx, (image_path, jobs) in enumerate(jobs_by_image.items()):
                if self.is_cancelled:
                    break
                self.signals.batch_progress.emit(idx, total_images, os.path.basename(str(image_path)), model_label)
                self.process_image_batch(image_path, jobs)
            self.signals.batch_progress.emit(total_images, total_images, "", model_label)
        except Exception as e:
            self.signals.error.emit(f"Error in batch processor: {e}")
        finally:
            self.signals.batch_finished.emit()

    def process_image_batch(self, image_path, jobs):
        provider, model_name = self.settings['ai_model']

        # 1. OCR per job
        ocr_texts = []
        for job in jobs:
            try:
                if job.get('text'):
                    cleaned_text = self.main_app.clean_and_join_text(job['text'])
                else:
                    preprocessed, _ = self.main_app.preprocess_for_ocr(
                        job['cropped_cv_img'], self.settings['orientation']
                    )
                    raw_text = self.main_app.perform_ocr(preprocessed, self.settings)
                    cleaned_text = self.main_app.clean_and_join_text(raw_text)
                ocr_texts.append(cleaned_text)
            except Exception as e:
                ocr_texts.append("")
                self.signals.error.emit(f"OCR failed on {image_path}: {e}")

        prompt_lines = [f"{i+1}. {text}" for i, text in enumerate(ocr_texts) if text and "[ERROR:" not in text]
        if not prompt_lines:
            return

        target_lang = self.settings['target_lang']
        prompt_enhancements = self.main_app._build_prompt_enhancements(self.settings)

        # 2. Kalau provider = OPENAI ? gunakan endpoint batch resmi
        if provider.lower() == "openai":
            try:
                client = getattr(self.main_app, "openai_client", None)
                if client is None:
                    client = openai_client

                requests = []
                for i, text in enumerate(ocr_texts):
                    if not text:
                        continue
                    requests.append({
                        "custom_id": f"job-{i+1}",
                        "body": {
                            "model": model_name,
                            "messages": [
                                {
                                    "role": "system",
                                    "content": (
                                        f"You are an expert manga translator. Translate into {target_lang}. "
                                        f"Only return raw translation text.{indonesian_slang_rule(target_lang, [text])}"
                                    )
                                },
                                {"role": "user", "content": text}
                            ]
                        }
                    })

                # Submit batch job ke OpenAI
                batch_job = client.batches.create(
                    input_file=requests,
                    endpoint="/v1/chat/completions",
                    completion_window="24h"
                )
                self.signals.info.emit(f"Submitted OpenAI batch {batch_job.id} for {os.path.basename(image_path)}")
                return  # hasil batch akan di-polling async, bukan langsung

            except Exception as e:
                self.signals.error.emit(f"OpenAI batch error on {image_path}: {e}")
                return

        # 3. Kalau provider = GEMINI ? tetap pakai prompt batch (dengan limit aman)
        numbered_ocr_text = "\n".join(prompt_lines)
        prompt = f"""
As an expert manga translator, your task is to translate a batch of numbered text snippets from a single manga page.
1. Translate each numbered snippet into natural, colloquial {target_lang}.
2. Maintain the original numbering in your response. Each translation must start with its corresponding number (e.g., "1. ", "2. ").
3. If a snippet is untranslatable or nonsensical, return the original number followed by "[N/A]".

{prompt_enhancements}{indonesian_slang_rule(target_lang, ocr_texts)}

Snippets to Translate:
{numbered_ocr_text}

Your final output must ONLY be the translated {target_lang} text, with each translation on a new line and correctly numbered.
"""

        if not self.wait_for_api_slot(provider, model_name):
            return

        response_text = self.main_app.call_ai_for_batch(
            prompt,
            provider,
            model_name,
            max_output_tokens=self.settings.get("max_output_tokens", 500012)  # default aman
        )

        if not response_text or "[ERROR" in response_text or "[FAILED" in response_text:
            self.signals.error.emit(
                f"Failed to process batch for {os.path.basename(image_path)}: API call failed."
            )
            return

        try:
            translated_lines = response_text.strip().splitlines()
            translation_map = {}
            for line in translated_lines:
                match = re.match(r"^\s*(\d+)\.\s*(.*)", line)
                if match:
                    translation_map[int(match.group(1))] = match.group(2).strip()

            for i, job in enumerate(jobs):
                if not ocr_texts[i]:
                    continue
                translated_text = translation_map.get(i + 1)
                if self.settings.get('safe_mode') and translated_text:
                    translated_text = self.main_app.apply_safe_mode(translated_text)
                if translated_text and "[N/A]" not in translated_text:
                    # Copy setting agar masing-masing area bisa punya auto_font & cleanup override sendiri
                    area_settings = dict(self.settings)
                    if isinstance(job.get('settings'), dict):
                        for override_key in ('use_background_box', 'use_inpaint'):
                            if override_key in job['settings']:
                                area_settings[override_key] = job['settings'][override_key]
                    auto_font_name = self.apply_auto_font(translated_text, area_settings)
                    if auto_font_name:
                        area_settings['auto_font'] = auto_font_name
                        
                    area_payload = {
                        'rect': job['rect'],
                        'text': translated_text,
                        'settings': area_settings,
                        'polygon': job.get('polygon'),
                        'original_text': ocr_texts[i],
                        'ai_model_label': self.settings.get('ai_model_label')
                    }
                    self.signals.batch_job_complete.emit(image_path, area_payload, ocr_texts[i], translated_text)

        except Exception as e:
            self.signals.error.emit(
                f"Failed to parse batch response for {os.path.basename(image_path)}: {e}"
            )

# --- Baru: Worker untuk Batch Save ---
def _resolve_batch_save_workers(max_workers):
    if max_workers is not None:
        return max(1, int(max_workers))
    env_val = os.getenv("MANGATRANSLATE_BATCH_SAVE_WORKERS", "").strip()
    if env_val:
        try:
            parsed = int(env_val)
            if parsed >= 1:
                return parsed
        except ValueError:
            pass
    from src.core.config import SETTINGS
    from src.core.page_pipeline import worker_count
    return worker_count(SETTINGS.get("performance", {}), 8)


class BatchSaveWorker(QObject):
    def __init__(
        self,
        main_app,
        files_to_save,
        fmt='PNG',
        quality=-1,
        settings=None,
        typeset_data=None,
        max_workers=None,
    ):
        super().__init__()
        self.main_app = main_app
        self.files_to_save = files_to_save
        self.fmt = fmt.upper()
        self.quality = quality
        self.settings = settings
        self.typeset_data = typeset_data if typeset_data is not None else {}
        self.max_workers = _resolve_batch_save_workers(max_workers)
        self.signals = BatchSaveSignals()
        self.is_cancelled = False

    def _emit_future_result(self, file_path, future):
        try:
            committed = future.result()
            if committed:
                self.signals.file_saved.emit(file_path)
        except Exception as e:
            self.signals.error.emit(f"Error saving {os.path.basename(file_path)}: {e}")

    def run(self):
        total_files = len(self.files_to_save)
        ext_map = {'PNG': '.png', 'JPG': '.jpg', 'JPEG': '.jpg', 'WEBP': '.webp'}
        out_ext = ext_map.get(self.fmt, '.png')
        effective_workers = self.max_workers if total_files > 1 else 1
        cancel_check = lambda: bool(self.is_cancelled)

        executor = ThreadPoolExecutor(max_workers=effective_workers) if effective_workers > 1 else None
        in_flight = deque()
        try:
            for i, file_path in enumerate(self.files_to_save):
                if self.is_cancelled:
                    break

                self.signals.progress.emit(
                    int(((i + 1) / total_files) * 100),
                    f"Saving {os.path.basename(file_path)}...",
                )

                try:
                    path_part, _ = os.path.splitext(file_path)
                    save_path = f"{path_part}_typeset{out_ext}"

                    data_key = self.main_app.get_current_data_key(path=file_path)
                    # Selected pages can be untouched or cleaned without any text overlays.
                    typeset_data = self.typeset_data.get(data_key, {})
                    areas = typeset_data.get('areas') or ()

                    pil_image = decode_cleaned_image(
                        typeset_data,
                        orig_key=data_key,
                        orig_path=file_path,
                    )
                    if pil_image is None:
                        pil_image = safe_open_pil(file_path)

                    data = pil_image.tobytes('raw', 'RGB')
                    qimage = QImage(
                        data,
                        pil_image.width,
                        pil_image.height,
                        pil_image.width * 3,
                        QImage.Format_RGB888,
                    ).copy()

                    # Gambar ulang semua area ke QImage secara berurutan (thread-safe terhadap main_app)
                    painter = QPainter()
                    try:
                        painter.begin(qimage)
                        painter.setRenderHint(QPainter.Antialiasing, True)
                        painter.setRenderHint(QPainter.TextAntialiasing, True)
                        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
                        for area in areas:
                            self.main_app.draw_single_area(
                                painter, area, pil_image, for_saving=True, settings=self.settings
                            )
                    finally:
                        try:
                            painter.end()
                        except Exception:
                            pass

                    if self.is_cancelled:
                        break

                    if executor is not None:
                        fut = executor.submit(
                            _atomic_save_qimage,
                            qimage,
                            save_path,
                            self.fmt,
                            self.quality,
                            cancel_check,
                        )
                        in_flight.append((file_path, fut))
                        while len(in_flight) >= effective_workers:
                            done_path, done_fut = in_flight.popleft()
                            self._emit_future_result(done_path, done_fut)
                    else:
                        if _atomic_save_qimage(qimage, save_path, self.fmt, self.quality, cancel_check):
                            self.signals.file_saved.emit(file_path)

                except Exception as e:
                    self.signals.error.emit(f"Error saving {os.path.basename(file_path)}: {e}")
                    continue

            if self.is_cancelled:
                for _, fut in in_flight:
                    fut.cancel()
            while in_flight:
                done_path, done_fut = in_flight.popleft()
                if done_fut.cancelled():
                    continue
                self._emit_future_result(done_path, done_fut)
        finally:
            if executor is not None:
                executor.shutdown(wait=True)

        self.signals.finished.emit()

    def cancel(self):
        self.is_cancelled = True


class ArchiveExportWorker(QObject):
    """Background worker for atomic PDF/CBZ export of typeset pages."""

    progress = pyqtSignal(int, str)
    finished = pyqtSignal(bool, str, str, int)  # success, fmt_kind, target_path/msg, page_count
    error = pyqtSignal(str)

    def __init__(self, fmt_kind: str, image_files: list[str], target_path: str, *, safe_path_fn=None):
        super().__init__()
        self.fmt_kind = fmt_kind.upper()
        self.image_files = list(image_files)
        self.target_path = target_path
        self.safe_path_fn = safe_path_fn
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        cancel_check = lambda: bool(self._is_cancelled)
        progress_cb = lambda pct, msg: self.progress.emit(int(pct), str(msg))
        try:
            if self.fmt_kind == "PDF":
                count = write_typeset_pdf(
                    self.image_files,
                    self.target_path,
                    progress_cb=progress_cb,
                    check_cancel=cancel_check,
                    safe_path_fn=self.safe_path_fn,
                )
            elif self.fmt_kind == "CBZ":
                count = write_typeset_cbz(
                    self.image_files,
                    self.target_path,
                    progress_cb=progress_cb,
                    check_cancel=cancel_check,
                    safe_path_fn=self.safe_path_fn,
                )
            else:
                raise ValueError(f"Unsupported archive export format: {self.fmt_kind}")
            self.finished.emit(True, self.fmt_kind, self.target_path, count)
        except ProjectWriteCancelledError:
            self.finished.emit(False, self.fmt_kind, "Export cancelled.", 0)
        except Exception as exc:
            self.error.emit(str(exc))
            self.finished.emit(False, self.fmt_kind, str(exc), 0)


def run_iopaint_inpaint(pil_image, pil_mask, server_url=None, timeout=None, ldm_steps=20):
    """Call the local IOPaint server used by the Inpainting/ module."""
    cleanup_cfg = SETTINGS.get('cleanup', {}) if isinstance(SETTINGS, dict) else {}
    server_url = (server_url or cleanup_cfg.get('inpaint_server_url') or DEFAULT_INPAINT_SERVER_URL).rstrip("/")
    timeout = int(timeout or cleanup_cfg.get('inpaint_server_timeout') or DEFAULT_INPAINT_SERVER_TIMEOUT)

    try:
        image_buf = BytesIO()
        mask_buf = BytesIO()
        pil_image.convert("RGB").save(image_buf, format="PNG")
        pil_mask.convert("L").save(mask_buf, format="PNG")

        payload = {
            "image": base64.b64encode(image_buf.getvalue()).decode("ascii"),
            "mask": base64.b64encode(mask_buf.getvalue()).decode("ascii"),
            "ldm_steps": int(ldm_steps),
        }
        response = requests.post(
            f"{server_url}/api/v1/inpaint",
            json=payload,
            timeout=timeout,
        )
        if response.status_code != 200:
            print(f"IOPaint server error: HTTP {response.status_code} {response.text[:200]}")
            return None
        with Image.open(BytesIO(response.content)) as result:
            return result.convert("RGB")
    except Exception as exc:
        print(f"IOPaint server unavailable: {exc}")
        return None


class InpaintBrushSignals(QObject):
    finished = pyqtSignal(object)  # Mengembalikan PIL.Image hasil bersih
    error = pyqtSignal(str)
    progress = pyqtSignal(str)
    progress_percent = pyqtSignal(int, str)
    cancelled = pyqtSignal()


class InpaintBrushWorker(QThread):
    def __init__(self, main_app, pil_image, pil_mask, settings):
        super().__init__()
        self.main_app = main_app
        self.pil_image = pil_image
        self.pil_mask = pil_mask
        self.settings = settings
        self.signals = InpaintBrushSignals()
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def _emit_progress(self, pct: int, msg: str):
        text = str(msg or "")
        self.signals.progress.emit(text)
        self.signals.progress_percent.emit(int(pct), text)

    def run(self):
        try:
            cfg = self.settings or {}
            from src.core.inpaint import (
                engine_display_label,
                get_inpaint_manager,
                resolve_inpaint_engine_id,
                run_opencv_inpaint,
            )

            if self._is_cancelled:
                self.signals.cancelled.emit()
                return

            engine_id = resolve_inpaint_engine_id(cfg)
            engine_label = engine_display_label(engine_id, short=True)
            self._emit_progress(-1, f"Menjalankan inpaint brush ({engine_label})...")

            mask_arr = np.array(self.pil_mask)
            if len(mask_arr.shape) > 2:
                mask_arr = mask_arr[:, :, 0]
            pil_mask = Image.fromarray((mask_arr > 0).astype(np.uint8) * 255).convert("L")

            if engine_id == "iopaint_server":
                self._emit_progress(-1, "Menghubungi IOPaint Server eksternal...")
                server_result = run_iopaint_inpaint(
                    self.pil_image,
                    pil_mask,
                    cfg.get('inpaint_server_url'),
                    cfg.get('inpaint_server_timeout'),
                )
                if self._is_cancelled:
                    self.signals.cancelled.emit()
                    return
                if server_result is not None:
                    self._emit_progress(100, "Inpaint IOPaint server selesai.")
                    self.signals.finished.emit(server_result.convert("RGB"))
                    return
                self._emit_progress(-1, "IOPaint server tidak aktif, beralih ke OpenCV fallback...")
                self.signals.finished.emit(run_opencv_inpaint(self.pil_image, pil_mask, method="opencv_ns"))
                return

            mgr = get_inpaint_manager()
            try:
                result_pil = mgr.inpaint(
                    self.pil_image,
                    pil_mask,
                    engine_id=engine_id,
                    device=str(cfg.get('inpaint_device', 'auto') or 'auto'),
                    auto_download=bool(cfg.get('auto_download_inpaint', True)),
                    progress_cb=self._emit_progress,
                    check_cancel=lambda: bool(self._is_cancelled),
                )
                if self._is_cancelled:
                    self.signals.cancelled.emit()
                    return
                self.signals.finished.emit(result_pil.convert("RGB"))
                return
            except FileNotFoundError:
                raise
            except Exception as e:
                if self._is_cancelled:
                    self.signals.cancelled.emit()
                    return
                print(f"Built-in brush inpainting ({engine_id}) failed, using OpenCV fallback: {e}")
                self._emit_progress(-1, "Menggunakan OpenCV Inpainting fallback...")
                fallback_method = "opencv_telea" if engine_id == "opencv_telea" else "opencv_ns"
                result_pil = run_opencv_inpaint(self.pil_image, pil_mask, method=fallback_method)
                self.signals.finished.emit(result_pil.convert("RGB"))
        except Exception as e:
            if self._is_cancelled:
                self.signals.cancelled.emit()
            else:
                self.signals.error.emit(str(e))


class InpaintModelDownloadWorker(QThread):
    """Shared background worker for downloading local inpainting model weights."""
    progress = pyqtSignal(int, str)
    finished_ok = pyqtSignal(str, bool, str)

    def __init__(self, engine_id: str, sd_repo_id: str = ""):
        super().__init__()
        self.engine_id = str(engine_id or "")
        self.sd_repo_id = str(sd_repo_id or "")
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        from src.core.inpaint import download_engine_models, engine_display_label
        from src.ui.texts import InpaintText

        label = engine_display_label(self.engine_id, short=True)
        try:
            download_engine_models(
                self.engine_id,
                sd_repo_id=self.sd_repo_id,
                progress_cb=lambda pct, msg: self.progress.emit(int(pct), str(msg)),
                check_cancel=lambda: bool(self._cancelled),
            )
            self.finished_ok.emit(
                self.engine_id,
                True,
                InpaintText.DOWNLOAD_DONE_FMT.format(name=label),
            )
        except Exception as exc:
            self.finished_ok.emit(
                self.engine_id,
                False,
                InpaintText.DOWNLOAD_FAIL_FMT.format(name=label, error=str(exc)),
            )
