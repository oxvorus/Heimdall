# UrbanGate Web — MVP UAS

Dashboard prototipe akses gerbang kendaraan berbasis deteksi plat. UI memakai React + Vite; API memakai FastAPI + SQLite. YOLO (`plat.pt`) mendeteksi area plat, lalu EasyOCR mencoba membaca karakter. Gerbang bersifat simulasi.

Model dicari berurutan di `backend/plat.pt`, lalu di root repository (untuk checkout Heimdall). Model YOLO hanya mendeteksi bounding box plat; EasyOCR adalah tahap OCR terpisah.

> Repository Heimdall sudah menyertakan `plat.pt` di root. Karena itu web menggunakan bobot yang sama tanpa menyimpan salinan kedua. Pada pemasangan standalone, salin `plat.pt` ke `backend/plat.pt`.

## Menjalankan di Windows

### Backend

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

API docs tersedia di http://localhost:8000/docs. Inferensi CPU pertama kali bisa lama karena model OCR mengunduh berkas bahasanya.

### Frontend

Di terminal lain:

```powershell
cd frontend
npm install
npm run dev
```

Buka http://localhost:3000. URL API dapat dioverride dengan `VITE_API_URL` sebelum menjalankan Vite.

Pada halaman Live Scan, pilih **Mulai webcam**, izinkan akses kamera di browser, lalu pilih **Ambil gambar & scan** untuk mengirim foto ke API. Akses webcam memerlukan localhost atau HTTPS. Pembacaan plat memerlukan file model `plat.pt` di `backend/` atau root repository; tanpa model, foto tetap bisa diunggah tetapi deteksi otomatis tidak tersedia. YOLO dan EasyOCR dimuat saat API mulai agar scan pertama tidak terkena waktu pemuatan model; pemrosesan OCR langsung memakai area plat hasil YOLO tanpa menjalankan detektor teks kedua. Jika area deteksi memuat teks tambahan, OCR juga membaca kode wilayah, angka, dan akhiran secara terpisah; confidence hasil gabungan memakai confidence terendah agar bacaan yang meragukan tetap ditinjau petugas.

## Catatan demo

- Database SQLite dan gambar unggahan dibuat otomatis di `backend/urbangate.db` dan `backend/uploads/`.
- Seed demo: tiga kendaraan contoh. Jangan gunakan data kendaraan nyata tanpa izin.
- `plat.pt` adalah model deteksi, bukan OCR. OCR diproses terpisah oleh EasyOCR.
- Bila model tidak menemukan plat, buka detail scan dan koreksi teks untuk demonstrasi alur verifikasi manusia.
- Keputusan gerbang hanya mengubah indikator simulasi web, tidak mengendalikan perangkat fisik.
- Data demo lokal tidak disiapkan untuk penggunaan produksi: belum ada autentikasi, role-based access, retensi otomatis, atau hardening keamanan.
