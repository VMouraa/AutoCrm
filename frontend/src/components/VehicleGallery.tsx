import { useId, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode, RefObject } from 'react'
import { ArrowDown, ArrowUp, GripVertical, Trash2, ZoomIn } from 'lucide-react'
import type { VehicleImage } from '../types/api'
import { VehiclePhoto } from './VehiclePhoto'
import { VehicleUploadQueue } from './VehicleUploadQueue'
import { useVehicleGallery } from './useVehicleGallery'

function GalleryDialog({ title, children, narrow = false, subtitle, closeLabel, busy = false, onClose, fallbackFocus }: {
  title: string
  children: ReactNode
  subtitle?: string
  narrow?: boolean
  closeLabel?: string
  busy?: boolean
  fallbackFocus?: RefObject<HTMLElement | null>
  onClose: () => void
}) {
  const titleId = useId()
  const dialog = useRef<HTMLDialogElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)

  useLayoutEffect(() => {
    const element = dialog.current
    const trigger = document.activeElement
    const parentDialog = trigger?.closest('dialog')
    const fallback = fallbackFocus?.current
    element?.showModal()
    heading.current?.focus()
    return () => {
      element?.close()
      if (trigger instanceof HTMLElement && trigger.isConnected && !trigger.matches(':disabled')) trigger.focus()
      else (parentDialog?.querySelector<HTMLElement>('h2') ?? fallback)?.focus()
    }
  }, [fallbackFocus])

  return (
    <dialog ref={dialog} aria-labelledby={titleId}
      className={`panel m-auto max-h-[92dvh] w-[92vw] overflow-auto overscroll-contain rounded-2xl backdrop:bg-navy/60 ${narrow ? 'max-w-lg' : 'max-w-5xl'}`}
      onCancel={event => {
        event.stopPropagation()
        event.preventDefault()
        if (!busy) onClose()
      }}>
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 p-4 sm:p-6">
        <div className="min-w-0">
          <h2 ref={heading} id={titleId} tabIndex={-1} className="wrap-anywhere text-lg font-semibold text-navy sm:text-xl">{title}</h2>
          {subtitle && <p className="mt-1 text-sm text-slate-600" aria-live="polite">{subtitle}</p>}
        </div>
        {closeLabel && <button type="button" className="secondary-button min-h-11" onClick={onClose} disabled={busy}>{closeLabel}</button>}
      </header>
      <div className="space-y-6 p-4 sm:p-6">{children}</div>
    </dialog>
  )
}

interface GalleryProps {
  vehicleId: number
  name: string
  isManager: boolean
  fallbackFocus?: RefObject<HTMLElement | null>
  onChange: () => void
  onClose: () => void
}

export function VehicleGallery({ vehicleId, name, isManager, onChange, onClose, fallbackFocus }: GalleryProps) {
  const actions = useVehicleGallery(vehicleId, isManager, onChange)
  const { gallery, loading, readError, notice, activity, canManage, canWrite } = actions
  const [viewer, setViewer] = useState<{ image: VehicleImage; index: number } | null>(null)
  const [deleting, setDeleting] = useState<{ image: VehicleImage; index: number } | null>(null)
  const dragging = useRef<string | null>(null)
  const count = gallery?.count

  return (
    <GalleryDialog title={`Fotos de ${name}`} closeLabel="Fechar galeria" onClose={onClose} busy={activity !== null} fallbackFocus={fallbackFocus}
      subtitle={count === undefined ? undefined : `${count} ${count === 1 ? 'fotografia' : 'fotografias'}`}>
      {notice && <p role={notice.kind === 'error' ? 'alert' : 'status'}
        className={`rounded-lg p-3 text-sm ${notice.kind === 'error' ? 'bg-amber-50 text-amber-900' : 'bg-green-50 text-green-900'}`}>{notice.message}</p>}
      {readError && <div className="rounded-lg bg-red-50 p-3 text-sm text-red-800">
        <p role="alert">Não foi possível carregar as fotografias. {readError}</p>
        <button type="button" className="secondary-button mt-3 min-h-11" onClick={() => void actions.retryRead()}
          disabled={actions.busy}>Recarregar galeria</button>
      </div>}
      {loading && <p role="status" className="text-sm text-slate-600">Carregando fotografias…</p>}
      {activity === 'saving' && !loading && <p role="status" className="text-sm text-slate-600">Salvando alteração…</p>}
      {gallery && <>
        {gallery.images.length === 0
          ? <p className="rounded-xl bg-slate-50 p-5 text-center text-sm text-slate-600">Nenhuma fotografia cadastrada.</p>
          : <ol aria-label="Fotografias do veículo" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {gallery.images.map((image, index) => {
              const label = `fotografia ${index + 1}`
              return (
                <li key={image.id} className="min-w-0 space-y-3 rounded-xl border border-slate-200 p-3"
                  draggable={canWrite}
                  onDragStart={event => {
                    if (!canWrite) return
                    dragging.current = image.id
                    event.dataTransfer.effectAllowed = 'move'
                    event.dataTransfer.setData('text/plain', image.id)
                  }}
                  onDragEnd={() => { dragging.current = null }}
                  onDragOver={event => {
                    if (canWrite && dragging.current) {
                      event.preventDefault()
                      event.dataTransfer.dropEffect = 'move'
                    }
                  }}
                  onDrop={event => {
                    if (!canWrite || !dragging.current) return
                    event.preventDefault()
                    actions.reorder(dragging.current, index)
                    dragging.current = null
                  }}>
                  <button type="button" aria-label={`Ampliar ${label}`} aria-haspopup="dialog"
                    className="relative block w-full rounded-lg" onClick={event => { event.currentTarget.focus(); setViewer({ image, index }) }}>
                    <VehiclePhoto src={image.thumbnail_url} alt={`Fotografia ${index + 1} de ${name}`}
                      className="aspect-[4/3] rounded-lg" />
                    <span aria-hidden="true" className="absolute right-2 bottom-2 rounded-md bg-navy/90 p-2 text-white">
                      <ZoomIn size={16} />
                    </span>
                  </button>
                  <div className="flex flex-wrap items-center gap-2 text-sm text-slate-700">
                    {canManage && <GripVertical size={17} className={canWrite ? 'cursor-grab' : undefined} aria-hidden="true" />}
                    <span>Fotografia {index + 1}</span>
                    {image.is_cover && <span className="rounded-full bg-blue-50 px-2 py-1 text-xs font-semibold text-brand">Capa</span>}
                  </div>
                  {canManage && <div className="flex flex-wrap gap-2">
                    {!image.is_cover && <button type="button" className="secondary-button min-h-11"
                      onClick={() => void actions.setCover(image.id)} disabled={!canWrite} aria-label={`Definir ${label} como capa`}>Definir capa</button>}
                    <button type="button" className="secondary-button min-h-11 px-2.5" disabled={!canWrite || index === 0}
                      onClick={() => actions.reorder(image.id, index - 1)} aria-label={`Mover ${label} para cima`}><ArrowUp size={18} aria-hidden="true" /></button>
                    <button type="button" className="secondary-button min-h-11 px-2.5" disabled={!canWrite || index === gallery.images.length - 1}
                      onClick={() => actions.reorder(image.id, index + 1)} aria-label={`Mover ${label} para baixo`}><ArrowDown size={18} aria-hidden="true" /></button>
                    <button type="button" className="secondary-button min-h-11 px-2.5 text-red-800" disabled={!canWrite} aria-haspopup="dialog"
                      onClick={event => { event.currentTarget.focus(); setDeleting({ image, index }) }}
                      aria-label={`Excluir ${label}`}><Trash2 size={17} aria-hidden="true" /></button>
                  </div>}
                </li>
              )
            })}
          </ol>}
        {canManage && <VehicleUploadQueue gallery={gallery} items={actions.items} errors={actions.selectionErrors} accept={actions.accept}
          busy={actions.busy} canWrite={canWrite} canCancel={actions.canCancel}
          add={actions.addFiles} remove={actions.removeFile} send={() => void actions.sendWaiting()}
          retry={item => void actions.retryFile(item)} cancel={actions.cancelUpload} />}
      </>}
      {viewer && <GalleryDialog title={`Fotografia ${viewer.index + 1} ampliada`} closeLabel="Fechar visualização" onClose={() => setViewer(null)}>
        <VehiclePhoto src={viewer.image.master_url} alt={`Fotografia ${viewer.index + 1} de ${name}`} eager
          width={viewer.image.width} height={viewer.image.height} className="h-[62dvh] rounded-lg" />
      </GalleryDialog>}
      {deleting && canManage && <GalleryDialog title="Excluir fotografia?" narrow onClose={() => setDeleting(null)}>
        <p className="text-sm leading-relaxed text-slate-700">
          Remover a fotografia {deleting.index + 1} de {name}?
          {deleting.image.is_cover && (count ?? 0) > 1 ? ' A primeira fotografia restante será a nova capa.' : ''}
        </p>
        <div className="flex flex-wrap justify-end gap-2">
          <button type="button" className="secondary-button min-h-11" onClick={() => setDeleting(null)}>Cancelar</button>
          <button type="button" className="primary-button min-h-11 bg-red-700 hover:bg-red-800" disabled={!canWrite}
            onClick={() => { void actions.deletePhoto(deleting.image.id); setDeleting(null) }}>Confirmar exclusão</button>
        </div>
      </GalleryDialog>}
    </GalleryDialog>
  )
}
