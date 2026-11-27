export interface SessionUser {
  id: number
  username: string
}

export interface Session {
  user: SessionUser | null
  csrfToken: string
}

export interface PaginatedResponse<T> {
  count: number
  next: string | null
  previous: string | null
  results: T[]
}

export type StoreRole = 'manager' | 'seller'

export interface Store {
  id: number
  name: string
  /** Papel do usuário autenticado nesta loja. */
  role: StoreRole
}

export interface Customer {
  id: number
  name: string
  phone: string
  email: string
  source: 'instagram' | 'whatsapp' | 'shopcar' | 'mobiauto' | 'other'
  vehicle_interest: string
  owner: number
  created_at: string
}

export interface Vehicle {
  id: number
  store: number
  brand: string
  model: string
  trim: string
  year: number
  mileage: number
  transmission: string
  fuel: string
  /** Decimal do DRF: manter como string para preservar precisão. */
  price: string
  status: 'available' | 'reserved' | 'sold'
  stock_type: 'owned' | 'consignment' | 'wholesale'
  source: string
  external_id: string | null
  created_at: string
  updated_at: string
  /** Metadados da capa fornecidos junto ao estoque. */
  cover_image?: Pick<VehicleImage, 'id' | 'thumbnail_url' | 'width' | 'height'> | null
  images_count?: number
}

export interface VehicleImage {
  id: string
  vehicle: number
  is_cover: boolean
  position: number
  width: number
  height: number
  byte_size: number
  content_type: string
  sha256: string
  created_at: string
  master_url: string
  thumbnail_url: string
}

export interface VehicleGallery {
  vehicle: number
  revision: number
  can_manage: boolean
  count: number
  images: VehicleImage[]
  limits: {
    max_images: number
    max_upload_bytes: number
    input_formats: string[]
  }
  usage: {
    used_bytes: number
    quota_bytes: number
  }
}

export interface VehicleImageUploadResponse extends VehicleGallery {
  uploaded_image_id: string
  replayed: boolean
}

/** Campos aceitos no cadastro manual; os opcionais seguem o serializer Django. */
export type VehicleCreateInput = Pick<Vehicle, 'store' | 'brand' | 'model' | 'year' | 'mileage' | 'price'>
  & Partial<Pick<Vehicle, 'trim' | 'transmission' | 'fuel' | 'status' | 'stock_type'>>

/** PATCH aceita somente campos editáveis; a loja original é imutável. */
export type VehicleUpdateInput = Partial<Omit<VehicleCreateInput, 'store'>>
