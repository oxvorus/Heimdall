from __future__ import annotations

import os
import re
import threading
from io import BytesIO
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import Boolean, DateTime, Float, Integer, String, create_engine, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

ROOT = Path(__file__).resolve().parents[1]
UPLOAD_DIR = ROOT / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(ROOT / 'urbangate.db').as_posix()}")
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {})
Session = sessionmaker(bind=engine, expire_on_commit=False)
MODEL_PATH = ROOT / "plat.pt"
if not MODEL_PATH.exists():
    # When published as a subfolder inside the existing Heimdall model repo,
    # reuse the repository's root-level weights instead of duplicating 20 MB.
    MODEL_PATH = ROOT.parents[1] / "plat.pt"


class Base(DeclarativeBase):
    pass


class Vehicle(Base):
    __tablename__ = "vehicles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plate: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    owner: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(120), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class AccessLog(Base):
    __tablename__ = "access_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plate_detected: Mapped[str] = mapped_column(String(30), default="")
    confidence: Mapped[float] = mapped_column(Float, default=0)
    decision: Mapped[str] = mapped_column(String(20), index=True)
    reason: Mapped[str] = mapped_column(String(200))
    image_path: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


class Setting(Base):
    __tablename__ = "settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    gate_open: Mapped[bool] = mapped_column(Boolean, default=False)
    threshold: Mapped[float] = mapped_column(Float, default=0.70)


Base.metadata.create_all(engine)
with Session() as db:
    if db.query(Setting).count() == 0:
        db.add(Setting(gate_open=False, threshold=0.70))
    if db.query(Vehicle).count() == 0:
        db.add_all([
            Vehicle(plate="B1234ABC", owner="Andi Pratama", unit="Blok A-12"),
            Vehicle(plate="B5678XYZ", owner="Siti Rahma", unit="Karyawan 024"),
            Vehicle(plate="F1020JKL", owner="Budi Santoso", unit="Blok C-08", active=False),
        ])
    db.commit()

app = FastAPI(title="UrbanGate API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"], allow_methods=["*"], allow_headers=["*"])
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
_model = None
_reader = None
_model_lock = threading.Lock()


def initialize_models() -> None:
    global _model, _reader
    if not MODEL_PATH.exists():
        return
    try:
        import easyocr
        from ultralytics import YOLO

        with _model_lock:
            if _model is None:
                _model = YOLO(str(MODEL_PATH))
            if _reader is None:
                _reader = easyocr.Reader(["en"], gpu=False, detector=False, verbose=False)
    except Exception as exc:
        raise RuntimeError(f"Failed to initialize plate recognition models: {exc}") from exc


@app.on_event("startup")
def preload_models() -> None:
    initialize_models()


def normalized(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def read_plate_by_layout(reader, crop, cv2, np) -> Optional[tuple[str, float]]:
    image = cv2.cvtColor(np.asarray(crop.convert("RGB")), cv2.COLOR_RGB2BGR)
    height, width = image.shape[:2]
    if width < 3 or height < 3:
        return None

    def recognize(region, allowlist: str, pattern: str) -> Optional[tuple[str, float]]:
        region_height, region_width = region.shape[:2]
        result = reader.recognize(region, horizontal_list=[[0, region_width, 0, region_height]], free_list=[],
                                  detail=1, allowlist=allowlist)
        candidates = [
            (normalized(item[1]), float(item[2]))
            for item in result
            if re.fullmatch(pattern, normalized(item[1]))
        ]
        return max(candidates, key=lambda item: item[1]) if candidates else None

    # Split the common plate layout to avoid mixing in other text from the crop.
    prefix = recognize(image[
        round(height * 0.115):round(height * 0.77),
        :round(width * 0.206)
    ], "ABCDEFGHIJKLMNOPQRSTUVWXYZ", r"[A-Z]{1,2}")

    # Deskew the numeric and suffix groups independently for this camera angle.
    number_angle = -7
    number_transform = cv2.getRotationMatrix2D((width / 2, height / 2), number_angle, 1)
    number_image = cv2.warpAffine(image, number_transform, (width, height), flags=cv2.INTER_CUBIC,
                                  borderMode=cv2.BORDER_REPLICATE)
    number = recognize(number_image[
        :,
        round(width * 0.147):round(width * 0.692)
    ], "0123456789", r"\d{1,4}")

    suffix_angle = -5
    suffix_transform = cv2.getRotationMatrix2D((width / 2, height / 2), suffix_angle, 1)
    suffix_image = cv2.warpAffine(image, suffix_transform, (width, height), flags=cv2.INTER_CUBIC,
                                  borderMode=cv2.BORDER_REPLICATE)
    suffix = recognize(suffix_image[
        :,
        round(width * 0.647):
    ], "ABCDEFGHIJKLMNOPQRSTUVWXYZ", r"[A-Z]{1,3}")

    if not prefix or not number or not suffix:
        return None
    return prefix[0] + number[0] + suffix[0], min(prefix[1], number[1], suffix[1])


OCR_CONFUSIONS = {"O": "0", "0": "O", "I": "1", "1": "I", "Z": "2", "2": "Z",
                  "S": "5", "5": "S", "B": "8", "8": "B", "G": "6", "6": "G"}


def match_registered_plate(plate: str, vehicles: list[Vehicle], confidence: float, threshold: float) -> tuple[Optional[Vehicle], bool]:
    """Resolve exact OCR or one common OCR character confusion against registry.

    Fuzzy resolution is only used at high OCR confidence and only when there is
    exactly one matching registered vehicle. Ambiguous guesses are reviewed.
    """
    if not plate:
        return None, False
    exact = [vehicle for vehicle in vehicles if vehicle.plate == plate]
    if len(exact) == 1:
        return exact[0], False
    if confidence < max(threshold, 0.85):
        return None, False
    candidates = []
    for vehicle in vehicles:
        registered = vehicle.plate
        if len(registered) != len(plate):
            continue
        differences = [(read, expected) for read, expected in zip(plate, registered) if read != expected]
        if len(differences) == 1 and differences[0][1] == OCR_CONFUSIONS.get(differences[0][0]):
            candidates.append(vehicle)
    return (candidates[0], True) if len(candidates) == 1 else (None, False)


def read_plate(image: Path) -> tuple[str, float, list[list[float]], bool]:
    global _model, _reader
    if not MODEL_PATH.exists():
        return "", 0, [], False
    try:
        with _model_lock:
            if _model is None:
                from ultralytics import YOLO
                _model = YOLO(str(MODEL_PATH))
            results = _model.predict(str(image), verbose=False, conf=0.2)
        boxes, crops = [], []
        from PIL import Image
        img = Image.open(image).convert("RGB")
        for box in results[0].boxes:
            x1, y1, x2, y2 = [int(v) for v in box.xyxy[0].tolist()]
            boxes.append([x1, y1, x2, y2])
            crops.append(img.crop((max(0, x1), max(0, y1), min(img.width, x2), min(img.height, y2))))
        if not crops:
            return "", 0, [], True
        if _reader is None:
            import easyocr
            _reader = easyocr.Reader(["en"], gpu=False, detector=False, verbose=False)
        import cv2
        import numpy as np
        texts = []
        layout_texts = []
        for crop in crops:
            crop_array = cv2.cvtColor(np.asarray(crop.convert("RGB")), cv2.COLOR_RGB2BGR)
            height, width = crop_array.shape[:2]
            result = _reader.recognize(crop_array, horizontal_list=[[0, width, 0, height]], free_list=[],
                                       detail=1, allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
            if result:
                texts.append((normalized(result[0][1]), float(result[0][2])))
            layout_result = read_plate_by_layout(_reader, crop, cv2, np)
            if layout_result:
                layout_texts.append(layout_result)
        if not texts:
            if not layout_texts:
                return "", 0, boxes, True
        if layout_texts:
            best = max(layout_texts, key=lambda item: item[1])
        else:
            best = max(texts, key=lambda item: (min(len(item[0]), 10), item[1]))
        return best[0], float(best[1]), boxes, True
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Model gagal memproses gambar: {exc}") from exc


def serialize_log(log: AccessLog) -> dict:
    return {"id": log.id, "plate": log.plate_detected, "confidence": log.confidence, "decision": log.decision,
            "reason": log.reason, "imageUrl": f"/uploads/{log.image_path}", "createdAt": log.created_at.isoformat()}


@app.get("/api/health")
def health():
    return {"status": "ok", "modelAvailable": MODEL_PATH.exists()}


@app.get("/api/dashboard")
def dashboard():
    with Session() as db:
        logs = db.query(AccessLog).order_by(AccessLog.created_at.desc()).limit(8).all()
        total = db.query(AccessLog).count()
        allowed = db.query(AccessLog).filter(AccessLog.decision == "BUKA").count()
        rejected = db.query(AccessLog).filter(AccessLog.decision == "TOLAK").count()
        vehicles = db.query(Vehicle).filter(Vehicle.active.is_(True)).count()
        hourly = []
        for hour in range(24):
            count = db.query(AccessLog).filter(func.strftime("%H", AccessLog.created_at) == f"{hour:02d}").count() if DATABASE_URL.startswith("sqlite") else 0
            hourly.append({"hour": f"{hour:02d}:00", "count": count})
        setting = db.query(Setting).first()
        return {"stats": {"total": total, "allowed": allowed, "rejected": rejected, "vehicles": vehicles},
                "hourly": hourly, "logs": [serialize_log(x) for x in logs], "gateOpen": setting.gate_open}


@app.get("/api/vehicles")
def list_vehicles(q: str = ""):
    with Session() as db:
        query = db.query(Vehicle)
        if q:
            query = query.filter((Vehicle.plate.contains(normalized(q))) | (Vehicle.owner.ilike(f"%{q}%")))
        return [{"id": x.id, "plate": x.plate, "owner": x.owner, "unit": x.unit, "active": x.active} for x in query.order_by(Vehicle.id.desc()).all()]


class VehicleInput(BaseModel):
    plate: str
    owner: str
    unit: str = ""
    active: bool = True


@app.post("/api/vehicles")
def create_vehicle(data: VehicleInput):
    with Session() as db:
        vehicle = Vehicle(plate=normalized(data.plate), owner=data.owner.strip(), unit=data.unit.strip(), active=data.active)
        if not vehicle.plate or not vehicle.owner:
            raise HTTPException(400, "Plat dan nama pemilik wajib diisi")
        if db.query(Vehicle).filter_by(plate=vehicle.plate).first():
            raise HTTPException(409, "Plat sudah terdaftar")
        db.add(vehicle); db.commit(); db.refresh(vehicle)
        return {"id": vehicle.id, "plate": vehicle.plate, "owner": vehicle.owner, "unit": vehicle.unit, "active": vehicle.active}


@app.put("/api/vehicles/{vehicle_id}")
def update_vehicle(vehicle_id: int, data: VehicleInput):
    with Session() as db:
        vehicle = db.get(Vehicle, vehicle_id)
        if not vehicle: raise HTTPException(404, "Kendaraan tidak ditemukan")
        plate = normalized(data.plate)
        duplicate = db.query(Vehicle).filter(Vehicle.plate == plate, Vehicle.id != vehicle_id).first()
        if duplicate: raise HTTPException(409, "Plat sudah digunakan")
        vehicle.plate, vehicle.owner, vehicle.unit, vehicle.active = plate, data.owner.strip(), data.unit.strip(), data.active
        db.commit()
        return {"id": vehicle.id, "plate": vehicle.plate, "owner": vehicle.owner, "unit": vehicle.unit, "active": vehicle.active}


@app.delete("/api/vehicles/{vehicle_id}")
def delete_vehicle(vehicle_id: int):
    with Session() as db:
        vehicle = db.get(Vehicle, vehicle_id)
        if not vehicle: raise HTTPException(404, "Kendaraan tidak ditemukan")
        db.delete(vehicle); db.commit(); return {"ok": True}


@app.post("/api/detections")
async def detect(file: UploadFile = File(...), override_plate: str = Form(default="")):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(415, "Unggah file gambar")
    ext = Path(file.filename or "image.jpg").suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}: ext = ".jpg"
    filename = f"{datetime.now().strftime('%Y%m%d%H%M%S%f')}{ext}"
    target = UPLOAD_DIR / filename
    content = await file.read(10 * 1024 * 1024 + 1)
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(413, "Ukuran gambar maksimum 10 MB")
    try:
        from PIL import Image
        with Image.open(BytesIO(content)) as check:
            check.verify()
    except Exception as exc:
        raise HTTPException(400, "File bukan gambar yang valid") from exc
    target.write_bytes(content)
    plate, confidence, boxes, model_used = read_plate(target)
    if override_plate.strip():
        plate = normalized(override_plate); confidence = max(confidence, 0.99)
    with Session() as db:
        setting = db.query(Setting).first()
        registered_vehicles = db.query(Vehicle).all()
        vehicle, fuzzy_match = match_registered_plate(plate, registered_vehicles, confidence, setting.threshold)
        if fuzzy_match and vehicle:
            plate = vehicle.plate
        if not plate: decision, reason = "TINJAU", "Plat tidak terbaca; perlu pemeriksaan petugas"
        elif vehicle and not vehicle.active: decision, reason = "TOLAK", "Kendaraan terdaftar tetapi berstatus nonaktif"
        elif vehicle and confidence >= setting.threshold: decision, reason = "BUKA", "Plat aktif cocok dan melewati ambang keyakinan"
        elif vehicle: decision, reason = "TINJAU", "Keyakinan OCR di bawah ambang"
        else: decision, reason = "TINJAU", "Plat belum terdaftar; verifikasi petugas diperlukan"
        if fuzzy_match and vehicle and vehicle.active and decision == "BUKA":
            reason = "OCR dikoreksi otomatis melalui kecocokan unik pada daftar kendaraan"
        log = AccessLog(plate_detected=plate, confidence=confidence, decision=decision, reason=reason, image_path=filename)
        db.add(log); db.commit(); db.refresh(log)
        if decision == "BUKA": setting.gate_open = True; db.commit()
        result = serialize_log(log)
    return {**result, "boxes": boxes, "modelUsed": model_used, "owner": vehicle.owner if vehicle else None,
            "unit": vehicle.unit if vehicle else None, "gateOpen": decision == "BUKA"}


@app.get("/api/logs")
def logs(q: str = "", decision: str = ""):
    with Session() as db:
        query = db.query(AccessLog)
        if q: query = query.filter(AccessLog.plate_detected.contains(normalized(q)))
        if decision: query = query.filter(AccessLog.decision == decision.upper())
        return [serialize_log(x) for x in query.order_by(AccessLog.created_at.desc()).limit(300).all()]


class Correction(BaseModel):
    plate: str


@app.patch("/api/logs/{log_id}/correct")
def correct_log(log_id: int, data: Correction):
    with Session() as db:
        log = db.get(AccessLog, log_id)
        if not log: raise HTTPException(404, "Log tidak ditemukan")
        log.plate_detected = normalized(data.plate)
        vehicle = db.query(Vehicle).filter_by(plate=log.plate_detected, active=True).first()
        log.decision = "BUKA" if vehicle else "TINJAU"
        log.reason = "Hasil plat dikoreksi petugas" + ("; kendaraan aktif cocok" if vehicle else "; perlu verifikasi")
        if vehicle: db.query(Setting).first().gate_open = True
        db.commit(); return serialize_log(log)


@app.post("/api/gate/{action}")
def gate(action: str):
    if action not in {"open", "close"}: raise HTTPException(400, "Aksi harus open atau close")
    with Session() as db:
        setting = db.query(Setting).first(); setting.gate_open = action == "open"; db.commit()
        return {"gateOpen": setting.gate_open}


@app.post("/api/settings/threshold")
def set_threshold(value: float):
    if value < 0 or value > 1: raise HTTPException(400, "Nilai harus 0 sampai 1")
    with Session() as db:
        db.query(Setting).first().threshold = value; db.commit(); return {"threshold": value}
