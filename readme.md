# Deteksi Plat Nomor Kendaraan dengan YOLO

Proyek ini menggunakan model [Ultralytics YOLO](https://docs.ultralytics.com/) untuk mendeteksi plat nomor kendaraan pada gambar atau video. Model yang telah dilatih tersedia sebagai `plat.pt`, dan repository ini juga menyertakan skrip Python untuk memuat model.

## Fitur

- Deteksi plat nomor kendaraan menggunakan model YOLO
- Dapat dijalankan pada Windows, Linux, atau macOS
- Mendukung inferensi pada gambar, video, dan webcam
- Model siap pakai disertakan dalam repository

## Performa Model

| Metrik | Nilai |
|---|---:|
| mAP50 | 73,7% |
| mAP50-95 | 61,0% |
| Precision | 77,3% |
| Recall | 62,7% |

## Persyaratan

- Python 3.9 atau lebih baru
- Webcam, jika ingin mendeteksi video secara langsung
- Koneksi internet untuk mengunduh dependency

## Instalasi

### 1. Clone repository

```bash
git clone https://github.com/oxvorus/Heimdall.git
cd Heimdall
```

### 2. Buat dan aktifkan virtual environment

**Windows (PowerShell):**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Linux atau macOS:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Pasang dependency

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## Penggunaan

### Membuka webcam

Jalankan perintah berikut dari folder repository:

```bash
python -c "from ultralytics import YOLO; YOLO('plat.pt').predict(source=0, show=True)"
```

Tekan `Q` pada jendela video untuk menghentikan deteksi.

### Mendeteksi satu gambar

```bash
python -c "from ultralytics import YOLO; YOLO('plat.pt').predict(source='nama-gambar.jpg', save=True, show=True)"
```

Ganti `nama-gambar.jpg` dengan path lengkap atau relatif ke gambar yang ingin diproses.

### Mendeteksi video

```bash
python -c "from ultralytics import YOLO; YOLO('plat.pt').predict(source='nama-video.mp4', save=True, show=True)"
```

Hasil deteksi akan disimpan oleh Ultralytics di folder `runs/detect/predict`.

### Memuat model menggunakan skrip

Jalankan:

```bash
python deteksi_plat.py
```

Skrip saat ini memuat model `plat.pt`. Gunakan contoh perintah inferensi di atas untuk memulai deteksi pada sumber gambar, video, atau webcam.

## Struktur Repository

```text
.
├── deteksi_plat.py       # Skrip untuk memuat model YOLO
├── plat.pt               # Bobot model hasil pelatihan
├── requirements.txt      # Dependency Python
└── readme.md             # Dokumentasi proyek
```

## Penyelesaian Masalah

### Kamera tidak terbuka

- Pastikan webcam tidak digunakan aplikasi lain.
- Coba ganti sumber webcam dari `0` menjadi `1` jika komputer memiliki beberapa kamera.
- Pastikan izin kamera untuk terminal atau aplikasi Python sudah aktif.

### Module tidak ditemukan

Aktifkan virtual environment, lalu pasang ulang dependency:

```bash
python -m pip install -r requirements.txt
```

### Hasil deteksi kurang akurat

- Gunakan gambar dengan pencahayaan cukup dan resolusi yang baik.
- Pastikan plat nomor terlihat jelas dan tidak terlalu miring.
- Gunakan area objek yang lebih besar agar model dapat mendeteksi dengan lebih stabil.
