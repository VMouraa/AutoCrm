import { vi } from 'vitest'
import type { VehicleGallery, VehicleImage, VehicleImageUploadResponse } from '../types/api'

export const session = { user: { id: 1, username: 'gerente' }, csrfToken: 'image-csrf' }
export const galleryPath = '/api/vehicles/10/images/'
export const firstId = '11111111-aaaa-4aaa-aaaa-111111111111'
export const secondId = '22222222-bbbb-4bbb-bbbb-222222222222'
export const imagePath = (id: string) => `${galleryPath}${id}/`

export function image(id: string, position: number, isCover: boolean): VehicleImage {
  return {
    id, vehicle: 10, is_cover: isCover, position, width: 1200, height: 800,
    byte_size: 36000, content_type: 'image/jpeg', sha256: 'a'.repeat(64), created_at: '2026-01-01T00:00:00Z',
    master_url: `${imagePath(id)}content/?variant=master`,
    thumbnail_url: `${imagePath(id)}content/?variant=thumbnail`,
  }
}

export const firstImage = image(firstId, 0, true)
export const secondImage = image(secondId, 1, false)

export function gallery(revision = 0, images: VehicleImage[] = [], canManage = true): VehicleGallery {
  return {
    vehicle: 10, revision, can_manage: canManage, count: images.length, images,
    limits: { max_images: 30, max_upload_bytes: 20971520, input_formats: ['JPEG', 'PNG', 'WEBP'] },
    usage: { used_bytes: images.reduce((sum, item) => sum + item.byte_size, 0), quota_bytes: 104857600 },
  }
}

export function uploaded(revision = 1, images = [firstImage], id = firstId): VehicleImageUploadResponse {
  return { ...gallery(revision, images), uploaded_image_id: id, replayed: false }
}

export const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

export function trackPreviews() {
  let previewId = 0
  const createObjectURL = vi.fn(() => `blob:http://localhost/${++previewId}`)
  const revokeObjectURL = vi.fn()
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = createObjectURL
    static revokeObjectURL = revokeObjectURL
  })
  return { createObjectURL, revokeObjectURL }
}

export function trackUploads() {
  const requests: UploadRequest[] = []
  class UploadRequest extends EventTarget {
    readonly headers = new Headers()
    readonly upload = new EventTarget()
    body: FormData | null = null
    responseText = ''
    status = 0
    url = ''
    method = ''
    aborted = false

    open(method: string, url: string) {
      this.method = method
      this.url = url
    }

    setRequestHeader(key: string, value: string) {
      this.headers.set(key, value)
    }

    send(body: FormData) {
      this.body = body
      requests.push(this)
    }

    progress(loaded: number, total: number) {
      this.upload.dispatchEvent(new ProgressEvent('progress', { loaded, total, lengthComputable: true }))
    }

    respond(body: unknown, status: number) {
      this.status = status
      this.responseText = JSON.stringify(body)
      this.dispatchEvent(new Event('load'))
    }

    abort() {
      this.aborted = true
      this.dispatchEvent(new Event('abort'))
    }
  }
  vi.stubGlobal('XMLHttpRequest', UploadRequest)
  return requests
}
