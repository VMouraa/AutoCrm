import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, SessionExpiredError } from '../services/api'
import { deleteVehicleImage, getVehicleGallery, reorderVehicleImages, setVehicleCover, uploadVehicleImage } from '../services/vehicleImages'
import type { VehicleGallery } from '../types/api'

export type PendingPhoto = {
  key: string
  name: string
  file: File
  preview: string
  state: 'waiting' | 'sending' | 'processing' | 'failed' | 'cancelled'
  progress?: number | null
  message?: string
  retryable?: boolean
}

export type QueuedPhoto = PendingPhoto | { key: string; name: string; state: 'complete' }

const formatInputs: Record<string, string[]> = {
  JPEG: ['image/jpeg', '.jpg', '.jpeg', '.jpe', '.jfif'],
  PNG: ['image/png', '.png'],
  WEBP: ['image/webp', '.webp'],
}

const revisionConflict = 'A galeria foi alterada por outro acesso. Confira as fotos atualizadas e repita a ação se desejar.'
const uncertainUpload = 'O servidor pode ter concluído o envio. Confira a galeria antes de decidir se deseja tentar novamente.'

function errorCode(error: ApiError) {
  const details = error.details
  if (details && typeof details === 'object' && 'code' in details && typeof details.code === 'string') return details.code
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 403: return 'Você não tem permissão para realizar esta operação.'
      case 404: return 'O veículo ou a fotografia não está mais disponível.'
      case 409: {
        const code = errorCode(error)
        if (code === 'idempotency_mismatch') return 'A tentativa pertence a outro arquivo. Remova-o da fila e selecione o arquivo novamente.'
        if (code === 'upload_pending') return 'O servidor ainda está processando esta tentativa. Aguarde um momento e confira a galeria.'
        return 'A tentativa de envio está em conflito. Confira a galeria antes de tentar novamente.'
      }
      case 410: return 'A fotografia desta tentativa já foi enviada e removida.'
      case 412: return revisionConflict
      case 413: return 'O arquivo ultrapassa o limite de tamanho.'
      case 429: return 'O limite de solicitações foi atingido. Aguarde um momento e tente novamente.'
      case 503: return 'O serviço de imagens está ocupado. Aguarde um momento e tente novamente.'
    }
    if (error.status === 400 && error.details && typeof error.details === 'object') {
      if ('image' in error.details && Array.isArray(error.details.image)) {
        return error.details.image.filter((value): value is string => typeof value === 'string').join(' ')
          || 'O arquivo foi rejeitado pelo serviço de imagens.'
      }
      if ('detail' in error.details && typeof error.details.detail === 'string') return error.details.detail
    }
  }
  return error instanceof Error ? error.message : 'Não foi possível concluir a operação com as fotografias.'
}

function pending(item: QueuedPhoto): item is PendingPhoto {
  return item.state !== 'complete'
}

export function useVehicleGallery(vehicleId: number, isManager: boolean, onChange: () => void) {
  const [gallery, setGallery] = useState<VehicleGallery | null>(null)
  const [loading, setLoading] = useState(true)
  const [readError, setReadError] = useState('')
  const [notice, setNotice] = useState<{ kind: 'error' | 'success'; message: string } | null>(null)
  const [items, setItems] = useState<QueuedPhoto[]>([])
  const [selectionErrors, setSelectionErrors] = useState<string[]>([])
  const [activity, setActivity] = useState<'upload' | 'saving' | null>(null)
  const [canCancel, setCanCancel] = useState(false)
  const active = useRef<AbortController | null>(null)
  const sending = useRef<AbortController | null>(null)
  const previews = useRef(new Set<string>())
  const canManage = Boolean(isManager && gallery?.can_manage)
  const busy = loading || activity !== null
  const canWrite = canManage && !busy && !readError
  const accept = gallery?.limits.input_formats.flatMap(format => formatInputs[format] ?? []) ?? []

  const read = useCallback((signal: AbortSignal) => getVehicleGallery(vehicleId, signal)
    .then(updated => {
      if (signal.aborted) return false
      setGallery(updated)
      return true
    }).catch((error: unknown) => {
      if (!signal.aborted) {
        if (error instanceof ApiError && [403, 404].includes(error.status)) setGallery(null)
        setReadError(errorText(error))
      }
      return false
    }).finally(() => {
      if (!signal.aborted) setLoading(false)
    }), [vehicleId])

  useEffect(() => {
    const controller = new AbortController()
    const urls = previews.current
    active.current = controller
    void read(controller.signal).finally(() => {
      if (!controller.signal.aborted) active.current = null
    })
    return () => {
      active.current?.abort()
      sending.current?.abort()
      for (const url of urls) URL.revokeObjectURL(url)
      urls.clear()
    }
  }, [read])

  async function reload(signal: AbortSignal) {
    setLoading(true)
    setReadError('')
    return read(signal)
  }

  async function retryRead() {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    try {
      if (await reload(controller.signal)) onChange()
    } finally {
      if (!controller.signal.aborted) active.current = null
    }
  }

  function release(url: string) {
    if (previews.current.delete(url)) URL.revokeObjectURL(url)
  }

  function addFiles(files: File[]) {
    if (!gallery || !canWrite || active.current) return
    const available = Math.max(0, gallery.limits.max_images - gallery.count - items.filter(pending).length)
    const additions: PendingPhoto[] = []
    const errors: string[] = []
    for (const file of files) {
      if (additions.length >= available || errors.length >= gallery.limits.max_images) {
        errors.push('A seleção excede o espaço disponível na fila de fotografias.')
        break
      }
      const recognized = accept.some(hint => hint.startsWith('.')
        ? file.name.toLowerCase().endsWith(hint) : file.type === hint)
      if (!file.size || file.size > gallery.limits.max_upload_bytes || (accept.length && !recognized)) {
        errors.push(`${file.name}: selecione um arquivo não vazio dentro dos formatos e do tamanho aceitos.`)
        continue
      }
      const key = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
      const preview = URL.createObjectURL(file)
      previews.current.add(preview)
      additions.push({ state: 'waiting', file, key, name: file.name, preview })
    }
    setSelectionErrors(errors)
    setItems(current => [...current, ...additions])
  }

  function removeFile(item: PendingPhoto) {
    if (active.current) return
    release(item.preview)
    setItems(current => current.filter(record => record.key !== item.key))
  }

  function updateFile(upload: QueuedPhoto) {
    setItems(current => current.map(item => item.key === upload.key ? upload : item))
  }

  async function sendFiles(files: PendingPhoto[]) {
    if (!gallery || !canWrite || active.current || !files.length) return
    const controller = new AbortController()
    active.current = controller
    setActivity('upload')
    setNotice(null)
    let currentGallery = gallery
    let hasCompleted = false
    let mustReload = false
    try {
      for (const file of files) {
        const upload = new AbortController()
        sending.current = upload
        setCanCancel(true)
        updateFile({ ...file, state: 'sending', progress: null, message: undefined })
        try {
          const result = await uploadVehicleImage(currentGallery, file.file, file.key, upload.signal, percent => {
            if (upload.signal.aborted) return
            updateFile({ ...file, state: percent === 100 ? 'processing' : 'sending', progress: percent, message: undefined })
          })
          if (controller.signal.aborted) return
          currentGallery = result
          setGallery(result)
          release(file.preview)
          updateFile({ key: file.key, name: file.name, state: 'complete' })
          hasCompleted = true
          if (upload.signal.aborted || !result.can_manage) break
        } catch (error) {
          if (controller.signal.aborted || error instanceof SessionExpiredError) return
          if (upload.signal.aborted) {
            updateFile({ ...file, state: 'cancelled', message: uncertainUpload })
            mustReload = true
            break
          }
          const apiError = error instanceof ApiError ? error : null
          const status = apiError?.status
          const mismatchedUpload = apiError && errorCode(apiError) === 'idempotency_mismatch'
          updateFile({ ...file, state: 'failed', retryable: !mismatchedUpload && status !== 410,
            message: status ? errorText(error) : `${errorText(error)} ${uncertainUpload}` })
          if (status === 412) setNotice({ kind: 'error', message: revisionConflict })
          if (!status || ([403, 404, 409, 410, 412, 428].includes(status) && !mismatchedUpload) || status >= 500) mustReload = true
          if (mustReload || status === 429) break
        } finally {
          sending.current = null
          if (!controller.signal.aborted) setCanCancel(false)
        }
      }
      const reloaded = mustReload && await reload(controller.signal)
      if (!controller.signal.aborted && (reloaded || hasCompleted)) onChange()
    } finally {
      if (!controller.signal.aborted) {
        active.current = null
        setActivity(null)
      }
    }
  }

  async function mutate(
    action: (current: VehicleGallery, signal: AbortSignal) => Promise<VehicleGallery>,
    message: string,
  ) {
    if (!gallery || !canWrite || active.current) return
    const controller = new AbortController()
    active.current = controller
    setActivity('saving')
    setNotice(null)
    try {
      const next = await action(gallery, controller.signal)
      if (controller.signal.aborted) return
      setGallery(next)
      setNotice({ kind: 'success', message })
      onChange()
    } catch (error) {
      if (controller.signal.aborted || error instanceof SessionExpiredError) return
      setNotice({ kind: 'error', message: errorText(error) })
      if (!(error instanceof ApiError) || [403, 404, 412, 428].includes(error.status) || error.status >= 500) {
        if (await reload(controller.signal)) onChange()
      }
    } finally {
      if (!controller.signal.aborted) {
        active.current = null
        setActivity(null)
      }
    }
  }

  function reorder(id: string, position: number) {
    const ids = gallery?.images.map(image => image.id) ?? []
    const from = ids.indexOf(id)
    if (from < 0 || from === position || position < 0 || position >= ids.length) return
    ids.splice(from, 1)
    ids.splice(position, 0, id)
    void mutate((current, signal) => reorderVehicleImages(current, ids, signal), 'Ordem das fotografias atualizada.')
  }

  return {
    gallery, loading, readError, notice, items, selectionErrors, activity, busy, canManage, canWrite, accept, canCancel,
    addFiles, removeFile, retryRead, reorder,
    cancelUpload: () => sending.current?.abort(),
    sendWaiting: () => sendFiles(items.filter((item): item is PendingPhoto => item.state === 'waiting')),
    retryFile: (item: PendingPhoto) => sendFiles([item]),
    setCover: (id: string) => mutate((current, signal) => setVehicleCover(current, id, signal), 'Capa atualizada.'),
    deletePhoto: (id: string) => mutate((current, signal) => deleteVehicleImage(current, id, signal), 'Fotografia excluída.'),
  }
}
