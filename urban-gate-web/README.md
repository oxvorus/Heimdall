# UrbanGate Web — MVP UAS

Dashboard prototipe akses gerbang kendaraan berbasis deteksi plat. Frontend memakai React + Vite. YOLO dan RapidOCR berjalan langsung di browser melalui ONNX Runtime Web, dengan Tesseract.js sebagai OCR cadangan; aplikasi web ini tidak membutuhkan backend atau HTTP API. Gerbang hanya simulasi.

## Menjalankan di Windows

```powershell
cd frontend
npm install
npm run dev
```

Buka http://localhost:3000. Biarkan terminal Vite tetap berjalan. Untuk Live Scan, pilih **Mulai webcam**, izinkan akses kamera, lalu ambil gambar atau unggah foto.

Model browser tersedia sebagai aset lokal di `frontend/public/models/`, termasuk model pengenalan teks RapidOCR PP-OCRv4. Runtime WebAssembly, data Tesseract, dan font fallback juga berjalan lokal; setelah dependency terpasang dan server aplikasi dijalankan, pemrosesan OCR tidak memerlukan internet atau API eksternal.

Parser menerapkan pola plat Indonesia: 1-2 huruf kode wilayah, 1-4 angka, lalu 1-3 huruf seri. Spasi yang terbaca membantu menentukan batas kelompok; huruf hanya dipakai pada kelompok huruf dan angka pada kelompok angka, dengan skor alternatif OCR untuk karakter ambigu. Hasil ditampilkan dengan spasi antarkelompok, sementara data tetap disimpan tanpa spasi agar pencocokan konsisten. Upload dan webcam menggunakan jalur pengenalan yang sama; jika deteksi plat luput, OCR mencoba pemindaian horizontal multiukuran dan hasilnya tetap memerlukan pemeriksaan petugas.

## Data lokal

- Daftar kendaraan, pengaturan, log akses, dan gambar disimpan di IndexedDB pada browser/perangkat ini.
- Tiga kendaraan demo dimasukkan saat pertama kali dibuka. Data tidak dibagikan antar-browser atau antar-perangkat.
- Menghapus data situs di browser akan menghapus seluruh data UrbanGate lokal.
- `plat.pt` adalah model deteksi plat, bukan OCR. Aset `plat.onnx` adalah konversi untuk browser; RapidOCR membaca karakter plat setelah deteksi dan Tesseract.js menjadi cadangan.
- Model pengenalan teks RapidOCR PP-OCRv4 didistribusikan di bawah Apache License 2.0; lihat `frontend/public/models/LICENSE-2.0.txt` dan `frontend/public/models/NOTICE.txt`.
- Semua keputusan gerbang hanya memperbarui indikator simulasi web dan tidak mengendalikan perangkat fisik.

Folder `backend/` berisi backend FastAPI versi sebelumnya dan tidak perlu dijalankan untuk frontend browser-only ini.

> Gunakan hanya data yang diizinkan. Demo lokal ini belum memiliki autentikasi, retensi otomatis, atau hardening keamanan untuk penggunaan produksi.
