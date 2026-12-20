# Acuan migrasi Rust

Jalankan dari root worktree Windows khusus pengujian dengan dependensi aplikasi dan psutil. Gunakan salinan proyek QC tepercaya beserta JPG di direktori yang sama dan direktori keluaran baru di luar repositori. Aplikasi dapat menulis pengaturan lokal saat ditutup.

```powershell
venv\Scripts\python.exe benchmarks\qc_replay.py Manga\QC_auto\QC_auto.manga_proj "$env:TEMP\qc-python-01"
```

Acuan 6fe31fa, i3-12100F, Python 3.11.9, PyQt5 5.15.11 offscreen 100 DPI, CC Wild Words Roman, OpenCV 4.13.0.92, Torch 2.12.0. Arsip SHA256 efe11a811810413f1c643fe0eca2b8f596585cb12e916c8fe25fb92403a18ed5. Sepuluh JPG 836×1200, 72 area. OCR dan terjemahan diambil dari proyek. Tidak mengukur jaringan. Startup jendela dari awal skrip sekali 8,80 detik, RAM setelah tampil 921 MiB, puncak 995 MiB.

| Tahap untuk 10 halaman | Median ms | Rentang ms |
| --- | ---: | ---: |
| Baca arsip | 3 | 2–4 |
| Mask dari poligon atau kotak pembersihan | 592 | 529–750 |
| Tata letak ulang dan gambar | 501 | 455–634 |
| Ekspor WebP kualitas 100 | 2578 | 2454–2797 |
| Simpan ulang arsip dengan patch yang ada | 12 | 10–148 |
| Total termasuk dekode, hash dan verifikasi | 4271 | 3925–4691 |

Satu pemanasan dan lima pengulangan. Bandingkan objek pages di results.json untuk setiap mode, termasuk 003, 004, 006 dan 008. Hash mencakup mask, kotak teks, font, teks dan WebP. Gambar memakai latar bersih dari arsip dan tata letak yang dihitung ulang. Tolok ukur ini memeriksa konsistensi antarversi, bukan kualitas terjemahan atau kecocokan dengan ekspor manual. Penulisan arsip memakai area asli dan memeriksa hasil baca ulang.

Pengukuran terpisah satu kali di CPU, termasuk pemuatan model pertama. RF-DETR dari JPG dan pembersihan dari geometri tersimpan dengan pengaturan Big-LaMa diukur secara independen. Pembersihan termasuk mask dan pengisian langsung jika memungkinkan. Waktu dalam detik berurutan dari halaman 001 hingga 010.

- RF-DETR 13,648 / 4,723 / 5,650 / 5,589 / 5,295 / 5,682 / 5,764 / 4,696 / 4,562 / 5,087
- Pembersihan 3,689 / 0,041 / 0,066 / 0,989 / 0,049 / 0,060 / 0,059 / 0,040 / 0,552 / 1,083

## Ekstensi Windows opsional

Batch 1 menyiapkan pemeriksaan modul saat startup (`API_VERSION = 1`). Batch 2 (`v14.9.9.13`, `mangatranslate_rs 0.2.0`) menambahkan modul geometri & tata letak opsional (`rust_core/src/geometry/`, `src/core/rust_geometry.py`). Batch 3 (`v14.9.9.14`, `mangatranslate_rs 0.3.0`) menambahkan modul pengolahan mask & persiapan inpainting opsional (`rust_core/src/imaging/`, `src/core/rust_imaging.py`) menggunakan zero-copy `PyBuffer<u8>`, `BitGrid` `u64`, scanline flood-fill, dan `RleComponents` 8-way CCL. Batch 4 (`v14.9.9.15`, `mangatranslate_rs 0.4.0`) menambahkan modul selisih & komposit `cleaned_patch` opsional (`rust_core/src/project/`, `src/core/rust_project.py`), perlindungan penulis tunggal & pembatalan atomik di `src/core/project_archive.py` (format arsip v5 tetap di Python), paralelisasi terbatas `QImage.save` di `BatchSaveWorker` (render `QPainter` tetap berurutan), serta ekspor background atomik PDF/CBZ (`ArchiveExportWorker`, CBZ `ZIP_STORED` default). RF-DETR, Big-LaMa, rendering font Qt, penulis ZIP `.manga_proj` v5, serta konversi warna/padding SIMD OpenCV/NumPy tetap di Python. Pasang toolchain Rust dan maturin di lingkungan pengembangan. Pengujian lokal memakai Rust 1.100.0 stable-x86_64-pc-windows-gnu, GCC, dlltool dan maturin 1.16.0. Dari root proyek di PowerShell dengan venv aktif (`$env:VIRTUAL_ENV = (Resolve-Path 'venv').Path`), jalankan perintah berikut.

```powershell
venv\Scripts\python.exe -m pip install "maturin>=1.9.4,<2"
venv\Scripts\maturin.exe develop --release --locked --manifest-path rust_core\Cargo.toml
venv\Scripts\python.exe -c "from src.core.rust_bridge import get_rust_backend_status as status; print(status()); assert status()['state']=='ready'"
cargo test --manifest-path rust_core\Cargo.toml
venv\Scripts\python.exe -m pytest rust_core\test_bridge.py rust_core\test_geometry.py rust_core\test_imaging.py rust_core\test_project.py -q
venv\Scripts\python.exe benchmarks\geometry_bench.py
venv\Scripts\python.exe benchmarks\imaging_bench.py
venv\Scripts\python.exe benchmarks\project_bench.py
```

Untuk menguji wheel, gunakan `maturin build --release --locked --manifest-path rust_core\Cargo.toml --interpreter venv\Scripts\python.exe` lalu pasang wheel yang cocok dari rust_core/target/wheels ke venv yang sama.

Status startup dicatat sebagai Rust extension. Nilai ready berarti API versi 1 merespons health_check. Nilai missing, incompatible, unhealthy, broken atau disabled mempertahankan Python. Probe tersimpan selama proses berjalan. Mulai ulang setelah mengganti wheel.

```powershell
$env:MANGATRANSLATE_DISABLE_RUST = "1"
venv\Scripts\python.exe main.py
Remove-Item Env:MANGATRANSLATE_DISABLE_RUST
```

Sakelar per modul: `MANGATRANSLATE_DISABLE_RUST_GEOMETRY=1`, `MANGATRANSLATE_DISABLE_RUST_IMAGING=1`, dan `MANGATRANSLATE_DISABLE_RUST_PROJECT=1`. Sakelar global selalu diutamakan.

## Hasil Benchmark Batch 4 (Project & Export Engine)

Pengukuran `benchmarks/project_bench.py` (`mangatranslate_rs 0.4.0`, 10 halaman QC, 1 pemanasan + 5 pengulangan, kesetaraan piksel dan byte-exact WebP/PNG terverifikasi sebelum pengukuran):

| Operasi | Python / Serial median ms (rentang) | Rust Hybrid / Paralel median ms (rentang) | Speedup | Status produksi |
| --- | ---: | ---: | ---: | --- |
| `build_cleaned_patch_rgba` (10 halaman) | 188,957 (186,592–197,347) | 15,443 (14,885–16,163) | **12,24x** | Aktif Rust |
| `encode_cleaned_state` (+WebP) | 374,498 (370,765–408,205) | 198,731 (196,617–201,558) | **1,88x** | Aktif Rust + WebP |
| `apply_cleaned_patch` (10 halaman) | 91,909 (91,456–128,872) | 58,185 (57,465–66,228) | 1,58x | Aktif Rust |
| `decode_cleaned_image` (+WebP) | 140,557 (137,151–148,459) | 108,579 (105,794–110,880) | 1,29x | Aktif Rust + WebP |
| `BatchSaveWorker` WEBP q=100 (1w vs 4w) | 2266,670 (2256,395–2384,179) | 1072,452 (1034,127–1094,670) | **2,11x** | Aktif (`deque` pool) |
| `BatchSaveWorker` PNG (1w vs 4w) | 1362,421 (1343,537–1372,109) | 530,441 (527,283–538,495) | **2,57x** | Aktif (`deque` pool) |
| `write_typeset_cbz` (`DEFLATED` vs `STORED`) | 100,094 (97,843–108,784) | 9,654 (9,435–10,426) | **10,37x** | Aktif (`ZIP_STORED`) |

Ukuran CBZ 10 halaman QC WebP: `DEFLATED` 4.537.585 B vs `STORED` 4.536.960 B (lebih kecil 625 B karena WebP sudah terkompresi). Seluruh operasi melewati gerbang empiris >= 1,15x.

Pengujian `benchmarks/qc_replay.py` 10 halaman QC Batch 4 (72 area, 1 pemanasan + 5 pengulangan, `QT_QPA_PLATFORM=offscreen`):

| Mode | `startup_s` | RAM idle MiB | RAM puncak MiB | `mask` ms | `layout_draw` ms | `export` ms | `save` ms | `total` ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust aktif (`0.4.0`) | 2,66 | 309,9 | 368,6 | 94,61 | 358,12 | 2066,75 | 8,88 | 2837,92 |
| Project nonaktif | 2,64 | 308,6 | 368,1 | 90,18 | 358,07 | 2031,99 | 9,09 | 2833,60 |
| Rust global nonaktif | 2,70 | 308,5 | 382,9 | 455,78 | 346,19 | 2045,37 | 9,02 | 3211,18 |

*Catatan*: `qc_replay.py` (tidak diubah) memakai `img.save` satu thread dan menyalin ulang `cleaned_patch` existing, sehingga peningkatan Batch 4 terukur penuh pada `benchmarks/project_bench.py`. Seluruh 10 halaman (`count`, `mask`, `layout`, `webp`) identik lintas ketiga mode, 10/10 cocok `Manga/QC_auto/*_typeset.webp` pra-Rust, serta `mask` & `layout` cocok 10/10 terhadap `benchmarks/qc_python.json` (selisih `webp` pada `001.jpg` dan `004.jpg` adalah selisih pra-eksisting sejak `checkpoint/batch-1`).

## Hasil Benchmark Batch 3 (Image Processing & Inpainting Prep)

Pengukuran `benchmarks/imaging_bench.py` (`mangatranslate_rs 0.3.0`, 1 pemanasan + 5 pengulangan, kesetaraan bit-exact `mask` dan `direct_bgr` terverifikasi pada 10/10 halaman QC sebelum pengukuran):

| Operasi | Python/OpenCV median ms (rentang) | Rust median ms (rentang) | Speedup | Status produksi |
| --- | ---: | ---: | ---: | --- |
| `buffer_baseline` (copy+tobytes vs in-place gray) | 19,972 (17,919–22,593) | 6,852 (6,443–8,552) | 2,91x | Acuan buffer |
| `bgr_to_gray` (10 halaman) | 4,551 (4,214–7,397) | 8,157 (7,885–10,379) | 0,56x | Tetap OpenCV AVX2 |
| `bgr_to_rgb` (10 halaman) | 11,631 (9,846–12,555) | 16,789 (15,179–18,321) | 0,69x | Tetap OpenCV AVX2 |
| `crop_roi_u8` swap R/B (10 ROI) | 3,322 (3,068–4,589) | 5,577 (5,505–6,839) | 0,60x | Tetap OpenCV AVX2 |
| `safe_bubble_interior` (72 crop) | 22,649 (22,370–28,246) | 10,067 (10,027–10,390) | 2,25x | Aktif Rust |
| `build_text_pixel_mask` (10 halaman QC) | 565,496 (487,491–680,183) | 103,135 (97,121–109,872) | **5,48x** | Aktif Rust |
| `extract_page_inpaint_rois` (10 mask) | 24,558 (23,972–25,297) | 8,532 (8,199–10,164) | 2,88x | Aktif Rust |
| `merge_boxes_into_rois` (10 mask) | 24,333 (23,531–27,862) | 4,518 (3,838–5,005) | **5,39x** | Aktif Rust |
| `pad_img_to_modulo` 8/sq512 (10 halaman) | 12,767 (12,184–13,415) | 12,543 (12,434–12,830) | 1,02x | Tetap NumPy (<1,15x) |
| `composite_unmasked` (10 halaman) | 64,877 (63,403–73,226) | 17,789 (16,617–18,167) | **3,65x** | Aktif Rust |

*Catatan iterasi*: draf awal Batch 3 (memakai `PyBuffer::to_vec`/`copy_from_slice` + dilasi skalar) lebih lambat (`build_text_pixel_mask` 638,78 ms / 0,86x); setelah diganti zero-copy `PyBuffer` + `BitGrid` `u64` + scanline flood-fill + `RleComponents`, waktu turun menjadi 103,14 ms (5,48x). Gerbang empiris (<1,15x) menahan `bgr_to_gray`, `bgr_to_rgb`, `crop_roi_u8`, dan `pad_img_to_modulo` pada OpenCV/NumPy.

Pengujian `benchmarks/qc_replay.py` 10 halaman QC Batch 3 (72 area, 1 pemanasan + 5 pengulangan, `QT_QPA_PLATFORM=offscreen`):

| Mode | `startup_s` | RAM idle MiB | RAM puncak MiB | `mask` ms | `layout_draw` ms | `export` ms | `save` ms | `total` ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust aktif (`0.3.0`) | 2,90 | 308,8 | **368,8** | **93,54** | 373,06 | 2113,54 | 9,54 | **2947,64** |
| Imaging nonaktif | 2,79 | 309,2 | 384,7 | 441,55 | 349,85 | 2043,76 | 8,31 | 3184,73 |
| Rust global nonaktif | 2,73 | 309,0 | 385,9 | 442,05 | 352,62 | 2038,02 | 9,27 | 3171,77 |

Tahap `mask` membaik **4,73x** (442,05 ms → 93,54 ms) dan RAM puncak turun **17,1 MiB** (385,9 → 368,8 MiB). Seluruh 10 halaman (`count`, `mask`, `layout`, `webp`) identik antara ketiga mode dan 10/10 cocok dengan `Manga/QC_auto/*_typeset.webp` pra-Rust; `mask` dan `layout` cocok 10/10 terhadap `benchmarks/qc_python.json` (selisih `webp` pada `001.jpg` dan `004.jpg` tetap selisih pra-eksisting sejak `checkpoint/batch-1`). Bottleneck terbesar tersisa: `export` WebP (~2,11 dtk, ~72% waktu total).

## Hasil Benchmark Batch 2 (Geometri & Tata Letak)

Pengukuran `benchmarks/geometry_bench.py` (1 pemanasan, 5 pengulangan, kesetaraan keluaran Python dan Rust terverifikasi sebelum pengukuran):

| Operasi | Python median ms (rentang) | Rust median ms (rentang) | Speedup |
| --- | ---: | ---: | ---: |
| `cluster_text_boxes` (400 kotak) | 1,149 (1,140–1,249) | 0,019 (0,018–0,023) | 60,47x |
| `dedupe_region_indices` area (400 kotak) | 12,163 (11,919–12,375) | 0,096 (0,091–0,107) | 126,70x |
| `dedupe_region_indices` confidence (400 kotak) | 15,255 (14,965–16,856) | 0,121 (0,119–0,129) | 126,07x |
| `partition_bubble_rects` (400×500×80) | 30,814 (30,043–40,417) | 0,922 (0,911–0,958) | 33,42x |
| `check_rect_collisions` (400 kotak) | 8,652 (8,294–9,182) | 0,242 (0,224–0,285) | 35,75x |
| Full suite (termasuk 10 halaman QC) | 74,482 (69,290–77,322) | 2,168 (2,109–3,222) | 34,36x |

Pengujian `benchmarks/qc_replay.py` 10 halaman QC (72 area, 1 pemanasan + 5 pengulangan, `QT_QPA_PLATFORM=offscreen`):

| Mode | `startup_s` | RAM idle MiB | RAM puncak MiB | `mask` ms | `layout_draw` ms | `export` ms | `save` ms | `total` ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust aktif (`0.2.0`) | 2,83 | 309,3 | 386,1 | 477,02 | 374,43 | 2187,78 | 10,22 | 3407,79 |
| Geometri nonaktif | 2,89 | 309,6 | 385,9 | 478,67 | 384,63 | 2265,54 | 8,49 | 3524,30 |
| Rust global nonaktif | 3,05 | 309,7 | 385,4 | 480,72 | 396,70 | 2229,71 | 9,43 | 3469,85 |

Konsistensi 10 halaman QC (termasuk `003.jpg` dan `006.jpg`):
- Seluruh 10 halaman (`mask`, `layout`, dan `webp`) **identik** antara Rust aktif, geometri nonaktif, Rust global nonaktif, eksekusi bersih `checkpoint/batch-1` (`1ca077b`), dan berkas `Manga/QC_auto/*_typeset.webp` pra-Rust (2026-12-19).
- Terhadap `benchmarks/qc_python.json`, seluruh 10/10 halaman cocok pada `mask` dan `layout`, serta 8/10 cocok pada `webp`. Dua berkas (`001.jpg`: `8b9f30f81be3...` vs `8a33a8c98bc7...`, `004.jpg`: `5d23f38a7c40...` vs `c55b66094fbd...`) sudah berbeda identik pada `checkpoint/batch-1` (`1ca077b`) sendiri — bukan regresi Batch 2. `benchmarks/qc_python.json` sengaja tidak diubah.
- Catatan: `layout_draw` tetap didominasi pengukuran & rendering font Qt, dan `export` WebP (2,19 dtk) serta `mask` (0,48 dtk) masih berada di Python — keduanya kandidat utama untuk Batch 3/4.

## Membandingkan hasil

Berkas benchmarks/qc_python.json berisi sidik hasil Python untuk arsip di atas. Untuk masukan atau lingkungan lain, buat acuan baru dari checkpoint/batch-0. Gunakan versi font, DPI, pustaka gambar dan pengaturan yang sama. Perbedaan byte WebP dapat berasal dari versi encoder.

```powershell
venv\Scripts\python.exe benchmarks\compare_qc.py benchmarks\qc_python.json "$env:TEMP\qc-python-01\results.json"
```

Perintah akan keluar dengan kode gagal dan menyebut halaman serta kolom yang berubah. Untuk membandingkan beberapa percobaan, tambahkan jalur results.json lain di akhir perintah.

## Batch 5 — Pemrosesan paralel dan GPU lokal

Versi eksperimen 14.9.9.16 memakai ekstensi Rust 0.4.0 dari Batch 4. Penjadwalan berjalan di Python dan inferensi melalui PyTorch atau ONNX Runtime. Pengaturan ada di Settings → Performance. Simpan sebelum menjalankan Test hardware atau Run benchmark. Mulai ulang aplikasi setelah mengubah pilihan perangkat untuk pembaca OCR yang sudah dimuat.

| Pilihan | RF-DETR dan MI-GAN | Big-LaMa dan Manga-OCR |
| --- | --- | --- |
| Auto | CUDA jika tersedia, lalu CPU | CUDA jika tersedia, lalu CPU |
| CPU | CPU | CPU |
| CUDA | PyTorch CUDA, kembali ke CPU saat gagal | PyTorch CUDA, kembali ke CPU saat gagal |
| DirectML | ONNX lokal yang kompatibel, lalu CPU | CPU |

DirectML bersifat opt-in karena batas deteksi dapat berubah. Tidak ada penggantian otomatis Big-LaMa menjadi MI-GAN. Untuk menguji Radeon, pilih DirectML, izinkan Detection dan Inpaint, lalu simpan. Untuk akselerasi inpaint pilih MI-GAN dan perangkat inpaint Otomatis. Memilih CPU di pengaturan pembersihan tetap memaksa CPU. Ambang VRAM CUDA adalah pemeriksaan sebelum memulai tugas dan tidak menjamin batas alokasi. GPU lokal tidak mempercepat permintaan OpenRouter.

### Pemasangan dan uji Windows

Pada worktree pengembangan ini runtime DirectML sudah terpasang di venv lokal. Dua ekspor ONNX berada di src/models dan tidak masuk Git. Untuk mesin lain gunakan venv Windows x64 terpisah dengan dependensi aplikasi, bobot lokal tepercaya, dan satu distribusi ONNX Runtime. Hindari memasang paket CPU, GPU dan DirectML ke direktori site-packages yang sama. Jalankan dari root proyek. Ekspor ulang setelah mengganti bobot.

```powershell
venv\Scripts\python.exe -m pip install onnxruntime-directml==1.24.4 onnx==1.22.0
venv\Scripts\python.exe -m rust_core.export_rfdetr
venv\Scripts\python.exe -m rust_core.export_migan
venv\Scripts\python.exe main.py
```

Untuk RTX, gunakan lingkungan PyTorch dengan CUDA yang sesuai driver. Jalur CUDA tidak memerlukan kedua ekspor ONNX. Ketersediaan CUDA dan kegagalan alokasi diuji dengan simulasi di PC Radeon ini. Belum ada pengukuran hardware NVIDIA.

Test hardware menampilkan adapter, perangkat pilihan dan status berkas ONNX. Run benchmark mengukur RF-DETR pada halaman sintetis lokal setelah satu pemanasan, median tiga pengulangan termasuk persiapan dan postprocessing. Nama perangkat menunjukkan jalur yang benar-benar dipakai, termasuk saat beralih ke CPU. Tidak ada panggilan API. Jalankan saat tidak memproses bab lain.

### Antrean dan pembatalan

Eco memproses satu halaman tanpa menyiapkan halaman berikutnya. Balanced menampung hingga dua halaman, Performance hingga empat, Custom membatasi pekerja ekspor hingga delapan. Persiapan bab dibatasi empat halaman termasuk halaman aktif dan jumlah inti CPU. MANGATRANSLATE_BATCH_SAVE_WORKERS yang diberikan secara eksplisit tetap mengesampingkan pengaturan ekspor. Satu pekerja layout dapat mendeteksi halaman berikutnya saat OCR halaman sebelumnya berjalan. Jalur AI Vision tidak memulai deteksi lokal. Konteks, terjemahan, QC dan pengiriman hasil mengikuti urutan bab. Antrean GPU memakai kunci bersama untuk RF-DETR, MI-GAN, model inpaint lokal, Manga-OCR dan prediksi YOLO CUDA. Pembatalan menghentikan pekerjaan tertunda. Inferensi yang telanjur berjalan dapat membutuhkan waktu sampai selesai.

### Pengamatan di Radeon RX 6600

- CPU dan DirectML menghasilkan 159 area pada sepuluh halaman, jumlah sama per halaman. Seluruh batas kotak teks cocok dalam toleransi 3 piksel. Batas panel bergeser hingga 46 piksel pada 005 dan 12 piksel pada 009. Periksa panel sebelum mengaktifkan DirectML untuk satu bab.
- MI-GAN diuji dengan mask persegi sintetis pada 005 dan 008. Area di luar mask identik. Selisih maksimum di dalam mask adalah 1 tingkat warna. Pengukuran kedua per halaman sekitar 73 ms DirectML dan 1,10–1,31 detik CPU. Ini waktu satu area uji, bukan seluruh halaman.
- Ekspor Big-LaMa lokal ke ONNX opset 17 berhenti pada aten::fft_rfftn. Big-LaMa tetap tersedia melalui PyTorch. Hasil benchmark sintetis RF-DETR melalui panel sekitar 672 ms per halaman di DirectML.
- Uji pemutaran ulang memakai teks serta latar arsip yang telah tersimpan. Sepuluh WebP cocok dengan QC_auto. Selisih acuan lama pada 001 dan 004 tetap ada. Uji ini tidak membuktikan bahwa inferensi GPU akan menghasilkan ekspor yang identik.

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$env:HF_HUB_OFFLINE = "1"
$env:TEST_MIGAN_DML = "1"
$env:TEST_RFDETR_DML = "1"
venv\Scripts\python.exe -m pytest rust_core/test_acceleration.py rust_core/test_pipeline.py rust_core/test_performance_ui.py rust_core/test_rfdetr_gpu.py -q
```

Untuk kembali ke CPU pilih CPU di Performance. Untuk kembali ke perilaku sebelum perubahan antrean, gunakan checkpoint/batch-4 di worktree yang terpisah. MANGATRANSLATE_DISABLE_RUST mematikan ekstensi Rust saja. Pengaturan GPU independen.

## Batch 5.1 — Smart Auto dan Manga Inpaintor

Di Settings → Cleanup & Inpaint pilih **Smart Auto (Eksperimental)**. Default tetap Big-LaMa. Smart Auto mencoba warna polos, pola titik berulang yang lolos pemeriksaan periodisitas dua arah, Manga Inpaintor untuk tekstur monokrom, MI-GAN untuk warna, serta Big-LaMa untuk latar lainnya. OpenCV Telea tersedia sebagai cadangan lokal. Pengunduhan otomatis tidak dijalankan oleh Smart Auto.

Smart Auto menjaga piksel di luar mask. Deteksi sisa teks bersifat heuristik dari perubahan piksel, kontras dan pergeseran warna. Sistem dapat mencoba satu metode alternatif dan menandai gambar kompleks di QC Full Page. Tetap periksa garis, wajah, teks yang luput dari mask, serta kemungkinan sambungan antarpotongan. Fitur ini tidak melakukan segmentasi wajah. Model Manga Inpaintor lokal memerlukan input kelima berupa tensor satu. Pemrosesan memakai potongan maksimal 384 × 384 dengan konteks hingga 48 piksel per sisi untuk membatasi memori.

Radeon RX 6600 dapat menjalankan kedua tahap Manga Inpaintor melalui DirectML. Gunakan dependensi Batch 5. Untuk membuat ulang ekspor dari kedua berkas JIT lokal, jalankan `venv\Scripts\python.exe -m rust_core.export_manga` dalam proses terpisah. Penerjemahan operator khusus model ini diuji dengan PyTorch 2.12 dan ONNX opset 17. Pilih Performance → DirectML dan perangkat inpaint Otomatis. Big-LaMa tetap memakai CPU di mesin ini. CUDA belum diuji dengan hardware RTX.

### Pembandingan offline

Jalankan dari root worktree eksperimen dengan salinan arsip tepercaya di Manga/QC_auto dan direktori keluaran baru. Mask menyatukan piksel yang biasanya ditangani direct fill dan mask teks. Semua masukan asli, mask dan PNG hasil disimpan di luar Git. Buka index.html secara lokal.

```powershell
$out = Join-Path $env:TEMP ("inpaint-" + (Get-Date -Format yyyyMMdd-HHmmss))
venv\Scripts\python.exe benchmarks/inpaint_qc.py $out prepare
foreach ($engine in 'big_lama','manga_inpaintor','migan','smart_auto') {
    venv\Scripts\python.exe benchmarks/inpaint_qc.py $out $engine
}
foreach ($engine in 'manga_inpaintor','migan','smart_auto') {
    venv\Scripts\python.exe benchmarks/inpaint_qc.py $out $engine --device directml
}
venv\Scripts\python.exe benchmarks/inpaint_report.py $out
```

Satu lintasan 10 halaman per konfigurasi. Waktu mencakup pemuatan model pertama dan pergantian model, tanpa OCR, terjemahan, persiapan mask atau penyimpanan PNG. RAM adalah puncak working set proses Windows. VRAM adalah maksimum sampel GPU Process Memory Dedicated Usage untuk proses uji, sehingga lonjakan singkat bisa terlewat. Beban mesin berubah selama percobaan. Hasil tidak menggambarkan waktu Full Page Translate.

| Metode | CPU detik | RAM CPU MiB | RX 6600 + CPU detik | RAM mode RX MiB | VRAM teramati MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Big-LaMa | 128,66 | 2103 | — | — | — |
| Manga Inpaintor | 95,92 | 1187 | 13,11 | 524 | 807 |
| MI-GAN | 18,62 | 791 | 1,86 | 406 | 552 |
| Smart Auto | 5,04 | 761 | 4,77 | 860 | 517 |

Pada 72 area, Smart Auto memilih 67 isian polos, dua pola titik, dua Big-LaMa, satu Manga Inpaintor. Mayoritas balon polos menjelaskan kecepatan dan membatasi generalisasi ke komik berwarna. Hasil CPU dan mode RX identik untuk Smart Auto. Perbedaan maksimum Manga Inpaintor dan MI-GAN satu tingkat kanal. Semua 70 keluaran mempertahankan piksel di luar mask. Inspeksi visual menunjukkan perbaikan pola pada 001 area 2 dan 009 area 1. Halaman 001 area 4 masih berisiko sisa teks di atas ilustrasi. Tidak ada gambar bersih acuan untuk menentukan skor kualitas absolut.

## Batch 5.2 — LaMa Large 512px, AOT dan DirectML MatMul-FFT

Versi eksperimen 14.9.9.18 menambahkan `lama_large` (`dreMaz/AnimeMangaInpainting`, `lama_large_512px.ckpt`, SHA256 terverifikasi) dan `aot` (`zyddnys/manga-image-translator` `beta-0.3/inpainting.ckpt`, SHA256 terverifikasi) sebagai pilihan opsional. Default tetap `big_lama` sampai evaluasi chapter-wide final disetujui.

- Arsitektur mandiri di `src/core/inpaint_models.py` mengganti `torch.fft.rfftn`/`irfftn` pada LaMa Large menjadi proyeksi matriks DFT 2D ortogonal (`MatMulFourier2D`) saat diekspor ke ONNX 512×512 sehingga berjalan penuh di `DmlExecutionProvider` tanpa fallback CPU (`0` node CPU). AOT melipat Scaled Weight Standardization saat load (`fold_ws_weights`) dan menghindari `aten::std`.
- `verify_file_md5` dan `download_file_verified` mendukung digest MD5 (32 hex) maupun SHA256 (64 hex).
- Skrip ekspor & verifikasi node GPU: `venv\Scripts\python.exe -m rust_core.export_lama --verify-dml` dan `venv\Scripts\python.exe -m rust_core.export_aot --verify-dml`.
- Saat `lama_large` tersedia lokal, `Smart Auto` (`prefer_lama_large=True`) mengarahkan area kompleks, warna kontras tinggi (manhwa), dan garis/rambut monokrom kontras tinggi (`std > 45`) ke `lama_large` (tetap menandai `review_artwork`), area warna halus ke `migan`, serta pola titik periodik ke `screentone`.

### Profil ONNX Runtime DirectML (RX 6600, 512×512)

| Model ONNX | Ukuran | Node GPU / CPU | CPU PyTorch ms | RX 6600 DirectML ms | Percepatan | Selisih maks vs CPU |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| `lama_large_512px.onnx` | 210.832.969 B | 4 `Dml` / 0 `CPU` | 2713,5 | **103,5** | **26,2×** | 0,0030 / 255 |
| `aot_inpainting.onnx` | 23.032.561 B | 4 `Dml` / 0 `CPU` | 1398,1 | **61,9** | **22,6×** | 0,0091 / 255 |

### Benchmark 10 Halaman QC (`benchmarks/inpaint_qc.py`, 72 area)

Satu lintasan 10 halaman per konfigurasi (termasuk pemuatan model pertama). Seluruh keluaran memiliki `0` piksel berubah di luar mask; paritas `max |cpu - directml|` pada 10 halaman QC adalah `1 / 255` untuk `lama_large`, `aot`, dan `smart_auto`.

| Engine | CPU dtk | RAM CPU MiB | RX 6600 DirectML dtk | RAM DML MiB | VRAM teramati MB |
| --- | ---: | ---: | ---: | ---: | ---: |
| `big_lama` | 76,98 | 2103,7 | — | — | — |
| `manga_inpaintor` | 95,92 (5.1) | 1187 (5.1) | 11,12 | 528,3 | 806,7 |
| `lama_large` | 33,04 | 1009,2 | **3,12** | 620,7 | 732,4 |
| `aot` | 18,45 | 629,0 | **1,60** | 402,6 | 293,3 |
| `migan` | 14,97 | 791,4 | **1,57** | 408,2 | 552,3 |
| `smart_auto` (5.2) | 4,98 | 1004,2 | **1,86** | 617,4 | 732,4 |

### Uji Ground-Truth (`benchmarks/inpaint_challenge_qc.py`)

| Kasus uji | Big-LaMa CPU | LaMa Large DML | AOT DML | Manga Inp DML | MI-GAN DML | Smart Auto 5.2 DML |
| --- | --- | --- | --- | --- | --- | --- |
| `bw_hair_gt` (crop `001.jpg`) | 11,51 dB / MAE 52,42 | **22,76 dB / MAE 13,91** | 9,16 dB / MAE 71,43 | 14,14 dB / MAE 38,28 | 7,49 dB / MAE 87,49 | **22,72 dB / MAE 14,12** |
| `manhwa_lighting_sfx` (512px) | 21,81 dB / MAE 9,34 | **23,24 dB / MAE 8,07** | 21,53 dB / MAE 10,35 | 13,28 dB / MAE 41,19 | 18,95 dB / MAE 13,81 | **23,67 dB / MAE 8,14** |

### Temuan Visual Jujur
- **LaMa Large 512px + Smart Auto 5.2**: unggul telak pada screentone/hair manga B/W (`+11,25 dB` vs Big-LaMa) dan manhwa berwarna/SFX besar (`+1,43–1,86 dB`). Di `001` area 1, Smart Auto memisahkan mask area 1 dari teks screentone di bawahnya sehingga hasil lebih mulus dibanding LaMa Large standalone (yang memperlihatkan echo grid halus saat mask persegi besar menyatu dengan tepi screentone: `interior_std` 3,36 pada `pad512_square` vs 2,33 pada `pad8_native`).
- **AOT**: sangat ringan (22 MB, 293,3 MB VRAM) dan memadai pada blok warna/gradient lembut, namun lemah pada screentone B/W (9,16 dB) dan menimbulkan sedikit semburat warna merah muda/ungu pada manga grayscale (`001` area 4, `009` area 1). Tidak dimasukkan ke routing otomatis `Smart Auto`.
- **Halaman `001` area 4**: sebagian glif Jepang masih berada di luar mask merah `001-mask.png` (~50% tertutup), sehingga sisa teks disebabkan keterbatasan generasi mask, bukan hanya model inpainting. Smart Auto tetap menandai area tersebut sebagai `review_artwork`.

## Batch 6 — Packaging, Stress Test & Evaluasi Akhir (`v14.9.9.19`)

Evaluasi lengkap dan keputusan per modul tersedia di [RUST_EVALUATION_REPORT.md](RUST_EVALUATION_REPORT.md).

### Perintah build paket Windows yang dapat diulang

```powershell
venv\Scripts\python.exe -m rust_core.build_package --update-root-exe --out-dir dist
venv\Scripts\python.exe benchmarks\batch6_stress.py --out dist\stress_results.json
```

- Wheel rilis: `mangatranslate_rs-0.4.0-cp311-cp311-win_amd64.whl` (795.737 B, audit PE32+ bersih: hanya DLL OS Windows + `python311.dll`).
- Launcher EXE: `MangaTranslate.exe` v14.9.9.19 (39.940.577 B / 38,09 MiB, SHA256 `241bd5854ac8c208e296e1267ff5a9030bacf49956f54fa143f9993e6e77c4c4`). `src/ui/bootstrap_setup.py` memasang wheel `mangatranslate_rs` lokal secara otomatis (non-fatal) jika tersedia di `wheels/` atau `rust_core/target/wheels/`.
- Ringkasan uji Batch 6: memory leak 20 siklus `+0,66 MiB` (`0,00 MiB` di siklus 15→20); stress test 100 halaman (`720` area): mask+geometri `1,13 dtk`, save/load `.manga_proj` v5 `0,10 dtk`, ekspor 100 WebP paralel `10,29 dtk`, CBZ `0,60 dtk`, puncak RAM `553,0 MiB`; uji Windows bersih (`PATH` tanpa Rust/MinGW) + `MangaTranslate.exe` lulus; rollback nyata ke `checkpoint/batch-0` (`v14.9.9.11`) lulus pixel-exact; `cargo test` 12/12, `pytest` 219/219 (aktif + DirectML) dan 217 passed / 2 skipped (`MANGATRANSLATE_DISABLE_RUST=1`).
- Rekomendasi akhir: pertahankan arsitektur **Hybrid Python + Rust + DirectML**; jangan migrasi UI ke Slint/Tauri untuk saat ini.
