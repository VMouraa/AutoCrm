import { apiGet, apiRequest } from './api'
import type { VehicleGallery, VehicleImageUploadResponse } from '../types/api'

const galleryPath = (vehicle: number) => `vehicles/${vehicle}/images/`

const revisionHeader = ({ vehicle, revision }: VehicleGallery) => ({
  'If-Match': `"vehicle-${vehicle}-images-${revision}"`,
})

export function getVehicleGallery(vehicle: number, signal: AbortSignal): Promise<VehicleGallery> {
  return apiGet<VehicleGallery>(galleryPath(vehicle), signal)
}

export function uploadVehicleImage(
  gallery: VehicleGallery, file: File, key: string, signal: AbortSignal,
  onUploadProgress: (percent: number | null) => void,
): Promise<VehicleImageUploadResponse> {
  const body = new FormData()
  body.append('image', file)
  return apiRequest<VehicleImageUploadResponse>(galleryPath(gallery.vehicle), {
    method: 'POST', body, signal, onUploadProgress,
    headers: { ...revisionHeader(gallery), 'Idempotency-Key': key },
  })
}

export function setVehicleCover(gallery: VehicleGallery, image: string, signal: AbortSignal): Promise<VehicleGallery> {
  return apiRequest<VehicleGallery>(`${galleryPath(gallery.vehicle)}${image}/`, {
    method: 'PATCH', body: { is_cover: true }, headers: revisionHeader(gallery), signal,
  })
}

export function reorderVehicleImages(gallery: VehicleGallery, images: string[], signal: AbortSignal): Promise<VehicleGallery> {
  return apiRequest<VehicleGallery>(`${galleryPath(gallery.vehicle)}order/`, {
    method: 'PATCH', body: { image_ids: images }, headers: revisionHeader(gallery), signal,
  })
}

export function deleteVehicleImage(gallery: VehicleGallery, image: string, signal: AbortSignal): Promise<VehicleGallery> {
  return apiRequest<VehicleGallery>(`${galleryPath(gallery.vehicle)}${image}/`, {
    method: 'DELETE', headers: revisionHeader(gallery), signal,
  })
}
