import { useId } from 'react'
import { Check, Upload } from 'lucide-react'
import type { VehicleGallery } from '../types/api'
import type { PendingPhoto, QueuedPhoto } from './useVehicleGallery'

const stateLabels: Record<QueuedPhoto['state'], string> = {
  waiting: 'Aguardando',
  sending: 'Enviando…',
  processing: 'Processando no servidor…',
  failed: 'Falha no envio',
  cancelled: 'Envio interrompido',
  complete: 'Concluído',
}

const number = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 1 })
const mib = 1024 * 1024

function formatBytes(bytes: number) {
  if (bytes === 0) return '0 B'
  if (bytes < 1024) return `${number.format(bytes)} B`
  if (bytes < mib) return `${number.format(bytes / 1024)} KiB`
  return `${number.format(bytes / mib)} MiB`
}

interface QueueProps {
  gallery: VehicleGallery
  items: QueuedPhoto[]
  errors: string[]
  accept: string[]
  busy: boolean
  canWrite: boolean
  canCancel: boolean
  add: (files: File[]) => void
  remove: (item: PendingPhoto) => void
  send: () => void
  retry: (item: PendingPhoto) => void
  cancel: () => void
}

export function VehicleUploadQueue({ gallery, items, errors, accept, busy, canWrite, canCancel, add, remove, send, retry, cancel }: QueueProps) {
  const label = useId()
  const limit = useId()
  const input = useId()
  const pending = items.filter(item => item.state !== 'complete')
  const currentCapacity = gallery.count + pending.length < gallery.limits.max_images
  const canAdd = canWrite && currentCapacity

  return (
    <section aria-labelledby={label} className="space-y-4 border-t border-slate-200 pt-6">
      <div>
        <h3 id={label} className="font-semibold text-navy">Adicionar fotografias</h3>
        <p id={limit} className="mt-1 text-sm text-slate-600">
          {gallery.limits.input_formats.join(', ')} • até {gallery.limits.max_images} fotografias por veículo • {formatBytes(gallery.limits.max_upload_bytes)} por arquivo.
        </p>
        <p className="mt-1 text-sm text-slate-600">
          Espaço usado pela loja {formatBytes(gallery.usage.used_bytes)} de {formatBytes(gallery.usage.quota_bytes)}.
        </p>
      </div>
      <div role="group" aria-label="Área de seleção de fotografias"
        className="rounded-xl border border-dashed border-slate-300 bg-slate-50 p-4"
        onDragOver={event => { if (event.dataTransfer.types.includes('Files')) event.preventDefault() }}
        onDrop={event => {
          event.preventDefault()
          if (canAdd) add(Array.from(event.dataTransfer.files))
        }}>
        <label htmlFor={input} className="field-label flex items-center gap-2">
          <Upload size={16} aria-hidden="true" />Selecionar fotografias
        </label>
        <input id={input} type="file" multiple accept={accept.join(',')} disabled={!canAdd} aria-describedby={limit}
          className="block w-full min-w-0 text-sm text-slate-600 file:mr-3 file:min-h-11 file:cursor-pointer file:rounded-lg file:border-0 file:bg-blue-50 file:px-3 file:font-semibold file:text-brand disabled:opacity-60"
          onChange={event => { add(Array.from(event.currentTarget.files ?? [])); event.currentTarget.value = '' }} />
        <p className="mt-2 text-sm text-slate-600">
          {currentCapacity ? 'Você também pode arrastar arquivos para esta área.' : 'O limite de fotografias do veículo e da fila foi atingido.'}
        </p>
      </div>
      {errors.length > 0 && <ul role="alert" className="space-y-1 break-words rounded-lg bg-red-50 p-3 text-sm text-red-800">
        {errors.map((error, index) => <li key={index}>{error}</li>)}
      </ul>}
      {items.length > 0 && <>
        <p className="text-sm font-medium text-navy">{pending.length} {pending.length === 1 ? 'arquivo na fila' : 'arquivos na fila'}</p>
        <ul aria-label="Fila de envio" className="space-y-2">
          {items.map(item => (
            <li key={item.key} className="flex min-w-0 flex-wrap items-center gap-3 rounded-lg border border-slate-200 p-3">
              {item.state === 'complete'
                ? <Check aria-hidden="true" size={24} className="mx-3 shrink-0 text-green-700" />
                : <img src={item.preview} alt={`Prévia de ${item.name}`} loading="lazy" decoding="async"
                  className="h-12 w-16 shrink-0 rounded bg-slate-100 object-contain" />}
              <div className="min-w-0 flex-1 text-sm">
                <p className="wrap-anywhere font-medium text-navy">{item.name}</p>
                <div aria-live="polite" aria-atomic="true">
                  <p className={item.state === 'failed' ? 'text-red-800' : 'text-slate-700'}>{stateLabels[item.state]}</p>
                  {item.state !== 'complete' && item.message && <p className="mt-1 wrap-anywhere text-slate-700">{item.message}</p>}
                </div>
                {item.state === 'sending' && <progress aria-label={`Envio de ${item.name}`} max={100} value={item.progress ?? undefined}
                  className="mt-1 h-2 w-full accent-brand" />}
              </div>
              {item.state !== 'complete' && <div className="flex shrink-0 flex-wrap gap-2">
                {((item.state === 'failed' && item.retryable !== false) || item.state === 'cancelled') && <button className="secondary-button min-h-11"
                  type="button" disabled={!canWrite} onClick={() => retry(item)} aria-label={`Tentar novamente ${item.name}`}>Tentar novamente</button>}
                <button className="secondary-button min-h-11" type="button" disabled={busy} onClick={() => remove(item)}
                  aria-label={`Remover ${item.name} da fila`}>Remover</button>
              </div>}
            </li>
          ))}
        </ul>
      </>}
      {(pending.some(item => item.state === 'waiting') || canCancel) && <div className="flex flex-wrap gap-2">
        {pending.some(item => item.state === 'waiting') && <button type="button" className="primary-button min-h-11" disabled={!canWrite}
          onClick={send}>Enviar fotografias</button>}
        {canCancel && <button type="button" className="secondary-button min-h-11" onClick={cancel}>Cancelar envio</button>}
      </div>}
    </section>
  )
}
