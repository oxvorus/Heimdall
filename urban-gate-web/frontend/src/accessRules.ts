import type { Vehicle } from './localData'

export type AccessDecision = { decision: 'BUKA' | 'TOLAK' | 'TINJAU'; reason: string }

const confusionMap: Record<string, string> = {
  O: '0', '0': 'O', I: '1', '1': 'I', Z: '2', '2': 'Z', S: '5', '5': 'S',
  B: '8', '8': 'B', G: '6', '6': 'G', Q: 'O', '3': 'B',
}

export function findVehicle(
  plate: string,
  confidence: number,
  vehicles: Vehicle[],
  threshold: number,
): { vehicle?: Vehicle; fuzzy: boolean } {
  const exact = vehicles.filter((vehicle) => vehicle.plate === plate)
  if (exact.length === 1) return { vehicle: exact[0], fuzzy: false }
  if (confidence < Math.max(threshold, 0.85)) return { fuzzy: false }

  const candidates = vehicles.filter((vehicle) => {
    if (vehicle.plate.length !== plate.length) return false
    const differences = [...plate].flatMap((character, index) =>
      character === vehicle.plate[index] ? [] : [[character, vehicle.plate[index]]],
    )
    return differences.length === 1 && confusionMap[differences[0][0]] === differences[0][1]
  })
  return candidates.length === 1 ? { vehicle: candidates[0], fuzzy: true } : { fuzzy: false }
}

export function evaluateAccess(
  plate: string,
  confidence: number,
  vehicle: Vehicle | undefined,
  fuzzy: boolean,
  detectionFound: boolean,
  threshold: number,
): AccessDecision {
  if (!plate) return { decision: 'TINJAU', reason: 'Plat tidak terbaca; perlu pemeriksaan petugas' }
  if (vehicle && !vehicle.active) return { decision: 'TOLAK', reason: 'Kendaraan terdaftar tetapi berstatus nonaktif' }
  if (!vehicle) return { decision: 'TINJAU', reason: 'Plat belum terdaftar; verifikasi petugas diperlukan' }
  if (confidence < threshold) return { decision: 'TINJAU', reason: 'Keyakinan OCR di bawah ambang' }
  if (fuzzy) return { decision: 'BUKA', reason: 'OCR dikoreksi otomatis melalui kecocokan unik pada daftar kendaraan' }
  return {
    decision: 'BUKA',
    reason: detectionFound
      ? 'Plat aktif terdaftar dan cocok; akses diizinkan otomatis'
      : 'Plat aktif cocok melalui OCR cadangan; akses diizinkan otomatis',
  }
}
