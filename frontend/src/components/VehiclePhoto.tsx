import { useState } from 'react'
import { ImageOff } from 'lucide-react'

function isPrivatePath(src: string) {
  if (!/^\/(?![/\\])/.test(src)) return false
  try {
    return new URL(src, window.location.origin).origin === window.location.origin
  } catch {
    return false
  }
}

export function VehiclePhoto({ src, alt, width, height, eager = false, className = '' }: {
  src?: string
  alt: string
  width?: number
  height?: number
  eager?: boolean
  className?: string
}) {
  const [failedSource, setFailedSource] = useState<string>()

  return (
    <span className={`flex items-center justify-center overflow-hidden bg-slate-100 ${className}`}>
      {src && src !== failedSource && isPrivatePath(src)
        ? <img src={src} alt={alt} width={width} height={height} loading={eager ? 'eager' : 'lazy'}
          decoding="async" draggable={false} className="h-full w-full object-contain" onError={() => setFailedSource(src)} />
        : <span className="flex flex-col items-center justify-center gap-2 p-3 text-center text-sm text-slate-600">
          <ImageOff size={24} aria-hidden="true" />{src ? 'Fotografia indisponível' : 'Sem fotografias'}
        </span>}
    </span>
  )
}
