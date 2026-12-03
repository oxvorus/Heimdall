import csv
import io
import os
import re
import sqlite3
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, current_app, flash, g, redirect, render_template, request, url_for


ROOT = Path(__file__).resolve().parent
PLATE_PATTERN = re.compile(r"^[A-Z]{1,2}\d{1,4}[A-Z]{0,3}$")
OCR_WHITELIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def normalize_plate(value):
    candidate = re.sub(r"[^A-Z0-9]", "", (value or "").upper())
    return candidate if PLATE_PATTERN.fullmatch(candidate) else None


def recognize_plate(image_bytes, command):
    result = subprocess.run(
        [
            command,
            "stdin",
            "stdout",
            "--psm",
            "11",
            "-c",
            "tessedit_char_whitelist=" + OCR_WHITELIST,
            "tsv",
        ],
        input=image_bytes,
        capture_output=True,
        check=True,
        timeout=15,
    )
    rows = csv.DictReader(io.StringIO(result.stdout.decode("utf-8")), delimiter="\t")
    lines = {}
    for row in rows:
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        key = (row["page_num"], row["block_num"], row["par_num"], row["line_num"])
        lines.setdefault(key, []).append((row["text"], row.get("conf", "-1")))

    candidates = []
    for words in lines.values():
        plate = normalize_plate("".join(word for word, _ in words))
        confidences = [float(conf) for _, conf in words if float(conf) >= 0]
        if plate and confidences:
            candidates.append((sum(confidences) / len(confidences), plate))
    return max(candidates, default=(0, None))[1]


def send_telegram(message):
    token = current_app.config.get("TELEGRAM_BOT_TOKEN")
    chat_id = current_app.config.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return False, "Telegram belum dikonfigurasi."

    url = "https://api.telegram.org/bot{}/sendMessage".format(token)
    body = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            if response.status != 200:
                return False, "Telegram merespons HTTP {}.".format(response.status)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as error:
        return False, "Gagal mengirim Telegram: {}".format(error)
    return True, "Notifikasi Telegram terkirim."


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    database = sqlite3.connect(current_app.config["DATABASE"])
    database.executescript(
        """
        CREATE TABLE IF NOT EXISTS residents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plate TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            unit TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS detections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plate TEXT NOT NULL,
            status TEXT NOT NULL,
            resident_name TEXT,
            message TEXT NOT NULL,
            review_status TEXT NOT NULL DEFAULT 'pending',
            reviewed_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    detection_columns = {
        column[1] for column in database.execute("PRAGMA table_info(detections)")
    }
    if "review_status" not in detection_columns:
        database.execute(
            "ALTER TABLE detections ADD COLUMN review_status TEXT NOT NULL DEFAULT 'pending'"
        )
    if "reviewed_at" not in detection_columns:
        database.execute("ALTER TABLE detections ADD COLUMN reviewed_at TEXT")
    database.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('camera_url', ?)",
        (current_app.config["CAMERA_URL"],),
    )
    database.commit()
    database.close()


def get_setting(key):
    row = get_db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else ""


def process_plate(value):
    plate = normalize_plate(value)
    if not plate:
        return None

    db = get_db()
    recent = db.execute(
        """
        SELECT id FROM detections
        WHERE plate = ? AND created_at >= datetime('now', '-30 seconds')
        ORDER BY id DESC LIMIT 1
        """,
        (plate,),
    ).fetchone()
    if recent:
        return db.execute("SELECT * FROM detections WHERE id = ?", (recent["id"],)).fetchone()

    resident = db.execute(
        "SELECT name, unit FROM residents WHERE plate = ?", (plate,)
    ).fetchone()
    if resident:
        message = "SIMULASI: gerbang akan terbuka untuk {}.".format(resident["name"])
        status = "authorized"
        resident_name = resident["name"]
    else:
        message = "Plat tidak terdaftar; minta penjaga memverifikasi kendaraan."
        status = "unknown"
        resident_name = None
        sent, telegram_message = current_app.config.get(
            "TELEGRAM_SENDER", send_telegram
        )(
            "⚠️ Kendaraan tidak dikenal\nPlat: {}\nWaktu: {}\nMohon verifikasi sebelum membuka gerbang.".format(
                plate, time.strftime("%Y-%m-%d %H:%M:%S")
            )
        )
        message += " " + telegram_message

    cursor = db.execute(
        """
        INSERT INTO detections (plate, status, resident_name, message)
        VALUES (?, ?, ?, ?)
        """,
        (plate, status, resident_name, message),
    )
    db.commit()
    return db.execute(
        "SELECT * FROM detections WHERE id = ?", (cursor.lastrowid,)
    ).fetchone()


class CameraMonitor:
    def __init__(self):
        self.stop_event = threading.Event()
        self.thread = None
        self.error = ""

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, app):
        if self.running:
            return
        self.stop_event.clear()
        self.error = ""
        self.thread = threading.Thread(
            target=self._run, args=(app,), name="camera-monitor", daemon=True
        )
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def _run(self, app):
        with app.app_context():
            while not self.stop_event.is_set():
                camera_url = get_setting("camera_url")
                try:
                    req = urllib.request.Request(
                        camera_url, headers={"User-Agent": "GerbangWarga/1.0"}
                    )
                    with urllib.request.urlopen(req, timeout=5) as response:
                        image_bytes = response.read(8 * 1024 * 1024)
                    plate = recognize_plate(
                        image_bytes, current_app.config["TESSERACT_CMD"]
                    )
                    self.error = ""
                    if plate:
                        process_plate(plate)
                except (
                    urllib.error.HTTPError,
                    urllib.error.URLError,
                    TimeoutError,
                    OSError,
                    subprocess.SubprocessError,
                    UnicodeError,
                ) as error:
                    self.error = str(error)
                self.stop_event.wait(2)


def create_app(test_config=None):
    load_dotenv(ROOT / ".env")
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "local-development-only"),
        DATABASE=str(ROOT / "data" / "gerbang.db"),
        CAMERA_URL=os.environ.get(
            "CAMERA_URL", ""
        ),
        TESSERACT_CMD=os.environ.get("TESSERACT_CMD", "tesseract"),
        TELEGRAM_BOT_TOKEN=os.environ.get("TELEGRAM_BOT_TOKEN"),
        TELEGRAM_CHAT_ID=os.environ.get("TELEGRAM_CHAT_ID"),
    )
    if test_config:
        app.config.update(test_config)

    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    with app.app_context():
        init_db()
    app.teardown_appcontext(close_db)
    app.extensions["camera_monitor"] = CameraMonitor()

    @app.get("/")
    def index():
        db = get_db()
        residents = db.execute(
            "SELECT * FROM residents ORDER BY plate"
        ).fetchall()
        detections = db.execute(
            "SELECT * FROM detections ORDER BY id DESC LIMIT 20"
        ).fetchall()
        recent_count = db.execute(
            "SELECT COUNT(*) AS count FROM detections WHERE created_at >= datetime('now', '-24 hours')"
        ).fetchone()["count"]
        unknown_count = db.execute(
            """
            SELECT COUNT(*) AS count FROM detections
            WHERE status = 'unknown' AND review_status = 'pending'
            """
        ).fetchone()["count"]
        review_queue = db.execute(
            """
            SELECT * FROM detections
            WHERE status = 'unknown' AND review_status = 'pending'
            ORDER BY id DESC LIMIT 10
            """
        ).fetchall()
        monitor = current_app.extensions["camera_monitor"]
        return render_template(
            "index.html",
            residents=residents,
            detections=detections,
            recent_count=recent_count,
            unknown_count=unknown_count,
            review_queue=review_queue,
            latest_detection=detections[0] if detections else None,
            camera_url=get_setting("camera_url"),
            monitor_running=monitor.running,
            monitor_error=monitor.error,
            tesseract_ready=bool(
                shutil.which(current_app.config["TESSERACT_CMD"])
                or Path(current_app.config["TESSERACT_CMD"]).is_file()
            ),
            telegram_ready=bool(
                current_app.config["TELEGRAM_BOT_TOKEN"]
                and current_app.config["TELEGRAM_CHAT_ID"]
            ),
        )

    @app.post("/camera")
    def update_camera():
        camera_url = request.form.get("camera_url", "").strip()
        parsed = urllib.parse.urlparse(camera_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            flash("URL kamera harus berupa alamat HTTP/HTTPS yang valid.", "error")
            return redirect(url_for("index"))
        if parsed.path in ("", "/"):
            camera_url = urllib.parse.urlunparse(parsed._replace(path="/shot.jpg"))
        get_db().execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('camera_url', ?)",
            (camera_url,),
        )
        get_db().commit()
        flash("Alamat kamera disimpan.", "success")
        return redirect(url_for("index"))

    @app.post("/residents")
    def add_resident():
        plate = normalize_plate(request.form.get("plate"))
        name = request.form.get("name", "").strip()
        unit = request.form.get("unit", "").strip()
        if not plate or not name:
            flash("Plat harus valid dan nama penghuni wajib diisi.", "error")
            return redirect(url_for("index"))
        try:
            get_db().execute(
                "INSERT INTO residents (plate, name, unit) VALUES (?, ?, ?)",
                (plate, name, unit),
            )
            get_db().commit()
        except sqlite3.IntegrityError:
            flash("Plat tersebut sudah terdaftar.", "error")
        else:
            flash("Data penghuni ditambahkan.", "success")
        return redirect(url_for("index"))

    @app.post("/residents/<int:resident_id>/delete")
    def delete_resident(resident_id):
        cursor = get_db().execute("DELETE FROM residents WHERE id = ?", (resident_id,))
        get_db().commit()
        flash(
            "Data penghuni dihapus." if cursor.rowcount else "Data penghuni tidak ditemukan.",
            "success" if cursor.rowcount else "error",
        )
        return redirect(url_for("index"))

    @app.post("/simulate")
    def simulate():
        plate = normalize_plate(request.form.get("plate"))
        if not plate:
            flash("Format plat tidak dikenali. Contoh: B 1234 ABC.", "error")
            return redirect(url_for("index"))
        detection = process_plate(plate)
        flash(detection["message"], "success" if detection["status"] == "authorized" else "error")
        return redirect(url_for("index"))

    @app.post("/detections/<int:detection_id>/review")
    def review_detection(detection_id):
        decision = request.form.get("decision")
        if decision not in ("approved", "rejected"):
            flash("Pilihan verifikasi tidak valid.", "error")
            return redirect(url_for("index"))

        db = get_db()
        cursor = db.execute(
            """
            UPDATE detections
            SET review_status = ?, reviewed_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status = 'unknown' AND review_status = 'pending'
            """,
            (decision, detection_id),
        )
        db.commit()
        if not cursor.rowcount:
            flash("Pemeriksaan tidak ditemukan atau sudah diverifikasi.", "error")
        elif decision == "approved":
            flash(
                "Pengunjung disetujui untuk simulasi saja; gerbang fisik tidak dikendalikan.",
                "success",
            )
        else:
            flash("Pengunjung ditolak dan keputusan tercatat.", "success")
        return redirect(url_for("index"))

    @app.post("/monitor/start")
    def start_monitor():
        camera_url = get_setting("camera_url")
        parsed = urllib.parse.urlparse(camera_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            flash("Simpan alamat IP Webcam sebelum memulai pemantauan.", "error")
            return redirect(url_for("index"))
        current_app.extensions["camera_monitor"].start(current_app._get_current_object())
        flash("Pemantauan kamera dimulai.", "success")
        return redirect(url_for("index"))

    @app.post("/monitor/stop")
    def stop_monitor():
        current_app.extensions["camera_monitor"].stop()
        flash("Pemantauan kamera dihentikan.", "success")
        return redirect(url_for("index"))

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)
