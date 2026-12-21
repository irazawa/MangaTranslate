# MangaTranslate

Terjemahkan manga, manhwa, dan komik di Windows. Buka satu halaman atau satu chapter, baca dialog dengan OCR, hapus teks asli, lalu tata hasil terjemahan di dalam balon. Kamu bisa mengoreksi setiap area sebelum mengekspor komik.

**Windows 10 / 11 (64-bit) · v15.0.1 · Python + Rust**

[**Unduh MangaTranslate Portable untuk Windows x64**](https://github.com/irazawa/MangaTranslate/releases/download/v15.0.1/MangaTranslate-Portable-15.0.1-win-x64.zip) · [Rilis terbaru](https://github.com/irazawa/MangaTranslate/releases/latest) · [Semua versi](https://github.com/irazawa/MangaTranslate/releases)

## Mulai pakai

1. Unduh **Portable** dari tautan di atas. Cukup satu ZIP untuk mulai.
2. Klik kanan ZIP, pilih **Extract All**, lalu pilih lokasi pendek yang bisa kamu tulis, misalnya `D:\Komik`.
3. Buka `D:\Komik\MangaTranslate\MangaTranslate.exe`. Biarkan folder `runtime` dan `src` di samping EXE.

Python 3.11, PyQt5, dan Rust Core 0.4.0 sudah ada di dalam paket. Kamu tidak perlu memasang Python, Rust, Git, atau membuat `venv`.

> **Ingin membagikan aplikasi?** Salin [tautan rilis terbaru](https://github.com/irazawa/MangaTranslate/releases/latest). Tombol **Code → Download ZIP**, `git clone`, dan arsip **Source code** menyediakan kode sumber. Untuk langsung menjalankan aplikasi, pilih file dengan nama **Portable** di bagian **Assets**.

![Kanvas MangaTranslate dengan daftar halaman dan panel penyuntingan](docs/images/app_workspace_overview.png)

## Pilih paket

| Unduhan | Isi |
| --- | --- |
| [Portable untuk Windows x64](https://github.com/irazawa/MangaTranslate/releases/download/v15.0.1/MangaTranslate-Portable-15.0.1-win-x64.zip) | Aplikasi, Manga OCR untuk teks Jepang, detektor termasuk RF-DETR, serta Big-LaMa dan MI-GAN untuk membersihkan gambar. |
| [Model tambahan](https://github.com/irazawa/MangaTranslate/releases/download/v15.0.1/MangaTranslate-Models-15.0.1-win-x64.zip) | Pilihan tambahan untuk inpainting dengan LaMa Large, Manga Inpaintor, dan AOT. |
| [SHA256SUMS.txt](https://github.com/irazawa/MangaTranslate/releases/download/v15.0.1/SHA256SUMS.txt) | Nilai SHA-256 untuk memeriksa kedua ZIP. |

Untuk memasang model tambahan, tutup aplikasi dan ekstrak ZIP kedua ke **lokasi yang sama** dengan ZIP pertama. Jika tadi kamu memilih `D:\Komik`, pilih lagi `D:\Komik` dan gabungkan foldernya. Pastikan model masuk ke `MangaTranslate\src\models\inpainting`.

## Terjemahkan halaman pertama

1. **Buka komik.** Pilih **Load Folder** untuk satu chapter atau buka PDF dari menu **File**.
2. **Atur OCR dan terjemahan.** Pilih mesin OCR, bahasa tujuan, dan penerjemah di **OCR** atau **AI Cfg**. Untuk layanan seperti OpenRouter, Gemini, atau OpenAI, masukkan API key sendiri di **Settings**.
3. **Coba satu halaman.** Di tab **Full**, pilih halaman aktif sebagai cakupan, periksa model pembersih, lalu jalankan **Full-Page Translate**. Jika hasilnya cocok, lanjutkan ke halaman terpilih atau seluruh proyek.
4. **Periksa hasilnya.** Buka **Proofread / QC Chapter** untuk meninjau area bertanda **[QC]**. Periksa nama karakter, dialog yang terlewat, dan teks yang melewati balon. Gunakan **Typeset** untuk mengatur ukuran, orientasi, serta posisi teks.
5. **Simpan pekerjaan.** Tekan `Ctrl + S` untuk menyimpan proyek `.manga_proj`. Gunakan `Ctrl + Shift + S` untuk mengekspor gambar PNG, JPG, atau WebP. Untuk satu chapter, pilih ekspor PDF atau CBZ dari menu **File**.

![Contoh satu halaman dari gambar asli, setelah teks dibersihkan, hingga terjemahan Indonesia](docs/images/comparison_3steps.jpg)

### Koreksi manual

| Tujuan | Cara cepat |
| --- | --- |
| Terjemahkan satu balon | Tekan `9`, lalu klik bagian dalam balon. |
| Baca teks yang lolos dari deteksi | Tekan `3`, lalu tarik kotak di sekitar teks. |
| Bersihkan sisa tulisan atau efek suara | Tekan `0` untuk memakai **Inpaint Brush**. |
| Atur ulang kotak teks | Tekan `1`, lalu geser atau ubah ukuran kotak. |
| Seragamkan nama di beberapa halaman | Tekan `Ctrl + H` untuk mencari dan mengganti teks. |

<details>
<summary>Lihat contoh halaman sebelum dan sesudah diterjemahkan</summary>

| Asli | Hasil terjemahan |
| :---: | :---: |
| ![Halaman asli berbahasa Inggris](docs/images/before_022.jpg) | ![Halaman dengan teks bahasa Indonesia](docs/images/after_022.jpg) |

</details>

## Model lokal dan layanan online

- **Pemrosesan lokal.** Rust mempercepat geometri, pembuatan mask, dan pengolahan gambar. Di **Performance**, kamu bisa mencoba DirectML untuk model yang mendukungnya. Paket ini menggunakan PyTorch versi CPU. CUDA tidak dibundel.
- **Terjemahan.** Manga OCR membaca teks Jepang. Untuk menerjemahkannya, pilih penyedia online atau sambungkan ke server Ollama dengan model yang sudah kamu siapkan. Ollama dan aplikasi Tesseract perlu dipasang terpisah jika digunakan.
- **Privasi dan biaya.** Layanan online dapat menerima teks atau potongan gambar. Pemeriksaan OCR tambahan dan percobaan ulang bisa memakai saldo API. Uji satu halaman sebelum menjalankan satu chapter.

## Pertanyaan umum

**Kenapa muncul permintaan instalasi Python atau venv?**

Pastikan kamu membuka EXE dari ZIP **Portable** yang sudah diekstrak lengkap. Periksa apakah `runtime\pythonw.exe` dan `runtime\python311._pth` ada di dalam folder aplikasi.

**Bagaimana cara memperbarui aplikasi?**

Simpan proyek dan gambar sumber, lalu ekstrak versi baru ke folder terpisah. Buka proyek dari versi baru dan periksa hasilnya sebelum menghapus versi lama. Simpan `settings.json` dan `.secret.key` secara pribadi. Untuk berbagi aplikasi, gunakan tautan rilis.

**Menemukan masalah?**

[Buka laporan di GitHub Issues](https://github.com/irazawa/MangaTranslate/issues) dengan versi aplikasi, versi Windows, langkah untuk mengulang masalah, dan tangkapan layar yang sudah disamarkan. Jangan sertakan API key atau file pengaturan.
