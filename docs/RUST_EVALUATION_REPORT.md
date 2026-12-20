# Laporan Evaluasi Akhir — MangaTranslate Hybrid Python + Rust (`v14.9.9.19`)

Tanggal: 21 Desember 2026 · Branch: `rework-rust` · Ekstensi native: `mangatranslate_rs 0.4.0` (`API_VERSION = 1`, schema proyek v5) · Hardware uji: Intel Core i3-12100F, AMD Radeon RX 6600 (8 GB VRAM, Windows 11, DirectML), Python 3.11.9, PyQt5 5.15.11, Rust 1.100.0 (`stable-x86_64-pc-windows-gnu`), Maturin 1.16.0.

## 1. Ringkasan Eksekutif

Pendekatan **Hybrid Python + Rust + ONNX Runtime DirectML** berhasil memenuhi seluruh gerbang kelulusan Batch 0–6 **tanpa regresi visual, tanpa kebocoran memori, tanpa ketergantungan DLL non-OS, dan tetap kompatibel 100% rollback ke `checkpoint/batch-0` (`v14.9.9.11`)**.

- **Ekstensi Rust (`mangatranslate_rs 0.4.0`)** mempercepat geometri (`36,47×`), pembuatan mask teks (`4,70×`–`5,05×`), penggabungan ROI (`6,51×`), komposit unmasked (`4,11×`), dan diff `cleaned_patch` (`12,61×`), serta menurunkan puncak RAM replay 10 halaman sebesar **16,9 MiB** (`386,4` → `369,5 MiB`).
- **Akselerasi GPU RX 6600 DirectML** (Batch 5, 5.1, 5.2) memberi lompatan waktu inferensi terbesar: **RF-DETR ~7,8×–7,9×**, **MI-GAN ~15×–17,9×** (per area), **Manga Inpaintor 95,92 → 11,12 dtk**, **LaMa Large 512px 33,04 → 3,12 dtk** (0 node CPU fallback, `+11,25 dB` PSNR vs Big-LaMa pada crop rambut/screentone B/W), **AOT 18,45 → 1,60 dtk**, dan **Smart Auto 5.2 4,98 → 1,86 dtk**.
- **Ekspor paralel & penyimpanan** (Batch 4) mempercepat `BatchSaveWorker` WebP **2,32×**, PNG **2,77×**, dan CBZ (`ZIP_STORED`) **8,90×** dengan hasil byte-exact dan penulisan atomik.

## 2. Perbandingan Akhir Python vs Rust Hybrid (`v14.9.9.19`, 1 pemanasan + 5 pengulangan)

### 2.1 Replay 10 Halaman QC (`benchmarks/qc_replay.py`, 72 area, `QT_QPA_PLATFORM=offscreen`)

Seluruh 10 halaman (`count`, `mask`, `layout`, `webp`) **identik** antara Pure Python dan Rust Hybrid, cocok **10/10** dengan `Manga/QC_auto/*_typeset.webp` pra-Rust, serta cocok **10/10** pada `mask` dan `layout` terhadap `benchmarks/qc_python.json`.

| Metrik | Pure Python (`MANGATRANSLATE_DISABLE_RUST=1`) | Rust Hybrid (`mangatranslate_rs 0.4.0`) | Catatan |
| --- | ---: | ---: | --- |
| Startup | 2,75 dtk | 3,45 dtk | Satu kali inisialisasi (variasi OS/cache) |
| RAM idle | 309,8 MiB | 310,1 MiB | Setara (+0,3 MiB) |
| RAM puncak | 386,4 MiB | **369,5 MiB** | **-16,9 MiB** |
| Baca arsip | 2,17 ms (1,80–2,90) | 2,23 ms (1,79–2,88) | Setara |
| Pembuatan mask | 562,20 ms (538,06–648,84) | **111,26 ms (106,98–116,57)** | **5,05× lebih cepat** |
| Tata letak & gambar Qt | 422,17 ms (407,00–456,10) | 480,75 ms (439,46–505,51) | Didominasi rendering font Qt |
| Ekspor WebP 100 (1 thread di skrip replay) | 2604,80 ms (2553,85–2738,35) | 2750,37 ms (2703,63–2827,99) | Paralel 4 worker diukur di 2.2 |
| Simpan arsip (patch existing) | 10,10 ms (9,58–11,80) | 8,88 ms (8,35–16,09) | Penulis ZIP Python atomik |
| Total replay | 4066,56 ms (3971,09–4209,91) | **3737,36 ms (3680,84–3808,90)** | **-329,20 ms** |

### 2.2 Benchmark per Modul (`v14.9.9.19`, 1 pemanasan + 5 pengulangan)

| Modul / Operasi | Python / Serial median ms (rentang) | Rust Hybrid / Paralel median ms (rentang) | Speedup |
| --- | ---: | ---: | ---: |
| `geometry`: `cluster_text_boxes` (400) | 1,102 (1,096–1,136) | 0,019 (0,019–0,024) | **58,00×** |
| `geometry`: `dedupe_region_indices` area (400) | 22,429 (12,112–22,745) | 0,250 (0,111–0,467) | **89,72×** |
| `geometry`: `dedupe_region_indices` conf (400) | 15,895 (15,544–21,104) | 0,109 (0,105–0,147) | **145,83×** |
| `geometry`: `partition_bubble_rects` (400×500×80) | 41,222 (36,174–48,830) | 1,059 (0,905–1,451) | **38,93×** |
| `geometry`: `check_rect_collisions` (400) | 11,144 (8,350–11,326) | 0,422 (0,256–0,548) | **26,41×** |
| `geometry`: Full suite (+10 QC) | 81,513 (78,451–88,232) | 2,235 (2,153–3,143) | **36,47×** |
| `imaging`: `buffer_baseline` | 19,085 (18,221–21,546) | 6,497 (5,771–9,363) | **2,94×** |
| `imaging`: `safe_bubble_interior` (72 crop) | 27,860 (24,313–58,582) | 10,345 (9,693–14,824) | **2,69×** |
| `imaging`: `build_text_pixel_mask` (10 QC) | 535,157 (525,837–558,823) | 113,848 (104,651–124,522) | **4,70×** |
| `imaging`: `extract_page_inpaint_rois` (10 mask) | 25,125 (24,083–27,741) | 8,573 (8,342–9,512) | **2,93×** |
| `imaging`: `merge_boxes_into_rois` (10 mask) | 24,611 (23,232–26,057) | 3,780 (3,751–4,091) | **6,51×** |
| `imaging`: `composite_unmasked` (10 QC) | 74,365 (63,026–80,029) | 18,076 (14,915–19,084) | **4,11×** |
| `imaging`: `bgr_to_gray` / `bgr_to_rgb` / `crop_roi_u8` | 5,07 / 8,08 / 2,49 ms | 12,02 / 11,74 / 3,12 ms | 0,42–0,80× *(tetap OpenCV)* |
| `imaging`: `pad_img_to_modulo` (8/sq512) | 10,824 (8,829–14,779) | 9,180 (8,181–12,446) | 1,18× *(tetap NumPy)* |
| `project`: `build_cleaned_patch_rgba` (10 QC) | 243,099 (222,040–246,131) | 19,279 (17,819–19,942) | **12,61×** |
| `project`: `encode_cleaned_state` (+WebP) | 485,877 (436,638–493,548) | 267,145 (249,517–301,446) | **1,82×** |
| `project`: `apply_cleaned_patch` (10 QC) | 123,020 (115,712–126,861) | 75,690 (74,165–89,515) | **1,63×** |
| `project`: `decode_cleaned_image` (+WebP) | 184,787 (181,160–201,115) | 141,530 (130,124–147,310) | **1,31×** |
| `export`: `BatchSaveWorker` WEBP q=100 (1w vs 4w) | 2859,131 (2761,841–2875,540) | 1233,494 (1219,926–1282,667) | **2,32×** |
| `export`: `BatchSaveWorker` PNG (1w vs 4w) | 1688,971 (1637,104–1740,804) | 609,894 (601,314–617,630) | **2,77×** |
| `export`: `write_typeset_cbz` (`DEF` vs `STORED`) | 125,689 (117,096–135,514) | 14,125 (10,529–16,833) | **8,90×** |

### 2.3 Ringkasan Inferensi GPU RX 6600 DirectML (Batch 5–5.2)

| Engine | CPU | RX 6600 DirectML | Node GPU / CPU | VRAM | Catatan |
| --- | ---: | ---: | --- | ---: | --- |
| RF-DETR (per halaman 002/003) | 5,02–5,09 dtk | **0,64 dtk** | DirectML ONNX | — | Pergeseran batas panel maks 46 px; opt-in |
| `lama_large` (10 halaman QC) | 33,04 dtk | **3,12 dtk** | 4 `Dml` / **0 `CPU`** | 732,4 MB | `bw_hair_gt` 22,76 dB (+11,25 dB vs Big-LaMa) |
| `aot` (10 halaman QC) | 18,45 dtk | **1,60 dtk** | 4 `Dml` / **0 `CPU`** | **293,3 MB** | Lemah di screentone B/W (9,16 dB) |
| `migan` (10 halaman QC) | 14,97 dtk | **1,57 dtk** | DirectML ONNX | 552,3 MB | Cepat untuk area warna halus |
| `manga_inpaintor` (10 halaman QC) | 95,92 dtk *(5.1)* | **11,12 dtk** | DirectML ONNX | 806,7 MB | Grayscale khusus manga B/W |
| `smart_auto` (5.2, 10 halaman QC) | 4,98 dtk | **1,86 dtk** | Hybrid (`lama_large` DML) | 732,4 MB | `manhwa_lighting_sfx` 23,67 dB; `bw_hair_gt` 22,72 dB |

## 3. Uji Kebocoran Memori & Stress Test Chapter Besar (`benchmarks/batch6_stress.py`)

- **Memory Leak Test (20 siklus penuh pada 10 halaman QC asli 836×1200 — mask, ROI, composite, encode/decode `cleaned_patch`, save/load `.manga_proj` v5)**:
  - Siklus 1: `402,89 MiB` · Siklus 3: `403,66 MiB` · Siklus 10: `404,31 MiB` · Siklus 15: **`404,32 MiB`** · Siklus 20: **`404,32 MiB`**.
  - Drift siklus 3→20: **`+0,66 MiB`** (`+0,039 MiB/siklus`, **`0,00 MiB`** pertumbuhan pada 5 siklus terakhir). **Lulus.**
- **Stress Test 100 Halaman (720 area teks, 100 `cleaned_patch`)**:
  - Geometri + mask 100 halaman: **`1,129 dtk`** (`88,6 hal/dtk`).
  - Simpan + baca ulang `.manga_proj` v5 (100 halaman, `255.192 B`): **`0,101 dtk`**.
  - Ekspor paralel `BatchSaveWorker` WebP `q=100` (`4 worker`): **`10,288 dtk`** (`9,72 hal/dtk`, `0` error, `0` file `.tmp`).
  - Ekspor `write_typeset_cbz` (`ZIP_STORED`, `45.054.522 B`): **`0,602 dtk`**.
  - `prefetch_pages` decode berurutan 100 halaman + pembatalan: **`0,241 dtk`**.
  - RSS akhir: **`426,8 MiB`** · Puncak working set: **`553,0 MiB`**. **Lulus.**

## 4. Packaging, Uji Windows Bersih, Fallback & Rollback

- **Wheel rilis**: `mangatranslate_rs-0.4.0-cp311-cp311-win_amd64.whl` (`795.737 B`, SHA256 `85855a3556f9a435e90554e40a6022b908a87e71380de9aeee6c16a08a37c78f`).
- **Audit PE32+ DLL (`mangatranslate_rs.cp311-win_amd64.pyd`)**: `bcryptprimitives.dll`, `KERNEL32.dll`, `msvcrt.dll`, `ntdll.dll`, `api-ms-win-core-synch-l1-2-0.dll`, `USERENV.dll`, `WS2_32.dll`, `python311.dll` — **0 dependensi MinGW/GCC/Cargo**.
- **Executable launcher**: `MangaTranslate.exe` v14.9.9.19 (`39.940.577 B` / `38,09 MiB`, SHA256 `241bd5854ac8c208e296e1267ff5a9030bacf49956f54fa143f9993e6e77c4c4`) dibangun via `rust_core/build_package.py` dengan pengecualian paket ML/QtWebEngine berat. First-run setup (`src/ui/bootstrap_setup.py`) mendukung pemasangan otomatis opsional wheel `mangatranslate_rs` lokal dan tetap non-fatal bila tidak tersedia.
- **Uji Windows bersih (`PATH` tanpa Rust/Cargo/MinGW)**:
  - Venv baru kosong: `get_rust_backend_status()` mengembalikan `{"state": "missing"}`. Setelah `pip install --no-deps mangatranslate_rs-0.4.0-*.whl`: `{"state": "ready", "version": "0.4.0"}`, `health_check`, `cluster_text_boxes`, dan `diff_cleaned_bbox` lulus.
  - `MangaTranslate.exe` di direktori bersih: mode normal → `{"version": "14.9.9.19", "rust": {"state": "ready", "version": "0.4.0"}}`; mode `MANGATRANSLATE_DISABLE_RUST=1` → `{"version": "14.9.9.19", "rust": {"state": "disabled"}}` (exit code 0).
- **Uji rollback nyata (`checkpoint/batch-0`, `f250396`, `v14.9.9.11` murni Python)**:
  - Arsip `.manga_proj` v5 yang ditulis oleh `v14.9.9.19` (Rust aktif, 9 area `001.jpg`, `redo`, metadata, `cleaned_patch`) berhasil dibuka dan didekode di worktree terpisah `checkpoint/batch-0` dengan `schema_version == 5`, `areas == 9`, `redo` & `history_entries` utuh, dan **piksel identik 100%** (`pixel_exact: true`).
- **Matriks regresi**:
  - `cargo test`: **12/12 lulus**.
  - `pytest tests rust_core` (Rust aktif + seluruh 4 uji perangkat keras RX 6600 DirectML): **219 passed**.
  - `pytest tests rust_core` (`MANGATRANSLATE_DISABLE_RUST=1`): **217 passed, 2 skipped** (2 tes parity khusus Rust).

## 5. Keputusan per Modul (Pertahankan vs Tetap Python)

| Modul / Komponen | Keputusan | Alasan Berbasis Bukti |
| --- | --- | --- |
| `rust_core/src/geometry/` | **PERTAHANKAN (Rust)** | Speedup 26×–145× (36,47× suite), paritas QRect 100%, 0 risiko DLL |
| `rust_core/src/imaging/` (mask, ROI, composite) | **PERTAHANKAN (Rust)** | Speedup 2,69×–6,51×, RAM puncak -16,9 MiB, zero-copy `PyBuffer` |
| `bgr_to_gray`, `bgr_to_rgb`, `crop_roi_u8`, `pad_img_to_modulo` | **TETAP OpenCV/NumPy** | OpenCV AVX2 SIMD setara/lebih cepat (0,42×–1,18×) |
| `rust_core/src/project/` (`cleaned_patch`) | **PERTAHANKAN (Rust)** | Diff RGBA 12,61×, encode +WebP 1,82×, decode +WebP 1,31× |
| Penulis ZIP `.manga_proj` v5 | **TETAP Python (`zipfile`)** | Hanya 8,9–10,1 ms / 10 halaman (100 hal = 0,10 dtk); bukan bottleneck, risiko kompatibilitas rendah |
| `BatchSaveWorker` & `ArchiveExportWorker` | **PERTAHANKAN (Hybrid Pool)** | WebP 2,32×, PNG 2,77×, CBZ `STORED` 8,90×, byte-exact & atomik |
| `lama_large`, `migan`, `manga_inpaintor`, `RF-DETR` (DirectML) | **PERTAHANKAN (Opsional / Opt-in)** | Percepatan 7,8×–26,2× di RX 6600; default `big_lama` tetap sampai uji manhwa nyata |
| `aot` | **OPSIONAL (Bukan Smart Auto)** | Sangat ringan (293 MB VRAM), lemah di screentone B/W (9,16 dB) |
| Rendering teks & font Qt | **TETAP PyQt5** | Konsistensi metrik font, outline/warp/screentone, dan biaya migrasi UI sangat besar |

## 6. Evaluasi Tahap Lanjutan — Full Rust (Batch 7–11)

**Rekomendasi: PERTAHANKAN arsitektur Hybrid Python + Rust + DirectML sekarang — JANGAN lanjut ke migrasi UI Full Rust (Slint/Tauri) dalam waktu dekat.**

Alasannya berbasis data pengukuran di mesin ini:
1. **Bottleneck CPU sudah terselesaikan**: mask 10 halaman sudah turun dari `592 ms` (Batch 0) menjadi `111 ms`; geometri tinggal `2,2 ms`; save/load 100 halaman hanya `0,10 dtk`; dan inferensi inpaint/deteksi yang dulu puluhan hingga ratusan detik kini hanya **1,6–3,1 detik per 10 halaman** di RX 6600 DirectML.
2. **Sisa waktu terbesar bersifat I/O & jaringan/encoding eksternal** (ekspor WebP C++/libwebp, panggilan API OpenRouter/LLM, inferensi ONNX/GPU) — memindahkan UI PyQt5 (~10.000 baris `main_window.py` + canvas interaktif + advanced text editor + font shaping) ke Slint atau Tauri **tidak akan mempercepat** tahap-tahap tersebut, justru menambah risiko regresi visual, pergeseran tata letak teks, dan biaya pemeliharaan tinggi.
3. **Prioritas yang lebih bernilai sebelum mempertimbangkan Batch 7 (ONNX-only) atau perubahan default**:
   - Uji `Smart Auto 5.2` + `LaMa Large 512px` DirectML pada **1–2 chapter manhwa berwarna asli** sebelum mengganti default `big_lama`.
   - Perbaiki cakupan mask untuk teks yang menempel pada garis/screentone (kasus halaman `001` area 4 di mana ~50% glif masih di luar mask merah).
   - Verifikasi CUDA pada GPU NVIDIA fisik (saat ini baru teruji melalui simulasi di PC Radeon).
   - Otomatisasi distribusi wheel `mangatranslate_rs` (opsional di release ZIP / GitHub Releases) agar `bootstrap_setup.py` memasangnya mulus bagi pengguna baru.
