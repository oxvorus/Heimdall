import * as ort from 'onnxruntime-web/wasm'
import { createWorker, PSM } from 'tesseract.js'
import wasmUrl from 'onnxruntime-web/ort-wasm-simd-threaded.wasm?url'

const MODEL_URL = `${import.meta.env.BASE_URL}models/plat.onnx`
const RAPIDOCR_MODEL_URL = `${import.meta.env.BASE_URL}models/rapidocr-rec.onnx`
const RAPIDOCR_CHARSET_URL = `${import.meta.env.BASE_URL}models/rapidocr-characters.json`
const TESSERACT_URL = `${import.meta.env.BASE_URL}tesseract/`
const TESSDATA_URL = `${import.meta.env.BASE_URL}tessdata/`
const INPUT_SIZE = 640

type Detection = { box: [number, number, number, number]; confidence: number }
type RapidOcrResources = { session: ort.InferenceSession; characters: string[] }
type DecodedCharacter = { probabilities: Record<string, number> }

let sessionPromise: Promise<ort.InferenceSession> | undefined
let rapidOcrResourcesPromise: Promise<RapidOcrResources> | undefined
let ocrWorkerPromise: ReturnType<typeof createWorker> | undefined

function getSession(): Promise<ort.InferenceSession> {
  if (!sessionPromise) {
    ort.env.wasm.numThreads = 1
    ort.env.wasm.wasmPaths = { wasm: wasmUrl }
    sessionPromise = fetch(MODEL_URL)
      .then(async (response) => {
        if (!response.ok) throw new Error(`Model browser tidak ditemukan (${MODEL_URL}).`)
        return response.arrayBuffer()
      })
      .then((model) => ort.InferenceSession.create(model, { executionProviders: ['wasm'] }))
      .catch((error: unknown) => {
        sessionPromise = undefined
        throw error
      })
  }
  return sessionPromise
}

function getRapidOcrResources(): Promise<RapidOcrResources> {
  if (!rapidOcrResourcesPromise) {
    rapidOcrResourcesPromise = getSession()
      .then(async () => {
        const [modelResponse, charsetResponse] = await Promise.all([
          fetch(RAPIDOCR_MODEL_URL),
          fetch(RAPIDOCR_CHARSET_URL),
        ])
        if (!modelResponse.ok) throw new Error(`Model OCR browser tidak ditemukan (${RAPIDOCR_MODEL_URL}).`)
        if (!charsetResponse.ok) throw new Error(`Charset OCR browser tidak ditemukan (${RAPIDOCR_CHARSET_URL}).`)
        const [model, rawCharacters] = await Promise.all([
          modelResponse.arrayBuffer(),
          charsetResponse.json() as Promise<unknown>,
        ])
        if (!Array.isArray(rawCharacters) || !rawCharacters.every((character) => typeof character === 'string')) {
          throw new Error('Charset model OCR browser tidak valid.')
        }
        const session = await ort.InferenceSession.create(model, { executionProviders: ['wasm'] })
        return { session, characters: rawCharacters }
      })
      .catch((error: unknown) => {
        rapidOcrResourcesPromise = undefined
        throw error
      })
  }
  return rapidOcrResourcesPromise
}

function getOcrWorker(): ReturnType<typeof createWorker> {
  if (!ocrWorkerPromise) {
    ocrWorkerPromise = createWorker('eng', 1, {
      workerPath: `${TESSERACT_URL}worker.min.js`,
      corePath: TESSERACT_URL,
      langPath: TESSDATA_URL,
      workerBlobURL: false,
      gzip: true,
    }).catch((error: unknown) => {
      ocrWorkerPromise = undefined
      throw error
    })
  }
  return ocrWorkerPromise
}

export async function checkBrowserModel(): Promise<void> {
  await Promise.all([getSession(), getRapidOcrResources()])
}

function prepareInput(image: HTMLImageElement): {
  tensor: ort.Tensor
  scale: number
  offsetX: number
  offsetY: number
} {
  const scale = Math.min(INPUT_SIZE / image.naturalWidth, INPUT_SIZE / image.naturalHeight)
  const width = Math.round(image.naturalWidth * scale)
  const height = Math.round(image.naturalHeight * scale)
  const offsetX = Math.floor((INPUT_SIZE - width) / 2)
  const offsetY = Math.floor((INPUT_SIZE - height) / 2)
  const canvas = document.createElement('canvas')
  canvas.width = INPUT_SIZE
  canvas.height = INPUT_SIZE
  const context = canvas.getContext('2d', { willReadFrequently: true })
  if (!context) throw new Error('Browser tidak dapat menyiapkan gambar untuk model.')
  context.fillStyle = 'rgb(114,114,114)'
  context.fillRect(0, 0, INPUT_SIZE, INPUT_SIZE)
  context.drawImage(image, offsetX, offsetY, width, height)
  const pixels = context.getImageData(0, 0, INPUT_SIZE, INPUT_SIZE).data
  const planeSize = INPUT_SIZE * INPUT_SIZE
  const data = new Float32Array(planeSize * 3)
  for (let pixel = 0; pixel < planeSize; pixel += 1) {
    data[pixel] = pixels[pixel * 4] / 255
    data[planeSize + pixel] = pixels[pixel * 4 + 1] / 255
    data[planeSize * 2 + pixel] = pixels[pixel * 4 + 2] / 255
  }
  return { tensor: new ort.Tensor('float32', data, [1, 3, INPUT_SIZE, INPUT_SIZE]), scale, offsetX, offsetY }
}

function findDetection(output: ort.Tensor, scale: number, offsetX: number, offsetY: number, image: HTMLImageElement): Detection | undefined {
  const dims = output.dims
  if (dims.length !== 3) throw new Error(`Format output model tidak didukung: [${dims.join(', ')}].`)
  const data = output.data as Float32Array
  const rowsFirst = dims[2] === 6
  const columns = rowsFirst ? dims[2] : dims[1]
  const rows = rowsFirst ? dims[1] : dims[2]
  if (columns < 6) throw new Error(`Output model tidak memiliki koordinat deteksi yang diharapkan: [${dims.join(', ')}].`)

  let best: Detection | undefined
  for (let row = 0; row < rows; row += 1) {
    const value = (column: number) => data[rowsFirst ? row * columns + column : column * rows + row]
    const confidence = value(4)
    if (!Number.isFinite(confidence) || confidence < 0.2) continue
    const x1 = Math.max(0, Math.min(image.naturalWidth, (value(0) - offsetX) / scale))
    const y1 = Math.max(0, Math.min(image.naturalHeight, (value(1) - offsetY) / scale))
    const x2 = Math.max(0, Math.min(image.naturalWidth, (value(2) - offsetX) / scale))
    const y2 = Math.max(0, Math.min(image.naturalHeight, (value(3) - offsetY) / scale))
    if (x2 <= x1 || y2 <= y1) continue
    if (!best || confidence > best.confidence) best = { box: [x1, y1, x2, y2], confidence }
  }
  return best
}

function makePlateCrop(image: HTMLImageElement, box?: Detection['box']): HTMLCanvasElement {
  const canvas = document.createElement('canvas')
  const context = canvas.getContext('2d')
  if (!context) throw new Error('Browser tidak dapat menyiapkan gambar untuk OCR.')
  if (box) {
    const [x1, y1, x2, y2] = box
    const padX = Math.round((x2 - x1) * 0.08)
    const padY = Math.round((y2 - y1) * 0.12)
    const left = Math.max(0, Math.floor(x1 - padX))
    const top = Math.max(0, Math.floor(y1 - padY))
    const right = Math.min(image.naturalWidth, Math.ceil(x2 + padX))
    const bottom = Math.min(image.naturalHeight, Math.ceil(y2 + padY))
    canvas.width = right - left
    canvas.height = bottom - top
    context.drawImage(image, left, top, canvas.width, canvas.height, 0, 0, canvas.width, canvas.height)
  } else {
    canvas.width = image.naturalWidth
    canvas.height = image.naturalHeight
    context.drawImage(image, 0, 0)
  }
  return canvas
}

function makeFallbackPlateCrops(image: HTMLImageElement): HTMLCanvasElement[] {
  const cropHeight = Math.min(image.naturalHeight, Math.max(48, Math.round(image.naturalWidth / 3.5)))
  const makeCrops = (width: number, height: number, left: number): HTMLCanvasElement[] => {
    const lastTop = image.naturalHeight - height
    const step = Math.max(1, Math.floor(height / 2))
    const positions = new Set<number>([0, Math.floor(lastTop / 2), lastTop])
    for (let top = 0; top <= lastTop; top += step) positions.add(top)
    return [...positions].map((top) => {
      const canvas = document.createElement('canvas')
      canvas.width = width
      canvas.height = height
      const context = canvas.getContext('2d')
      if (!context) throw new Error('Browser tidak dapat menyiapkan area fallback OCR.')
      context.drawImage(image, left, top, width, height, 0, 0, canvas.width, canvas.height)
      return canvas
    })
  }

  const crops = cropHeight === image.naturalHeight
    ? [makePlateCrop(image)]
    : makeCrops(image.naturalWidth, cropHeight, 0)
  const narrowWidth = Math.round(image.naturalWidth * 0.9)
  if (narrowWidth < image.naturalWidth) {
    const narrowHeight = Math.min(image.naturalHeight, Math.max(48, Math.round(narrowWidth / 4)))
    crops.push(...makeCrops(
      narrowWidth,
      narrowHeight,
      Math.round((image.naturalWidth - narrowWidth) / 2),
    ))
  }
  return crops
}

function makeRapidOcrCrop(image: HTMLImageElement, box: Detection['box']): HTMLCanvasElement {
  const [x1, y1, x2, y2] = box
  const left = Math.max(0, Math.floor(x1))
  const top = Math.max(0, Math.floor(y1))
  const right = Math.min(image.naturalWidth, Math.ceil(x2))
  const bottom = Math.min(image.naturalHeight, Math.ceil(y2))
  const canvas = document.createElement('canvas')
  canvas.width = right - left
  canvas.height = bottom - top
  const context = canvas.getContext('2d')
  if (!context) throw new Error('Browser tidak dapat memotong area deteksi OCR.')
  context.drawImage(image, left, top, canvas.width, canvas.height, 0, 0, canvas.width, canvas.height)
  return canvas
}

function extractPlate(
  text: string,
  characterScores?: DecodedCharacter[],
): { plate: string; corrections: number; confidenceFactor: number } {
  const compact = text.toUpperCase().replace(/[^A-Z0-9]/g, '')
  const groupBoundaries = new Set<number>()
  let textPosition = 0
  for (const character of text.toUpperCase()) {
    if (/[A-Z0-9]/.test(character)) textPosition += 1
    else if (/\s/.test(character) && textPosition > 0 && textPosition < compact.length) {
      groupBoundaries.add(textPosition)
    }
  }
  const digitToLetter: Record<string, string> = { '0': 'O', '1': 'I', '2': 'Z', '5': 'S', '6': 'G', '8': 'B' }
  const letterToDigit: Record<string, string> = { O: '0', Q: '0', I: '1', L: '1', Z: '2', S: '5', B: '8', G: '6' }
  const candidates: {
    plate: string
    corrections: number
    prefixCorrections: number
    confidenceFactor: number
    boundaryScore: number
    start: number
  }[] = []

  for (let start = 0; start < compact.length; start += 1) {
    for (let prefixLength = 1; prefixLength <= 2; prefixLength += 1) {
      for (let numberLength = 1; numberLength <= 4; numberLength += 1) {
        for (let suffixLength = 1; suffixLength <= 3; suffixLength += 1) {
          const end = start + prefixLength + numberLength + suffixLength
          if (end > compact.length) continue
          const prefixText = compact.slice(start, start + prefixLength)
          const numberText = compact.slice(start + prefixLength, start + prefixLength + numberLength)
          const suffixText = compact.slice(start + prefixLength + numberLength, end)
          let prefixCorrections = 0
          let corrections = 0
          let confidenceFactor = 1
          let prefix = ''
          let number = ''
          let suffix = ''
          let valid = true

          for (const character of prefixText) {
            if (/[A-Z]/.test(character)) prefix += character
            else if (digitToLetter[character]) {
              prefix += digitToLetter[character]
              prefixCorrections += 1
              corrections += 1
              confidenceFactor *= 0.82
            } else {
              valid = false
              break
            }
          }
          if (!valid) continue

          for (const character of numberText) {
            if (/\d/.test(character)) number += character
            else if (letterToDigit[character]) {
              number += letterToDigit[character]
              corrections += 1
              confidenceFactor *= 0.82
            } else {
              valid = false
              break
            }
          }
          if (!valid) continue

          for (const character of suffixText) {
            if (/[A-Z]/.test(character)) suffix += character
            else if (digitToLetter[character]) {
              let letter = digitToLetter[character]
              let correctionConfidence = 0.82
              if (character === '8') {
                const scores = characterScores?.[start + prefixLength + numberLength + suffix.length]?.probabilities
                const o = scores?.O ?? 0
                const q = scores?.Q ?? 0
                const b = scores?.B ?? 0
                // In the letter-only suffix, use OCR alternatives instead of always turning 8 into B.
                if (o >= 0.04 && o > b * 2 && o >= q * 0.4) letter = 'O'
                else if (q >= 0.08 && q > b * 3 && q > o * 2) letter = 'Q'
                const rawProbability = scores?.['8'] ?? 0
                const selectedProbability = scores?.[letter] ?? 0
                if (rawProbability > 0 && selectedProbability > 0) {
                  correctionConfidence = Math.min(
                    correctionConfidence,
                    Math.sqrt(selectedProbability / rawProbability),
                  )
                }
              }
              suffix += letter
              corrections += 1
              confidenceFactor *= correctionConfidence
            } else {
              valid = false
              break
            }
          }
          if (!valid) continue

          const expectedBoundaries = [
            start + prefixLength,
            start + prefixLength + numberLength,
          ]
          const boundaryMatches = expectedBoundaries.filter((boundary) => groupBoundaries.has(boundary)).length
          const internalBoundaries = [...groupBoundaries].filter((boundary) => boundary > start && boundary < end).length
          candidates.push({
            plate: `${prefix}${number}${suffix}`,
            corrections,
            prefixCorrections,
            confidenceFactor,
            boundaryScore: boundaryMatches - (internalBoundaries - boundaryMatches),
            start,
          })
        }
      }
    }
  }

  candidates.sort((a, b) =>
    (groupBoundaries.size ? b.boundaryScore - a.boundaryScore : 0) ||
    a.corrections - b.corrections ||
    a.prefixCorrections - b.prefixCorrections ||
    a.start - b.start ||
    b.plate.length - a.plate.length,
  )
  const best = candidates[0]
  return best
    ? { plate: best.plate, corrections: best.corrections, confidenceFactor: best.confidenceFactor }
    : { plate: '', corrections: 0, confidenceFactor: 1 }
}

function prepareRapidOcrInput(image: HTMLCanvasElement): ort.Tensor {
  const height = 48
  const ratio = image.width / image.height
  const width = Math.max(320, Math.ceil(height * ratio))
  const resizedWidth = Math.min(width, Math.ceil(height * ratio))
  const resized = document.createElement('canvas')
  resized.width = resizedWidth
  resized.height = height
  const context = resized.getContext('2d', { willReadFrequently: true })
  if (!context) throw new Error('Browser tidak dapat menyiapkan gambar untuk RapidOCR.')
  context.imageSmoothingEnabled = true
  context.imageSmoothingQuality = 'high'
  context.drawImage(image, 0, 0, resizedWidth, height)
  const pixels = context.getImageData(0, 0, resizedWidth, height).data
  const planeSize = height * width
  const data = new Float32Array(planeSize * 3)
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < resizedWidth; x += 1) {
      const pixel = y * width + x
      const source = (y * resizedWidth + x) * 4
      data[pixel] = pixels[source + 2] / 127.5 - 1
      data[planeSize + pixel] = pixels[source + 1] / 127.5 - 1
      data[planeSize * 2 + pixel] = pixels[source] / 127.5 - 1
    }
  }
  return new ort.Tensor('float32', data, [1, 3, height, width])
}

function decodeRapidOcrOutput(
  output: ort.Tensor,
  characters: string[],
): { text: string; confidence: number; characters: DecodedCharacter[] } {
  const [batchSize, timeSteps, classCount] = output.dims
  if (batchSize !== 1 || classCount !== characters.length + 2) {
    throw new Error(`Format output RapidOCR tidak didukung: [${output.dims.join(', ')}].`)
  }
  const outputData = output.data
  if (!(outputData instanceof Float32Array)) throw new Error('Tipe output RapidOCR tidak didukung.')
  let text = ''
  let previous = -1
  let confidenceTotal = 0
  let characterCount = 0
  const decodedCharacters: DecodedCharacter[] = []
  const collectProbabilities = (offset: number): Record<string, number> => {
    const probabilities: Record<string, number> = {}
    for (let index = 1; index < classCount - 1; index += 1) {
      const label = characters[index - 1].toUpperCase()
      if (/^[A-Z0-9]$/.test(label)) {
        probabilities[label] = Math.max(probabilities[label] ?? 0, outputData[offset + index])
      }
    }
    return probabilities
  }
  for (let step = 0; step < timeSteps; step += 1) {
    let bestIndex = 0
    let bestProbability = -Infinity
    const offset = step * classCount
    for (let character = 0; character < classCount; character += 1) {
      const probability = outputData[offset + character]
      if (probability > bestProbability) {
        bestIndex = character
        bestProbability = probability
      }
    }
    if (bestIndex !== 0 && bestIndex !== previous) {
      const character = bestIndex === characters.length + 1 ? ' ' : characters[bestIndex - 1]
      text += character
      const normalizedCharacter = character.toUpperCase()
      if (/^[A-Z0-9]$/.test(normalizedCharacter)) {
        decodedCharacters.push({ probabilities: collectProbabilities(offset) })
      }
      confidenceTotal += bestProbability
      characterCount += 1
    } else if (bestIndex !== 0 && bestIndex !== characters.length + 1 && decodedCharacters.length) {
      const currentProbabilities = collectProbabilities(offset)
      const previousProbabilities = decodedCharacters[decodedCharacters.length - 1].probabilities
      for (const [label, probability] of Object.entries(currentProbabilities)) {
        previousProbabilities[label] = Math.max(previousProbabilities[label] ?? 0, probability)
      }
    }
    previous = bestIndex
  }
  return {
    text,
    confidence: characterCount ? confidenceTotal / characterCount : 0,
    characters: decodedCharacters,
  }
}

async function recognizeWithRapidOcr(image: HTMLCanvasElement): Promise<{ plate: string; confidence: number }> {
  const { session, characters } = await getRapidOcrResources()
  const input = prepareRapidOcrInput(image)
  let output: ort.Tensor | undefined
  try {
    const results = await session.run({ [session.inputNames[0]]: input })
    output = results[session.outputNames[0]]
  } finally {
    input.dispose()
  }
  if (!output) throw new Error('RapidOCR tidak menghasilkan output pengenalan.')
  try {
    const result = decodeRapidOcrOutput(output, characters)
    const parsed = extractPlate(result.text, result.characters)
    return {
      plate: parsed.plate,
      confidence: result.confidence * parsed.confidenceFactor,
    }
  } finally {
    output.dispose()
  }
}

function makePlateTextCrop(image: HTMLImageElement, box: Detection['box']): HTMLCanvasElement {
  const [x1, y1, x2, y2] = box
  const width = x2 - x1
  const height = y2 - y1
  const left = Math.max(0, Math.floor(x1 + width * 0.04))
  const top = Math.max(0, Math.floor(y1 + height * 0.12))
  const right = Math.min(image.naturalWidth, Math.ceil(x2 - width * 0.04))
  const bottom = Math.min(image.naturalHeight, Math.ceil(y1 + height * 0.72))
  const canvas = document.createElement('canvas')
  canvas.width = right - left
  canvas.height = bottom - top
  const context = canvas.getContext('2d')
  if (!context) throw new Error('Browser tidak dapat memotong area teks plat.')
  context.drawImage(image, left, top, canvas.width, canvas.height, 0, 0, canvas.width, canvas.height)
  return canvas
}

function makeRotatedOcrCrops(image: HTMLCanvasElement): HTMLCanvasElement[] {
  const rotate = (degrees: number): HTMLCanvasElement => {
    const radians = (degrees * Math.PI) / 180
    const width = Math.ceil(Math.abs(image.width * Math.cos(radians)) + Math.abs(image.height * Math.sin(radians)))
    const height = Math.ceil(Math.abs(image.width * Math.sin(radians)) + Math.abs(image.height * Math.cos(radians)))
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const context = canvas.getContext('2d')
    if (!context) throw new Error('Browser tidak dapat meluruskan area plat.')
    context.fillStyle = 'white'
    context.fillRect(0, 0, width, height)
    context.translate(width / 2, height / 2)
    context.rotate(radians)
    context.drawImage(image, -image.width / 2, -image.height / 2)
    return canvas
  }
  return [2, 3, 4, 5, 6, 7].map(rotate)
}

async function readPlate(
  worker: Awaited<ReturnType<typeof createWorker>>,
  image: HTMLCanvasElement,
  pageSegmentationMode: PSM,
  useWhitelist = true,
): Promise<{ plate: string; confidence: number }> {
  await worker.setParameters({
    tessedit_char_whitelist: useWhitelist ? 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789' : '',
    tessedit_pageseg_mode: pageSegmentationMode,
  })
  const { data } = await worker.recognize(image)
  const parsed = extractPlate(data.text)
  return {
    plate: parsed.plate,
    confidence: Math.max(0, Math.min(1, data.confidence / 100)) * parsed.confidenceFactor,
  }
}

export async function recognizePlate(file: File): Promise<{
  plate: string
  confidence: number
  modelUsed: boolean
  detectionFound: boolean
}> {
  const image = new Image()
  image.src = URL.createObjectURL(file)
  try {
    await image.decode()
    const session = await getSession()
    const input = prepareInput(image)
    let output: ort.Tensor | undefined
    try {
      const results = await session.run({ [session.inputNames[0]]: input.tensor })
      output = results[session.outputNames[0]]
    } finally {
      input.tensor.dispose()
    }
    if (!output) throw new Error('Model tidak menghasilkan output deteksi.')
    let detection: Detection | undefined
    try {
      detection = findDetection(output, input.scale, input.offsetX, input.offsetY, image)
    } finally {
      output.dispose()
    }
    let rapidResult = { plate: '', confidence: 0 }
    const trustedDetection = Boolean(detection && detection.confidence >= 0.5)
    let detectionConfirmed = false
    if (detection) {
      rapidResult = await recognizeWithRapidOcr(makeRapidOcrCrop(image, detection.box))
      detectionConfirmed = trustedDetection && Boolean(rapidResult.plate && rapidResult.confidence >= 0.5)
    }
    if (!rapidResult.plate || rapidResult.confidence < 0.5) {
      const votes = new Map<string, { count: number; confidence: number }>()
      for (const crop of makeFallbackPlateCrops(image)) {
        const candidate = await recognizeWithRapidOcr(crop)
        if (!candidate.plate) continue
        const existing = votes.get(candidate.plate) ?? { count: 0, confidence: 0 }
        votes.set(candidate.plate, {
          count: existing.count + 1,
          confidence: Math.max(existing.confidence, candidate.confidence),
        })
      }
      const entries = [...votes]
      // Overlapping crops can disagree on one glyph while still reading the same plate.
      const support = (plate: string): number => entries.reduce((total, [other, vote]) => {
        if (plate.length !== other.length) return total
        let differences = 0
        for (let index = 0; index < plate.length; index += 1) {
          if (plate[index] !== other[index]) differences += 1
        }
        return total + (differences <= 1 ? vote.count : 0)
      }, 0)
      const winner = entries.sort((a, b) =>
        support(b[0]) - support(a[0]) || b[1].confidence - a[1].confidence,
      )[0]
      if (winner && winner[1].confidence > rapidResult.confidence) {
        rapidResult = { plate: winner[0], confidence: winner[1].confidence }
        detectionConfirmed = false
      }
    }
    if (rapidResult.plate && rapidResult.confidence >= 0.5) {
      return { ...rapidResult, modelUsed: true, detectionFound: detectionConfirmed }
    }
    const crop = makePlateCrop(image, detection?.box)
    const worker = await getOcrWorker()
    let result = await readPlate(worker, crop, detection ? PSM.SINGLE_LINE : PSM.AUTO)
    let resultDetectionFound = trustedDetection && Boolean(result.plate)
    if (!result.plate && detection) {
      const textCrop = makePlateTextCrop(image, detection.box)
      result = await readPlate(worker, textCrop, PSM.SINGLE_LINE)
      resultDetectionFound = trustedDetection && Boolean(result.plate)
      if (!result.plate) {
        const votes = new Map<string, { count: number; confidence: number }>()
        const attempts = makeRotatedOcrCrops(textCrop).flatMap((variant) =>
          [PSM.SINGLE_LINE, PSM.SINGLE_WORD, PSM.RAW_LINE].flatMap((mode) => [
            { image: variant, mode, useWhitelist: true },
            { image: variant, mode, useWhitelist: false },
          ]),
        )
        for (const attempt of attempts) {
          const candidate = await readPlate(worker, attempt.image, attempt.mode, attempt.useWhitelist)
          if (!candidate.plate) continue
          const existing = votes.get(candidate.plate) ?? { count: 0, confidence: 0 }
          votes.set(candidate.plate, {
            count: existing.count + 1,
            confidence: Math.max(existing.confidence, candidate.confidence),
          })
        }
        const winner = [...votes].sort((a, b) =>
          b[1].count - a[1].count || b[1].confidence - a[1].confidence,
        )[0]
        if (winner) {
          result = { plate: winner[0], confidence: winner[1].confidence }
          resultDetectionFound = trustedDetection
        }
      }
      if (!result.plate) {
        result = await readPlate(worker, makePlateCrop(image), PSM.AUTO)
        resultDetectionFound = false
      }
    }
    if (rapidResult.plate && rapidResult.confidence > result.confidence) {
      result = rapidResult
      resultDetectionFound = detectionConfirmed
    }
    return {
      plate: result.plate,
      confidence: result.plate ? result.confidence : 0,
      modelUsed: true,
      detectionFound: resultDetectionFound,
    }
  } finally {
    URL.revokeObjectURL(image.src)
  }
}
