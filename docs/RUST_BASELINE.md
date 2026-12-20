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

Batch 1 hanya memeriksa modul saat startup. Pemrosesan halaman tetap di Python. Pasang toolchain Rust dan maturin di lingkungan pengembangan. Pengujian lokal memakai Rust 1.100.0 stable-x86_64-pc-windows-gnu, GCC, dlltool dan maturin 1.16.0. Dari root proyek di PowerShell dengan venv aktif, jalankan perintah berikut.

```powershell
venv\Scripts\python.exe -m pip install "maturin>=1.9.4,<2"
venv\Scripts\maturin.exe develop --release --locked --manifest-path rust_core\Cargo.toml
venv\Scripts\python.exe -c "from src.core.rust_bridge import get_rust_backend_status as status; print(status()); assert status()['state']=='ready'"
venv\Scripts\python.exe -m pytest rust_core\test_bridge.py -q
```

Untuk menguji wheel, gunakan `maturin build --release --locked --manifest-path rust_core\Cargo.toml --interpreter venv\Scripts\python.exe` lalu pasang wheel yang cocok dari rust_core/target/wheels ke venv yang sama.

Status startup dicatat sebagai Rust extension. Nilai ready berarti API versi 1 merespons health_check. Nilai missing, incompatible, unhealthy, broken atau disabled mempertahankan Python. Probe tersimpan selama proses berjalan. Mulai ulang setelah mengganti wheel.

```powershell
$env:MANGATRANSLATE_DISABLE_RUST = "1"
venv\Scripts\python.exe main.py
Remove-Item Env:MANGATRANSLATE_DISABLE_RUST
```

Untuk modul yang kelak memakai rust_enabled("geometry"), gunakan MANGATRANSLATE_DISABLE_RUST_GEOMETRY=1. Sakelar global selalu diutamakan. Belum ada fungsi geometri Rust pada tahap ini.

## Membandingkan hasil

Berkas benchmarks/qc_python.json berisi sidik hasil Python untuk arsip di atas. Untuk masukan atau lingkungan lain, buat acuan baru dari checkpoint/batch-0. Gunakan versi font, DPI, pustaka gambar dan pengaturan yang sama. Perbedaan byte WebP dapat berasal dari versi encoder.

```powershell
venv\Scripts\python.exe benchmarks\compare_qc.py benchmarks\qc_python.json "$env:TEMP\qc-python-01\results.json"
```

Perintah akan keluar dengan kode gagal dan menyebut halaman serta kolom yang berubah. Untuk membandingkan beberapa percobaan, tambahkan jalur results.json lain di akhir perintah.
