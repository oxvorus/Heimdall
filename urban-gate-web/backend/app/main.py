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
        from rapidocr_onnxruntime import RapidOCR
        from ultralytics import YOLO
        import torch

        torch.set_num_threads(2)
        with _model_lock:
            if _model is None:
                _model = YOLO(str(MODEL_PATH))
            if _reader is None:
                _reader = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
    except Exception as exc:
        raise RuntimeError(f"Failed to initialize plate recognition models: {exc}") from exc


@app.on_event("startup")
def preload_models() -> None:
    initialize_models()


def normalized(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


OCR_CONFUSIONS = {"O": "0", "0": "O", "I": "1", "1": "I", "Z": "2", "2": "Z",
                  "S": "5", "5": "S", "B": "8", "8": "B", "G": "6", "6": "G", "Q": "O", "3": "B"}


def _segment_variants(text: str, letters: bool, confidence: float) -> list[tuple[str, int]]:
    allowed = "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if letters else "0123456789"
    variants = [("", 0)]
    for character in text:
        choices = []
        if character in allowed:
            if not (letters and character == "Q" and confidence < 0.7):
                choices.append((character, 0))
        corrected = OCR_CONFUSIONS.get(character)
        if corrected and corrected in allowed and corrected != character:
            choices.append((corrected, 1))
        if not choices:
            return []
        variants = [
            (prefix + choice, edits + correction)
            for prefix, edits in variants
            for choice, correction in choices
            if edits + correction <= 2
        ]
    return variants


def _parse_plate_reading(text: str, confidence: float,
                         prefix_hint: Optional[tuple[str, float]] = None) -> list[tuple[str, float]]:
    text = normalized(text)
    if not text:
        return []

    candidates = {}
    if prefix_hint:
        prefix_text, prefix_confidence = prefix_hint
        prefix_options = _segment_variants(normalized(prefix_text), True, prefix_confidence)
        for prefix, prefix_edits in prefix_options:
            if not 1 <= len(prefix) <= 2:
                continue
            for number_length in range(1, 5):
                suffix_length = len(text) - number_length
                if not 1 <= suffix_length <= 3 or (number_length < 3 and confidence < 0.85):
                    continue
                number_options = _segment_variants(text[:number_length], False, confidence)
                suffix_options = _segment_variants(text[number_length:], True, confidence)
                for number, number_edits in number_options:
                    for suffix, suffix_edits in suffix_options:
                        edits = prefix_edits + number_edits + suffix_edits
                        plate = prefix + number + suffix
                        score = min(confidence, prefix_confidence) * (0.85 ** edits)
                        candidates[plate] = max(candidates.get(plate, 0.0), score)
    elif not text[0].isdigit():
        for prefix_length in range(1, 3):
            for number_length in range(1, 5):
                suffix_length = len(text) - prefix_length - number_length
                if not 1 <= suffix_length <= 3 or (number_length < 3 and confidence < 0.85):
                    continue
                prefix_options = _segment_variants(text[:prefix_length], True, confidence)
                number_options = _segment_variants(text[prefix_length:prefix_length + number_length], False, confidence)
                suffix_options = _segment_variants(text[prefix_length + number_length:], True, confidence)
                for prefix, prefix_edits in prefix_options:
                    for number, number_edits in number_options:
                        for suffix, suffix_edits in suffix_options:
                            edits = prefix_edits + number_edits + suffix_edits
                            plate = prefix + number + suffix
                            score = confidence * (0.85 ** edits)
                            candidates[plate] = max(candidates.get(plate, 0.0), score)
    elif text[0] in "38":
        prefix_lengths = [1]
        if len(text) > 1 and text[1].isalpha():
            prefix_lengths.append(2)
        for prefix_length in prefix_lengths:
            prefix_options = _segment_variants(text[:prefix_length], True, confidence)
            for prefix, prefix_edits in prefix_options:
                remainder = text[prefix_length:]
                for number_length in range(1, 5):
                    suffix_length = len(remainder) - number_length
                    if not 1 <= suffix_length <= 3 or (number_length < 3 and confidence < 0.85):
                        continue
                    number_options = _segment_variants(remainder[:number_length], False, confidence)
                    suffix_options = _segment_variants(remainder[number_length:], True, confidence)
                    for number, number_edits in number_options:
                        for suffix, suffix_edits in suffix_options:
                            edits = prefix_edits + number_edits + suffix_edits
                            plate = prefix + number + suffix
                            score = confidence * (0.85 ** edits)
                            candidates[plate] = max(candidates.get(plate, 0.0), score)
    return list(candidates.items())


def _read_text_rows(
    reader, image
) -> tuple[list[tuple[str, float, list[tuple[float, float, float, float, str, float]]]], bool]:
    detections, _ = reader(image)
    if not detections:
        return [], False
    items = []
    for box, text, confidence in detections:
        text = normalized(text)
        if not text:
            continue
        xs = [float(point[0]) for point in box]
        ys = [float(point[1]) for point in box]
        items.append((min(xs), min(ys), max(xs), max(ys), text, float(confidence)))

    wide_text = [item for item in items if len(item[4]) >= 3]
    vertical = bool(wide_text) and sorted(
        (item[2] - item[0]) / max(1.0, item[3] - item[1]) for item in wide_text
    )[len(wide_text) // 2] < 0.75

    def axis_bounds(item):
        return (item[0], item[2]) if vertical else (item[1], item[3])

    rows = []
    for item in sorted(items, key=lambda value: sum(axis_bounds(value)) / 2):
        item_start, item_end = axis_bounds(item)
        item_extent = item_end - item_start
        row = None
        for candidate in rows:
            starts_ends = [axis_bounds(part) for part in candidate]
            row_start = min(bounds[0] for bounds in starts_ends)
            row_end = max(bounds[1] for bounds in starts_ends)
            center_delta = abs((row_start + row_end - item_start - item_end) / 2)
            if center_delta <= 0.35 * max(row_end - row_start, item_extent):
                row = candidate
                break
        if row is None:
            rows.append([item])
        else:
            row.append(item)

    result = []
    for row in rows:
        row.sort(key=lambda value: value[1] if vertical else value[0])
        result.append(("".join(item[4] for item in row),
                       min(item[5] for item in row), row))
    return result, vertical


def _infer_region_prefix(reader, image, row) -> Optional[tuple[str, float]]:
    numeric_items = [item for item in row if sum(character.isdigit() for character in item[4]) >= 2]
    if not numeric_items:
        return None
    numeric = max(numeric_items, key=lambda item: (sum(character.isdigit() for character in item[4]), item[5]))
    x1, y1, _, y2, _, _ = numeric
    height = max(3.0, y2 - y1)
    image_height = image.shape[0]
    candidates = []

    left = max(0, round(x1 - height * 1.5))
    right = max(0, round(x1 - height * 0.15))
    top = max(0, round(y1 + height * 0.1))
    bottom = min(image_height, round(y2 - height * 0.1))
    if right > left and bottom > top:
        region = image[top:bottom, left:right]
        rows, _ = _read_text_rows(reader, region)
        for text, confidence, _ in rows:
            text = normalized(text)
            if re.fullmatch(r"[A-Z]{1,2}", text):
                candidates.append((text, confidence))
    return max(candidates, key=lambda item: item[1]) if candidates else None


def _plate_candidates_from_view(reader, image) -> tuple[dict[str, float], bool]:
    candidates = {}
    rows, vertical = _read_text_rows(reader, image)
    prefix_inferred = False
    for text, confidence, row in rows:
        readings = _parse_plate_reading(text, confidence)
        if not readings and not vertical and len(text) >= 5 and text[0].isdigit() and not prefix_inferred:
            prefix_inferred = True
            prefix = _infer_region_prefix(reader, image, row)
            if prefix:
                readings = _parse_plate_reading(text, confidence, prefix)
        for plate, score in readings:
            candidates[plate] = max(candidates.get(plate, 0.0), score)
    return candidates, vertical


def _resize_ocr_image(image, cv2, scale: float = 1.0, max_dimension: int = 1280):
    height, width = image.shape[:2]
    target_scale = min(scale, max_dimension / max(height, width))
    if abs(target_scale - 1.0) < 0.001:
        return image
    return cv2.resize(image, None, fx=target_scale, fy=target_scale, interpolation=cv2.INTER_CUBIC)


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
        boxes = []
        from PIL import Image
        import cv2
        import numpy as np
        with Image.open(image) as source:
            img = source.convert("RGB")
            frame = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
            for box in results[0].boxes:
                x1, y1, x2, y2 = [int(v) for v in box.xyxy[0].tolist()]
                boxes.append([x1, y1, x2, y2])
        if _reader is None:
            from rapidocr_onnxruntime import RapidOCR
            _reader = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)

        base_view = _resize_ocr_image(frame, cv2)
        base_candidates, vertical_text = _plate_candidates_from_view(_reader, base_view)
        candidate_views = [base_candidates]
        best_confidence = max((score for view in candidate_views for score in view.values()), default=0.0)
        should_try_rotations = (
            best_confidence < 0.8
            and (vertical_text or not base_candidates or 0.5 <= best_confidence)
        )
        if should_try_rotations:
            for rotation in (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE):
                rotated = cv2.rotate(base_view, rotation)
                rotated_candidates, _ = _plate_candidates_from_view(_reader, rotated)
                candidate_views.append(rotated_candidates)
                best_confidence = max(best_confidence,
                                      max(candidate_views[-1].values(), default=0.0))
                if best_confidence >= 0.9:
                    break

        if not any(candidate_views) and boxes:
            x1, y1, x2, y2 = max(boxes, key=lambda box: (box[2] - box[0]) * (box[3] - box[1]))
            left, top = max(0, x1), max(0, y1)
            right, bottom = min(img.width, x2), min(img.height, y2)
            if right > left and bottom > top:
                pad_x = max(1, round((right - left) * 0.08))
                pad_y = max(1, round((bottom - top) * 0.08))
                crop = frame[max(0, top - pad_y):min(img.height, bottom + pad_y),
                             max(0, left - pad_x):min(img.width, right + pad_x)]
                crop_candidates, _ = _plate_candidates_from_view(
                    _reader, _resize_ocr_image(crop, cv2, scale=2.0))
                candidate_views.append(crop_candidates)

        scores_by_plate = {}
        candidate_order = []
        for view in candidate_views:
            for plate, score in view.items():
                if plate not in scores_by_plate:
                    candidate_order.append(plate)
                    scores_by_plate[plate] = []
                scores_by_plate[plate].append(score)
        if not scores_by_plate:
            return "", 0, boxes, True

        def rank(plate: str) -> tuple[float, float]:
            scores = scores_by_plate[plate]
            confidence = max(scores)
            consensus = confidence + min(0.12, 0.08 * (len(scores) - 1))
            return consensus, confidence

        best_consensus = max(rank(plate)[0] for plate in candidate_order)
        best_plate = next(plate for plate in candidate_order if rank(plate)[0] >= best_consensus - 0.02)
        return best_plate, max(scores_by_plate[best_plate]), boxes, True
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
