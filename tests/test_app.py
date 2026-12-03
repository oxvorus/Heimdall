import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import create_app, get_db, normalize_plate


class GateAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.sent_messages = []
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "DATABASE": str(Path(self.temp_dir.name) / "test.db"),
                "TELEGRAM_BOT_TOKEN": "test-token",
                "TELEGRAM_CHAT_ID": "test-chat",
                "TELEGRAM_SENDER": self.capture_telegram,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def capture_telegram(self, message):
        self.sent_messages.append(message)
        return True, "Notifikasi Telegram terkirim."

    def test_normalize_plate(self):
        self.assertEqual(normalize_plate("b 1234 abc"), "B1234ABC")
        self.assertIsNone(normalize_plate("not-a-plate"))

    def test_dashboard_renders(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"UrbanGate", response.data)
        self.assertIn(b"Prototype tanpa hardware gate", response.data)
        self.assertIn(b"belum terverifikasi", response.data)

    def test_registered_plate_is_simulated_as_open(self):
        self.client.post(
            "/residents",
            data={"plate": "B 1234 ABC", "name": "Sari", "unit": "A-01"},
        )
        response = self.client.post(
            "/simulate", data={"plate": "B1234ABC"}, follow_redirects=True
        )
        self.assertIn(b"SIMULASI: gerbang akan terbuka untuk Sari", response.data)
        self.assertEqual(self.sent_messages, [])

    def test_unknown_plate_is_logged_and_notified(self):
        response = self.client.post(
            "/simulate", data={"plate": "D 9876 XYZ"}, follow_redirects=True
        )
        self.assertIn(b"Plat tidak terdaftar", response.data)
        self.assertEqual(len(self.sent_messages), 1)
        self.assertIn("D9876XYZ", self.sent_messages[0])

    def test_guard_can_approve_unknown_plate_for_simulation_only(self):
        self.client.post("/simulate", data={"plate": "D 9876 XYZ"})
        with self.app.app_context():
            detection_id = get_db().execute(
                "SELECT id FROM detections WHERE plate = 'D9876XYZ'"
            ).fetchone()["id"]

        response = self.client.post(
            "/detections/{}/review".format(detection_id),
            data={"decision": "approved"},
            follow_redirects=True,
        )
        self.assertIn(b"disetujui untuk simulasi saja", response.data)
        self.assertIn(b"TERBUKA", response.data)
        self.assertIn(b"tidak menggerakkan gerbang fisik", response.data)
        self.assertIn(b"Tidak ada plat yang menunggu verifikasi", response.data)

    def test_existing_detection_database_is_migrated(self):
        database_path = Path(self.temp_dir.name) / "legacy.db"
        database = sqlite3.connect(database_path)
        database.execute(
            """
            CREATE TABLE detections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plate TEXT NOT NULL,
                status TEXT NOT NULL,
                resident_name TEXT,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        database.execute(
            "INSERT INTO detections (plate, status, message) VALUES ('D9876XYZ', 'unknown', 'review')"
        )
        database.commit()
        database.close()

        migrated_app = create_app(
            {
                "TESTING": True,
                "DATABASE": str(database_path),
            }
        )
        with migrated_app.app_context():
            detection = get_db().execute(
                "SELECT review_status, reviewed_at FROM detections WHERE plate = 'D9876XYZ'"
            ).fetchone()
            self.assertEqual(detection["review_status"], "pending")
            self.assertIsNone(detection["reviewed_at"])

    def test_invalid_camera_url_is_rejected(self):
        response = self.client.post(
            "/camera", data={"camera_url": "file:///private/photo.jpg"}, follow_redirects=True
        )
        self.assertIn(b"URL kamera harus berupa", response.data)

    def test_camera_base_address_adds_snapshot_path(self):
        response = self.client.post(
            "/camera",
            data={"camera_url": "http://192.168.1.10:8080/"},
            follow_redirects=True,
        )
        self.assertIn(b"Alamat IP Webcam", response.data)
        with self.app.app_context():
            from app import get_setting

            self.assertEqual(
                get_setting("camera_url"), "http://192.168.1.10:8080/shot.jpg"
            )

    def test_monitor_requires_camera_address(self):
        response = self.client.post(
            "/monitor/start", follow_redirects=True
        )
        self.assertIn(b"Simpan alamat IP Webcam sebelum memulai", response.data)
        self.assertFalse(self.app.extensions["camera_monitor"].running)


if __name__ == "__main__":
    unittest.main()
