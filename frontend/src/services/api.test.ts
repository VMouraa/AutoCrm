import { waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { apiGet, apiRequest, ApiError, ConnectionError, SESSION_EXPIRED_EVENT, SessionExpiredError } from './api'
import { login, logout } from './auth'
import { galleryPath, trackUploads, uploaded } from '../test/vehicle-gallery-fixtures'

const user = { id: 1, username: 'operador' }
const session = { user, csrfToken: 'fresh-token' }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

describe('cliente HTTP e autenticação', () => {
  it('envia cookies na mesma origem e respeita cancelamento', async () => {
    const fetcher = vi.fn().mockResolvedValue(json({ count: 0, results: [] }))
    vi.stubGlobal('fetch', fetcher)
    const signal = new AbortController().signal
    await apiGet('vehicles/', signal)
    expect(fetcher).toHaveBeenCalledWith('/api/vehicles/', expect.objectContaining({ credentials: 'same-origin', mode: 'same-origin', signal }))
  })

  it('obtém CSRF antes do login e renova o token antes do logout', async () => {
    const fetcher = vi.fn()
      .mockResolvedValueOnce(json({ user: null, csrfToken: 'before-login' }))
      .mockResolvedValueOnce(json(session))
      .mockResolvedValueOnce(json({ ...session, csrfToken: 'after-login' }))
      .mockResolvedValueOnce(json({ user: null, csrfToken: 'logged-out' }))
    vi.stubGlobal('fetch', fetcher)
    await login('operador', 'password')
    await logout()
    expect(fetcher.mock.calls.map(call => call[0])).toEqual(['/api/auth/session/', '/api/auth/login/', '/api/auth/session/', '/api/auth/logout/'])
    expect(fetcher.mock.calls[1][1]).toMatchObject({ method: 'POST', headers: { 'X-CSRFToken': 'before-login', 'Content-Type': 'application/json' }, body: JSON.stringify({ username: 'operador', password: 'password' }) })
    expect(fetcher.mock.calls[3][1]).toMatchObject({ headers: { 'X-CSRFToken': 'after-login' } })
  })

  it('não trata senha inválida como sessão expirada', async () => {
    const expire = vi.fn()
    window.addEventListener(SESSION_EXPIRED_EVENT, expire)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(session)).mockResolvedValueOnce(json({ detail: 'Inválido' }, 401)))
    await expect(login('operador', 'wrong')).rejects.toMatchObject({ status: 401, message: 'Usuário ou senha inválidos.' })
    expect(expire).not.toHaveBeenCalled()
    window.removeEventListener(SESSION_EXPIRED_EVENT, expire)
  })

  it.each([401, 403])('verifica sessão ao receber HTTP %i e notifica expiração', async status => {
    const expire = vi.fn()
    window.addEventListener(SESSION_EXPIRED_EVENT, expire)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json({}, status)).mockResolvedValueOnce(json({ user: null, csrfToken: 'token' })))
    await expect(apiGet('vehicles/')).rejects.toBeInstanceOf(SessionExpiredError)
    expect(expire).toHaveBeenCalledOnce()
    window.removeEventListener(SESSION_EXPIRED_EVENT, expire)
  })

  it('mantém a sessão quando 403 é falta de permissão', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json({ detail: 'Sem permissão' }, 403)).mockResolvedValueOnce(json(session)))
    await expect(apiGet('vehicles/')).rejects.toMatchObject({ status: 403, details: { detail: 'Sem permissão' } })
  })

  it('transforma falhas de rede em mensagem útil', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    await expect(apiGet('vehicles/')).rejects.toBeInstanceOf(ConnectionError)
  })

  it('preserva cancelamento de requisições', async () => {
    const controller = new AbortController()
    controller.abort()
    const error = new DOMException('Aborted', 'AbortError')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(error))
    await expect(apiGet('vehicles/', controller.signal)).rejects.toBe(error)
  })

  it('trata proxy indisponível com resposta HTML sem falha de parsing', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<h1>Bad Gateway</h1>', { status: 502 })))
    await expect(apiGet('vehicles/')).rejects.toMatchObject({ status: 502, details: null })
  })

  it('reporta resposta JSON inválida e aceita resposta vazia 204', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(new Response('<html>')).mockResolvedValueOnce(json(session)).mockResolvedValueOnce(new Response(null, { status: 204 })))
    await expect(apiGet('vehicles/')).rejects.toThrow('resposta inválida')
    await expect(apiRequest('vehicles/1/', { method: 'DELETE' })).resolves.toBeUndefined()
  })

  it('mantém erros de validação disponíveis para o chamador', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ store: ['ID inválido'] }, 400)))
    await expect(apiGet('vehicles/?store=invalid')).rejects.toBeInstanceOf(ApiError)
  })

  it('envia FormData na mesma origem com sessão, CSRF e cabeçalhos condicionais', async () => {
    const requests = trackUploads()
    const fetcher = vi.fn().mockResolvedValue(json(session))
    vi.stubGlobal('fetch', fetcher)
    const file = new File(['bytes'], 'carro.jpg', { type: 'image/jpeg' })
    const body = new FormData()
    body.append('image', file)
    const onUploadProgress = vi.fn()
    const request = apiRequest('vehicles/10/images/', {
      method: 'POST', body, onUploadProgress,
      headers: { 'If-Match': '"vehicle-10-images-0"', 'Idempotency-Key': 'logical-file' },
    })
    await waitFor(() => expect(requests).toHaveLength(1))
    expect(fetcher).toHaveBeenCalledWith('/api/auth/session/', expect.objectContaining({
      credentials: 'same-origin', mode: 'same-origin',
    }))
    const [xhr] = requests
    expect(xhr.method).toBe('POST')
    expect(xhr.url).toBe(galleryPath)
    expect(xhr.headers.get('X-CSRFToken')).toBe('fresh-token')
    expect(xhr.headers.get('If-Match')).toBe('"vehicle-10-images-0"')
    expect(xhr.headers.get('Idempotency-Key')).toBe('logical-file')
    expect(xhr.headers.has('Content-Type')).toBe(false)
    expect(xhr.body?.get('image')).toBe(file)
    xhr.progress(299, 300)
    xhr.progress(300, 300)
    xhr.respond(uploaded(), 201)
    expect(onUploadProgress.mock.calls).toEqual([[99], [100]])
    await expect(request).resolves.toEqual(uploaded())
  })

  it('interrompe o XHR ao abortar e não transforma cancelamento em erro de conexão', async () => {
    const requests = trackUploads()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json(session)))
    const controller = new AbortController()
    const request = apiRequest('vehicles/10/images/', {
      method: 'POST', body: new FormData(), signal: controller.signal, onUploadProgress: vi.fn(),
    })
    const rejected = expect(request).rejects.toMatchObject({ name: 'AbortError' })
    await waitFor(() => expect(requests).toHaveLength(1))
    controller.abort()
    await rejected
    expect(requests[0].aborted).toBe(true)
  })

  it('verifica a sessão expirada também em um upload', async () => {
    const requests = trackUploads()
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(json(session))
      .mockResolvedValueOnce(json({ ...session, user: null })))
    const expired = vi.fn()
    window.addEventListener(SESSION_EXPIRED_EVENT, expired, { once: true })
    try {
      const request = apiRequest('vehicles/10/images/', {
        method: 'POST', body: new FormData(), onUploadProgress: vi.fn(),
      })
      const rejected = expect(request).rejects.toBeInstanceOf(SessionExpiredError)
      await waitFor(() => expect(requests).toHaveLength(1))
      requests[0].respond({ detail: 'Autenticação exigida' }, 403)
      await rejected
      expect(expired).toHaveBeenCalledOnce()
    } finally {
      window.removeEventListener(SESSION_EXPIRED_EVENT, expired)
    }
  })
})
