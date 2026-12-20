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

Batch 1 menyiapkan pemeriksaan modul saat startup (`API_VERSION = 1`). Batch 2 (`v14.9.9.13`, `mangatranslate_rs 0.2.0`) menambahkan modul geometri & tata letak opsional (`rust_core/src/geometry/`, `src/core/rust_geometry.py`) dengan fallback Python otomatis. Pemrosesan piksel/mask, RF-DETR, Big-LaMa, rendering font Qt, dan penyimpanan proyek masih di Python. Pasang toolchain Rust dan maturin di lingkungan pengembangan. Pengujian lokal memakai Rust 1.100.0 stable-x86_64-pc-windows-gnu, GCC, dlltool dan maturin 1.16.0. Dari root proyek di PowerShell dengan venv aktif (`$env:VIRTUAL_ENV = (Resolve-Path 'venv').Path`), jalankan perintah berikut.

```powershell
venv\Scripts\python.exe -m pip install "maturin>=1.9.4,<2"
venv\Scripts\maturin.exe develop --release --locked --manifest-path rust_core\Cargo.toml
venv\Scripts\python.exe -c "from src.core.rust_bridge import get_rust_backend_status as status; print(status()); assert status()['state']=='ready'"
cargo test --manifest-path rust_core\Cargo.toml
venv\Scripts\python.exe -m pytest rust_core\test_bridge.py rust_core\test_geometry.py -q
venv\Scripts\python.exe benchmarks\geometry_bench.py
```

Untuk menguji wheel, gunakan `maturin build --release --locked --manifest-path rust_core\Cargo.toml --interpreter venv\Scripts\python.exe` lalu pasang wheel yang cocok dari rust_core/target/wheels ke venv yang sama.

Status startup dicatat sebagai Rust extension. Nilai ready berarti API versi 1 merespons health_check. Nilai missing, incompatible, unhealthy, broken atau disabled mempertahankan Python. Probe tersimpan selama proses berjalan. Mulai ulang setelah mengganti wheel.

```powershell
$env:MANGATRANSLATE_DISABLE_RUST = "1"
venv\Scripts\python.exe main.py
Remove-Item Env:MANGATRANSLATE_DISABLE_RUST
```

Untuk menonaktifkan hanya modul geometri sambil menjaga modul lain tetap siap, gunakan `MANGATRANSLATE_DISABLE_RUST_GEOMETRY=1`. Sakelar global selalu diutamakan.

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
