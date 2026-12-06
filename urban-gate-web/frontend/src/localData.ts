export type Vehicle = { id: number; plate: string; owner: string; unit: string; active: boolean }
export type Log = {
  id: number
  plate: string
  confidence: number
  decision: string
  reason: string
  createdAt: string
  imageUrl?: string
}
export type AppSettings = { gateOpen: boolean; threshold: number }

type SettingsRecord = AppSettings & { key: string }
type ImageRecord = { id: number; image: Blob }
type LogRecord = Omit<Log, 'imageUrl'>

const DB_NAME = 'urbangate-browser'
const DB_VERSION = 2
let databasePromise: Promise<IDBDatabase> | null = null

function openDatabase(): Promise<IDBDatabase> {
  if (databasePromise === null) {
    databasePromise = new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open(DB_NAME, DB_VERSION)
      request.onupgradeneeded = (event) => {
        const db = request.result
        if (event.oldVersion < 1) {
          db.createObjectStore('vehicles', { keyPath: 'id', autoIncrement: true })
          db.createObjectStore('logs', { keyPath: 'id', autoIncrement: true })
          db.createObjectStore('settings', { keyPath: 'key' })
        }
        if (event.oldVersion < 2) {
          const images = db.createObjectStore('images', { keyPath: 'id' })
          if (event.oldVersion >= 1) {
            const logs = request.transaction!.objectStore('logs')
            const cursorRequest = logs.openCursor()
            cursorRequest.onsuccess = () => {
              const cursor = cursorRequest.result
              if (!cursor) return
              const record = cursor.value as LogRecord & { image?: Blob }
              if (record.image instanceof Blob) {
                images.put({ id: record.id, image: record.image })
                delete record.image
                cursor.update(record)
              }
              cursor.continue()
            }
          }
        }
      }
      request.onsuccess = () => {
        request.result.onversionchange = () => {
          request.result.close()
          databasePromise = null
        }
        resolve(request.result)
      }
      request.onerror = () => reject(request.error ?? new Error('Tidak dapat membuka penyimpanan lokal.'))
    }).catch((error: unknown) => {
      databasePromise = null
      throw error
    })
  }
  return databasePromise
}

function requestResult<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error ?? new Error('Gagal membaca penyimpanan lokal.'))
  })
}

async function ensureSeedData(db: IDBDatabase): Promise<void> {
  const tx = db.transaction(['vehicles', 'settings'], 'readwrite')
  const vehicles = tx.objectStore('vehicles')
  const settings = tx.objectStore('settings')
  const existingVehicles = await requestResult(vehicles.count())
  const existingSettings = await requestResult(settings.get('app'))

  if (existingVehicles === 0) {
    vehicles.add({ plate: 'B1234ABC', owner: 'Andi Pratama', unit: 'Blok A-12', active: true })
    vehicles.add({ plate: 'B5678XYZ', owner: 'Siti Rahma', unit: 'Karyawan 024', active: true })
    vehicles.add({ plate: 'F1020JKL', owner: 'Budi Santoso', unit: 'Blok C-08', active: false })
  }
  if (!existingSettings) settings.put({ key: 'app', gateOpen: false, threshold: 0.7 })

  await new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error ?? new Error('Gagal menyiapkan data demo lokal.'))
    tx.onabort = () => reject(tx.error ?? new Error('Penyiapan data demo lokal dibatalkan.'))
  })
}

export async function loadLocalState(): Promise<{
  vehicles: Vehicle[]
  logs: Log[]
  settings: AppSettings
}> {
  const db = await openDatabase()
  await ensureSeedData(db)
  const tx = db.transaction(['vehicles', 'logs', 'settings'], 'readonly')
  const [vehicles, records, settings] = await Promise.all([
    requestResult(tx.objectStore('vehicles').getAll()) as Promise<Vehicle[]>,
    requestResult(tx.objectStore('logs').getAll()) as Promise<LogRecord[]>,
    requestResult(tx.objectStore('settings').get('app')) as Promise<SettingsRecord | undefined>,
  ])
  return {
    vehicles,
    logs: records.sort((a, b) => b.id - a.id).slice(0, 300),
    settings: { gateOpen: settings?.gateOpen ?? false, threshold: settings?.threshold ?? 0.7 },
  }
}

export async function saveVehicle(vehicle: Omit<Vehicle, 'id'> & { id?: number }): Promise<void> {
  const db = await openDatabase()
  const tx = db.transaction('vehicles', 'readwrite')
  const store = tx.objectStore('vehicles')
  const allVehicles = await requestResult(store.getAll()) as Vehicle[]
  const plate = vehicle.plate.toUpperCase().replace(/[^A-Z0-9]/g, '')
  if (!plate || !vehicle.owner.trim()) throw new Error('Plat dan nama pemilik wajib diisi.')
  if (allVehicles.some((item) => item.plate === plate && item.id !== vehicle.id)) {
    throw new Error('Plat sudah terdaftar.')
  }
  const value = { ...vehicle, plate, owner: vehicle.owner.trim(), unit: vehicle.unit.trim() }
  if (vehicle.id === undefined) {
    const { id: _id, ...newVehicle } = value
    store.add(newVehicle)
  } else {
    store.put(value)
  }
  await new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error ?? new Error('Gagal menyimpan kendaraan.'))
    tx.onabort = () => reject(tx.error ?? new Error('Penyimpanan kendaraan dibatalkan.'))
  })
}

export async function deleteVehicle(id: number): Promise<void> {
  const db = await openDatabase()
  const tx = db.transaction('vehicles', 'readwrite')
  tx.objectStore('vehicles').delete(id)
  await new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error ?? new Error('Gagal menghapus kendaraan.'))
    tx.onabort = () => reject(tx.error ?? new Error('Penghapusan kendaraan dibatalkan.'))
  })
}

export async function saveLog(log: Omit<Log, 'id' | 'imageUrl'>, image: Blob): Promise<Log> {
  const db = await openDatabase()
  const tx = db.transaction(['logs', 'images'], 'readwrite')
  const request = tx.objectStore('logs').add(log)
  let id = 0
  request.onsuccess = () => {
    id = Number(request.result)
    tx.objectStore('images').put({ id, image } as ImageRecord)
  }
  await new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error ?? new Error('Gagal menyimpan hasil scan.'))
    tx.onabort = () => reject(tx.error ?? new Error('Penyimpanan hasil scan dibatalkan.'))
  })
  return { ...log, id }
}

export async function loadLogImage(id: number): Promise<Blob | undefined> {
  const db = await openDatabase()
  const tx = db.transaction('images', 'readonly')
  const record = await requestResult(tx.objectStore('images').get(id)) as ImageRecord | undefined
  return record?.image
}

export async function correctLog(id: number, plate: string, vehicle?: Vehicle): Promise<Log> {
  const db = await openDatabase()
  const tx = db.transaction(['logs', 'settings'], 'readwrite')
  const logs = tx.objectStore('logs')
  const record = await requestResult(logs.get(id)) as LogRecord | undefined
  if (!record) throw new Error('Log tidak ditemukan.')
  const corrected: LogRecord = {
    ...record,
    plate: plate.toUpperCase().replace(/[^A-Z0-9]/g, ''),
    decision: vehicle ? 'BUKA' : 'TINJAU',
    reason: `Hasil plat dikoreksi petugas${vehicle ? '; kendaraan aktif cocok' : '; perlu verifikasi'}`,
  }
  logs.put(corrected)
  if (vehicle) {
    const settings = tx.objectStore('settings')
    const current = await requestResult(settings.get('app')) as SettingsRecord | undefined
    settings.put({ key: 'app', gateOpen: true, threshold: current?.threshold ?? 0.7 })
  }
  await new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error ?? new Error('Gagal memperbarui log.'))
    tx.onabort = () => reject(tx.error ?? new Error('Pembaruan log dibatalkan.'))
  })
  return corrected
}

export async function updateSettings(settings: Partial<AppSettings>): Promise<void> {
  const db = await openDatabase()
  const tx = db.transaction('settings', 'readwrite')
  const store = tx.objectStore('settings')
  const current = await requestResult(store.get('app')) as SettingsRecord | undefined
  store.put({ key: 'app', gateOpen: current?.gateOpen ?? false, threshold: current?.threshold ?? 0.7, ...settings })
  await new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error ?? new Error('Gagal menyimpan pengaturan lokal.'))
    tx.onabort = () => reject(tx.error ?? new Error('Penyimpanan pengaturan dibatalkan.'))
  })
}
