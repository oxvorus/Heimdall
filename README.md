# Gerbang Warga

Aplikasi lokal untuk membaca plat langsung dari webcam laptop, mencocokkan plat dengan data penghuni, dan memberi tahu penjaga lewat Telegram jika plat tidak terdaftar. Status buka/tutup di dashboard adalah **simulasi**: aplikasi ini tidak mengendalikan relay, controller, palang, atau perangkat gerbang fisik.

## Kebutuhan

- Python 3.10 atau lebih baru
- Tesseract OCR untuk pengenalan gambar
- Webcam internal laptop atau webcam USB yang terhubung ke laptop
- Bot Telegram (opsional, tetapi diperlukan untuk mengirim notifikasi)

## Menjalankan di Windows

1. Pasang Tesseract OCR untuk Windows. Pastikan `tesseract.exe` tersedia di `PATH`, atau atur `TESSERACT_CMD` di `.env`.
2. Buat virtual environment dan pasang dependensi:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

3. Salin `.env.example` menjadi `.env`. Isi `TELEGRAM_BOT_TOKEN` dan `TELEGRAM_CHAT_ID` bila ingin notifikasi; jangan bagikan file `.env`.
4. Pastikan webcam laptop tersambung dan tidak sedang dipakai aplikasi lain.
5. Jalankan aplikasi:

   ```powershell
   python app.py
   ```

6. Buka `http://127.0.0.1:5000`, masukkan data penghuni, lalu pilih **Mulai pemantauan**. Aplikasi memakai kamera default laptop (device index 0). Gunakan **Uji pemeriksaan manual** untuk memeriksa alur tanpa kamera.

## Perilaku

- Plat yang cocok dengan daftar penghuni ditandai sebagai terdaftar dan status gerbang simulasi berubah menjadi terbuka.
- Plat yang tidak terdaftar dicatat, muncul di antrian verifikasi dashboard, dan dikirim ke Telegram. Penjaga dapat menandai setuju/tolak; persetujuan hanya mengubah status simulasi dan tidak menggerakkan gerbang fisik.
- Dashboard menampilkan preview webcam laptop, status pemantauan/OCR, ringkasan pemeriksaan 24 jam, data penghuni, dan 20 pemeriksaan terbaru.
- Deteksi plat yang sama diabaikan selama 30 detik agar kamera tidak membuat catatan/notifikasi berulang.
- Data penghuni dan riwayat disimpan di `data/gerbang.db`.
- Gambar webcam hanya digunakan untuk OCR dan preview kamera; prototype ini tidak menyimpan foto kejadian.

## Dataset plat nomor

Folder `datasets/indonesian-license-plate/` berisi dataset plat nomor Indonesia versi 3 yang diekspor dari Roboflow:

- **561 gambar** beranotasi: 393 train, 84 validasi, dan 84 test.
- Format anotasi **YOLOv8**, satu kelas `number-plate`.
- Lisensi dataset: **CC BY 4.0**. Cantumkan atribusi Roboflow dan pemilik dataset saat mendistribusikan atau menggunakan dataset.
- Sumber: [Roboflow Universe — plat-nomor](https://universe.roboflow.com/saya-tidak-suka-comvis/plat-nomor-bpqge).

Dataset ini hanya memberikan bounding box lokasi plat, bukan transkripsi teks plat. Aplikasi saat ini tetap menggunakan Tesseract OCR dan **belum memakai dataset untuk melatih model**. Data dapat digunakan terpisah untuk eksperimen deteksi objek; periksa ketentuan lisensi dan izin penggunaan gambar sebelum distribusi atau pemakaian lebih lanjut.

## Catatan

Pengenalan plat bergantung pada pencahayaan, jarak, sudut kamera, dan kualitas gambar. Atur kamera agar plat terlihat jelas. Jika webcam tidak terbuka, pastikan kamera tidak dipakai aplikasi lain dan izin kamera Windows aktif. Server hanya bind ke `127.0.0.1`; jangan mengekspos dashboard atau preview kamera ke internet. Sebelum mengambil gambar kendaraan atau plat di lokasi kampus/properti, dapatkan izin pengelola sesuai prasyarat PRD. Uji hasil OCR menggunakan data dummy atau gambar yang penggunaannya diizinkan. Hasil OCR prototype ini belum layak menjadi satu-satunya dasar keputusan akses.
