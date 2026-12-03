# Gerbang Warga

Aplikasi lokal untuk membaca plat dari kamera HP melalui IP Webcam, mencocokkan plat dengan data penghuni, dan memberi tahu penjaga lewat Telegram jika plat tidak terdaftar. Mengikuti ruang lingkup prototype UrbanGate, perangkat yang diperlukan saat ini hanya **laptop dan HP**. Status buka/tutup di dashboard adalah **simulasi**: aplikasi ini tidak mengendalikan relay, controller, palang, atau perangkat gerbang fisik.

## Kebutuhan

- Python 3.10 atau lebih baru
- Tesseract OCR untuk pengenalan gambar
- Aplikasi IP Webcam di HP dan laptop berada di jaringan lokal yang sama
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
4. Jalankan IP Webcam di HP. Sambungkan HP dan laptop ke jaringan yang sama, lalu lihat alamat server yang tampil di aplikasi, misalnya `http://192.168.1.10:8080`. Masukkan alamat itu di bagian **Alamat IP Webcam** pada dashboard; aplikasi akan menambahkan `/shot.jpg`.
5. Jalankan aplikasi:

   ```powershell
   python app.py
   ```

6. Buka `http://127.0.0.1:5000`, masukkan data penghuni, simpan alamat IP Webcam, lalu pilih **Mulai pemantauan**. Gunakan **Uji pemeriksaan manual** untuk memeriksa alur tanpa kamera.

## Perilaku

- Plat yang cocok dengan daftar penghuni ditandai sebagai terdaftar dan status gerbang simulasi berubah menjadi terbuka.
- Plat yang tidak terdaftar dicatat, muncul di antrian verifikasi dashboard, dan dikirim ke Telegram. Penjaga dapat menandai setuju/tolak; persetujuan hanya mengubah status simulasi dan tidak menggerakkan gerbang fisik.
- Dashboard menampilkan preview snapshot kamera, status pemantauan/OCR, ringkasan pemeriksaan 24 jam, data penghuni, dan 20 pemeriksaan terbaru.
- Deteksi plat yang sama diabaikan selama 30 detik agar kamera tidak membuat catatan/notifikasi berulang.
- Data penghuni dan riwayat disimpan di `data/gerbang.db`.
- Gambar snapshot hanya digunakan untuk OCR dan preview kamera; prototype ini tidak menyimpan foto kejadian.

## Catatan

Pengenalan plat bergantung pada pencahayaan, jarak, sudut kamera, dan kualitas gambar. Atur kamera agar plat terlihat jelas. Server hanya bind ke `127.0.0.1`; jangan mengekspos dashboard atau stream kamera ke internet. Sebelum mengambil gambar kendaraan atau plat di lokasi kampus/properti, dapatkan izin pengelola sesuai prasyarat PRD. Uji hasil OCR menggunakan data dummy atau gambar yang penggunaannya diizinkan. Hasil OCR prototype ini belum layak menjadi satu-satunya dasar keputusan akses.
