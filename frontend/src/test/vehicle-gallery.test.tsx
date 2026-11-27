import { StrictMode } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { InventoryPage } from '../pages/InventoryPage'
import type { Vehicle, VehicleGallery } from '../types/api'
import { firstId, firstImage, gallery, galleryPath, imagePath, json, secondId, secondImage, session, trackPreviews, trackUploads, uploaded } from './vehicle-gallery-fixtures'

const vehicle: Vehicle = {
  id: 10, store: 2, brand: 'Toyota', model: 'Corolla', trim: 'XEi', year: 2022,
  mileage: 45000, transmission: 'Automático', fuel: 'Flex', price: '119900.50',
  status: 'available', stock_type: 'owned', source: 'manual', external_id: null,
  created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
}
const imageFile = (name: string) => new File(['foto de teste'], name, { type: 'image/jpeg' })

function setup(initial = gallery(), options: {
  seller?: boolean
  paged?: boolean
  read?: () => Response | Promise<Response>
  write?: (url: string, init?: RequestInit) => Response
} = {}) {
  let value = initial
  const previews = trackPreviews()
  const requests = trackUploads()
  const fetcher = vi.fn((url: string, init?: RequestInit) => {
    if (url === '/api/stores/') return json([{ id: 2, name: 'Loja', role: options.seller ? 'seller' : 'manager' }])
    if (url === '/api/auth/session/') return json(session)
    if (url === galleryPath && init?.method === 'GET') return options.read?.() ?? json(value)
    if (url.startsWith(galleryPath) && ['DELETE', 'PATCH'].includes(init?.method ?? '')) {
      if (options.write) return options.write(url, init)
      throw new Error(`Unexpected write: ${init?.method} ${url}`)
    }
    if (url.startsWith('/api/vehicles/?')) {
      const next = Boolean(options.paged && !url.includes('page=2'))
      const cover = value.images.find(item => item.is_cover)
      const summary = cover ? {
        id: cover.id, thumbnail_url: cover.thumbnail_url, width: cover.width, height: cover.height,
      } : null
      const record = { ...vehicle, images_count: value.count, cover_image: summary }
      return json({ count: options.paged ? 2 : 1, next: next ? '/api/vehicles/?page=2' : null,
        previous: options.paged && !next ? '/api/vehicles/?page=1' : null,
        results: [next ? { ...record, id: 11, model: 'Hilux' } : record] })
    }
    throw new Error(`Unexpected request: ${init?.method} ${url}`)
  })
  vi.stubGlobal('fetch', fetcher)
  const rendered = render(<StrictMode><InventoryPage /></StrictMode>)
  return { ...rendered, ui: userEvent.setup(), requests, fetcher, ...previews,
    setGallery: (next: VehicleGallery) => { value = next } }
}

async function openGallery() {
  const trigger = await screen.findByRole('button', { name: 'Galeria Toyota Corolla #10' })
  await userEvent.click(trigger)
  const panel = screen.getByRole('dialog', { name: 'Fotos de Toyota Corolla' })
  return { panel: within(panel), trigger }
}

describe('galeria de imagens no estoque', () => {
  it('consulta a galeria somente ao abrir e distingue carregamento de vazio', async () => {
    let finish!: (response: Response) => void
    const { fetcher } = setup(gallery(), { read: () => new Promise(resolve => { finish = resolve }) })
    await screen.findByRole('heading', { name: 'Toyota Corolla' })
    expect(screen.getByText('Sem fotografias')).toBeVisible()
    expect(fetcher.mock.calls.some(([url]) => url === galleryPath)).toBe(false)
    const { panel } = await openGallery()
    expect(panel.getByRole('heading', { name: 'Fotos de Toyota Corolla' })).toHaveFocus()
    expect(panel.getByText(/carregando fotografias/i)).toBeVisible()
    finish(json(gallery()))
    expect(await panel.findByText('Nenhuma fotografia cadastrada.')).toBeVisible()
    expect(panel.getByText(/até 30 fotografias/)).toBeVisible()
  })

  it('recupera falha de consulta da galeria sem perder acesso ao estoque', async () => {
    let offline = true
    const { ui } = setup(gallery(), { read: () => offline ? json({}, 503) : json(gallery(1, [firstImage])) })
    const { panel } = await openGallery()
    expect(await panel.findByRole('alert')).toHaveTextContent(/tente novamente/i)
    offline = false
    await ui.click(panel.getByRole('button', { name: 'Recarregar galeria' }))
    expect(await panel.findByRole('button', { name: 'Ampliar fotografia 1' })).toBeVisible()
  })

  it.each([[true, true], [false, false]])('permite somente leitura se qualquer permissão estiver ausente (%s, %s)', async (seller, canManage) => {
    setup(gallery(1, [firstImage], canManage), { seller })
    const { panel } = await openGallery()
    expect(await panel.findByRole('button', { name: 'Ampliar fotografia 1' })).toBeVisible()
    expect(panel.queryByLabelText('Selecionar fotografias')).not.toBeInTheDocument()
    expect(panel.queryByRole('button', { name: 'Excluir fotografia 1' })).not.toBeInTheDocument()
  })

  it('mostra miniatura privada com fallback e amplia com Escape e foco restaurado', async () => {
    const { ui } = setup(gallery(1, [firstImage]))
    const cover = await screen.findByRole('img', { name: 'Capa de Toyota Corolla' })
    expect(cover).toHaveAttribute('loading', 'lazy')
    expect(cover).toHaveAttribute('src', firstImage.thumbnail_url)
    fireEvent.error(cover)
    expect(screen.getByText('Fotografia indisponível')).toBeVisible()
    const { panel, trigger } = await openGallery()
    const zoom = await panel.findByRole('button', { name: 'Ampliar fotografia 1' })
    await ui.click(zoom)
    const viewer = within(screen.getByRole('dialog', { name: 'Fotografia 1 ampliada' }))
    expect(viewer.getByRole('img')).toHaveAttribute('src', firstImage.master_url)
    const viewerDialog = screen.getByRole('dialog', { name: 'Fotografia 1 ampliada' })
    fireEvent(viewerDialog, new Event('cancel', { cancelable: true }))
    expect(zoom).toHaveFocus()
    await ui.click(panel.getByRole('button', { name: 'Fechar galeria' }))
    expect(trigger).toHaveFocus()
  })

  it('enfileira seleção múltipla, descarta previews e retenta somente a foto com falha usando a mesma chave', async () => {
    const { ui, requests, createObjectURL, revokeObjectURL, unmount } = setup()
    const { panel } = await openGallery()
    const input = await panel.findByLabelText('Selecionar fotografias')
    const first = imageFile('frente.jpg')
    const second = imageFile('lateral.jpg')
    await ui.upload(input, [first, second, imageFile('descartar.jpg')])
    expect(panel.getByRole('img', { name: 'Prévia de frente.jpg' })).toBeVisible()
    expect(panel.getByText('3 arquivos na fila')).toBeVisible()
    await ui.click(panel.getByRole('button', { name: 'Remover descartar.jpg da fila' }))
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:http://localhost/3')
    await ui.click(panel.getByRole('button', { name: 'Enviar fotografias' }))
    await waitFor(() => expect(requests).toHaveLength(1))
    expect(requests[0].body?.get('image')).toBe(first)
    expect(requests[0].headers.get('If-Match')).toBe('"vehicle-10-images-0"')
    act(() => requests[0].progress(1, 4))
    expect(panel.getByRole('progressbar', { name: 'Envio de frente.jpg' })).toHaveValue(25)
    act(() => requests[0].progress(4, 4))
    expect(panel.getByText('Processando no servidor…')).toBeVisible()
    expect(requests).toHaveLength(1)
    act(() => requests[0].respond(uploaded(), 201))
    await waitFor(() => expect(requests).toHaveLength(2))
    expect(requests[1].body?.get('image')).toBe(second)
    expect(requests[1].headers.get('If-Match')).toBe('"vehicle-10-images-1"')
    const retryKey = requests[1].headers.get('Idempotency-Key')
    expect(retryKey).toBeTruthy()
    expect(retryKey).not.toBe(requests[0].headers.get('Idempotency-Key'))
    act(() => requests[1].respond({ image: ['Arquivo temporariamente indisponível.'] }, 400))
    expect(await panel.findByText('Arquivo temporariamente indisponível.')).toBeVisible()
    expect(panel.getByText('Concluído')).toBeVisible()
    await ui.click(panel.getByRole('button', { name: 'Tentar novamente lateral.jpg' }))
    await waitFor(() => expect(requests).toHaveLength(3))
    expect(requests[2].body?.get('image')).toBe(second)
    expect(requests[2].headers.get('Idempotency-Key')).toBe(retryKey)
    act(() => requests[2].respond({ ...uploaded(2, [firstImage, secondImage], secondId), replayed: true }, 200))
    expect(await panel.findByRole('button', { name: 'Ampliar fotografia 2' })).toBeVisible()
    expect(panel.getAllByText('Concluído')).toHaveLength(2)
    await ui.upload(input, imageFile('pendente.jpg'))
    unmount()
    expect(createObjectURL).toHaveBeenCalledTimes(4)
    expect(revokeObjectURL.mock.calls.map(([url]) => url).sort()).toEqual(
      [1, 2, 3, 4].map(id => `blob:http://localhost/${id}`),
    )
  })

  it('atualiza a galeria após cancelar, preservando os arquivos que ainda não foram enviados', async () => {
    const { ui, requests, setGallery } = setup()
    const { panel } = await openGallery()
    await ui.upload(await panel.findByLabelText('Selecionar fotografias'), [imageFile('capa.jpg'), imageFile('interior.jpg')])
    await ui.click(panel.getByRole('button', { name: 'Enviar fotografias' }))
    await waitFor(() => expect(requests).toHaveLength(1))
    setGallery(gallery(1, [firstImage]))
    await ui.click(panel.getByRole('button', { name: 'Cancelar envio' }))
    expect(requests[0].aborted).toBe(true)
    expect(await panel.findByRole('button', { name: 'Ampliar fotografia 1' })).toBeVisible()
    expect(panel.getByText(/o servidor pode ter concluído/i)).toBeVisible()
    expect(panel.getByText('Aguardando')).toBeVisible()
    expect(requests).toHaveLength(1)
  })

  it('aceita seleção por arraste e informa a rejeição de um arquivo antes de reservar sua prévia', async () => {
    const { requests, createObjectURL, revokeObjectURL, ui } = setup()
    const { panel } = await openGallery()
    const dropZone = await panel.findByRole('group', { name: 'Área de seleção de fotografias' })
    fireEvent.drop(dropZone, { dataTransfer: {
      files: [new File([], 'vazio.jpg', { type: 'image/jpeg' }), imageFile('perfil.jpg')], types: ['Files'],
    } })
    expect(panel.getByRole('alert')).toHaveTextContent('vazio.jpg')
    expect(panel.getByRole('img', { name: 'Prévia de perfil.jpg' })).toBeVisible()
    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(requests).toHaveLength(0)
    await ui.click(panel.getByRole('button', { name: 'Fechar galeria' }))
    expect(revokeObjectURL.mock.calls).toEqual([['blob:http://localhost/1']])
  })

  it.each([429, 503])('preserva a fila quando o serviço retorna HTTP %i e oferece nova tentativa', async status => {
    const { ui, requests } = setup(gallery(1, [firstImage, secondImage]))
    const { panel } = await openGallery()
    await ui.upload(await panel.findByLabelText('Selecionar fotografias'), imageFile('frente.jpg'))
    await ui.click(panel.getByRole('button', { name: 'Enviar fotografias' }))
    await waitFor(() => expect(requests).toHaveLength(1))
    expect(panel.getByRole('button', { name: 'Definir fotografia 2 como capa' })).toBeDisabled()
    act(() => requests[0].respond({ detail: 'Serviço ocupado.' }, status))
    expect(await panel.findByText(/aguarde um momento/i)).toBeVisible()
    await waitFor(() => expect(panel.getByRole('button', { name: 'Tentar novamente frente.jpg' })).toBeEnabled())
    expect(panel.getByRole('img', { name: 'Prévia de frente.jpg' })).toBeVisible()
    expect(requests).toHaveLength(1)
  })

  it('abre a galeria sem fechar ou salvar o rascunho comercial', async () => {
    const { ui, fetcher } = setup()
    await ui.click(await screen.findByRole('button', { name: 'Editar Toyota Corolla #10' }))
    const form = within(screen.getByRole('form', { name: 'Edição de veículo' }))
    await ui.clear(form.getByLabelText('Versão'))
    await ui.type(form.getByLabelText('Versão'), 'GLi')
    const { panel } = await openGallery()
    await panel.findByText('Nenhuma fotografia cadastrada.')
    await ui.click(panel.getByRole('button', { name: 'Fechar galeria' }))
    expect(form.getByLabelText('Versão')).toHaveValue('GLi')
    expect(fetcher.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false)
  })

  it('reordena ao arrastar uma fotografia para a posição de outra', async () => {
    setup(gallery(2, [firstImage, secondImage]), {
      write: (url, init) => {
        expect(url).toBe(`${galleryPath}order/`)
        expect(init?.method).toBe('PATCH')
        expect(new Headers(init?.headers).get('If-Match')).toBe('"vehicle-10-images-2"')
        expect(JSON.parse(String(init?.body))).toEqual({ image_ids: [secondId, firstId] })
        return json(gallery(3, [{ ...secondImage, position: 0 }, { ...firstImage, position: 1 }]))
      },
    })
    const { panel } = await openGallery()
    const first = (await panel.findByRole('button', { name: 'Ampliar fotografia 1' })).closest('li')!
    const second = panel.getByRole('button', { name: 'Ampliar fotografia 2' }).closest('li')!
    const dataTransfer = { effectAllowed: '', dropEffect: '', setData: vi.fn() }
    fireEvent.dragStart(second, { dataTransfer })
    fireEvent.dragOver(first, { dataTransfer })
    fireEvent.drop(first, { dataTransfer })
    await waitFor(() => expect(within(panel.getByRole('button', { name: 'Ampliar fotografia 1' })).getByRole('img'))
      .toHaveAttribute('src', secondImage.thumbnail_url))
  })

  it('para no conflito de upload, recarrega a revisão e espera confirmação para repetir', async () => {
    const { ui, requests, setGallery } = setup()
    const { panel } = await openGallery()
    await ui.upload(await panel.findByLabelText('Selecionar fotografias'), [imageFile('frente.jpg'), imageFile('interior.jpg')])
    await ui.click(panel.getByRole('button', { name: 'Enviar fotografias' }))
    await waitFor(() => expect(requests).toHaveLength(1))
    setGallery(gallery(5, [firstImage]))
    act(() => requests[0].respond({ detail: 'Revisão desatualizada' }, 412))
    expect(await panel.findByRole('alert')).toHaveTextContent(/alterada por outro acesso/i)
    expect(await panel.findByRole('button', { name: 'Ampliar fotografia 1' })).toBeVisible()
    expect(requests).toHaveLength(1)
    await ui.click(panel.getByRole('button', { name: 'Tentar novamente frente.jpg' }))
    await waitFor(() => expect(requests).toHaveLength(2))
    expect(requests[1].headers.get('If-Match')).toBe('"vehicle-10-images-5"')
    expect(requests[1].headers.get('Idempotency-Key')).toBe(requests[0].headers.get('Idempotency-Key'))
  })

  it('mantém a chave e permite nova tentativa quando o servidor ainda processa o arquivo anterior', async () => {
    const { ui, requests } = setup()
    const { panel } = await openGallery()
    await ui.upload(await panel.findByLabelText('Selecionar fotografias'), imageFile('frente.jpg'))
    await ui.click(panel.getByRole('button', { name: 'Enviar fotografias' }))
    await waitFor(() => expect(requests).toHaveLength(1))
    act(() => requests[0].respond({ detail: 'Esta imagem ainda está sendo processada.', code: 'upload_pending' }, 409))
    expect(await panel.findByText(/ainda.*processa/i)).toBeVisible()
    const retry = panel.getByRole('button', { name: 'Tentar novamente frente.jpg' })
    await waitFor(() => expect(retry).toBeEnabled())
    await ui.click(retry)
    await waitFor(() => expect(requests).toHaveLength(2))
    expect(requests[1].headers.get('Idempotency-Key')).toBe(requests[0].headers.get('Idempotency-Key'))
  })

  it('altera a capa, reordena pelo teclado e exclui após confirmar, mantendo os filtros e a página', async () => {
    const secondAsCover = { ...secondImage, is_cover: true }
    const firstWithoutCover = { ...firstImage, is_cover: false }
    const { ui, fetcher, setGallery } = setup(gallery(2, [firstImage, secondImage]), {
      paged: true,
      write: (url, init) => {
        const headers = new Headers(init?.headers)
        expect(headers.get('X-CSRFToken')).toBe('image-csrf')
        if (url === imagePath(secondId) && init?.method === 'PATCH') {
          expect(headers.get('If-Match')).toBe('"vehicle-10-images-2"')
          expect(JSON.parse(String(init.body))).toEqual({ is_cover: true })
          const next = gallery(3, [firstWithoutCover, secondAsCover])
          setGallery(next)
          return json(next)
        }
        if (url === `${galleryPath}order/` && init?.method === 'PATCH') {
          expect(headers.get('If-Match')).toBe('"vehicle-10-images-3"')
          expect(JSON.parse(String(init.body))).toEqual({ image_ids: [secondId, firstId] })
          const next = gallery(4, [{ ...secondAsCover, position: 0 }, { ...firstWithoutCover, position: 1 }])
          setGallery(next)
          return json(next)
        }
        expect(url).toBe(imagePath(secondId))
        expect(init?.method).toBe('DELETE')
        expect(headers.get('If-Match')).toBe('"vehicle-10-images-4"')
        const next = gallery(5, [firstImage])
        setGallery(next)
        return json(next)
      },
    })
    await ui.type(screen.getByLabelText('Marca exata'), 'Toyota')
    await ui.type(screen.getByLabelText('ID da loja'), '2')
    await ui.selectOptions(screen.getByLabelText('Disponibilidade'), 'available')
    await ui.click(screen.getByRole('button', { name: 'Filtrar estoque' }))
    await ui.click(await screen.findByRole('button', { name: 'Próxima' }))
    const { panel } = await openGallery()
    await ui.click(await panel.findByRole('button', { name: 'Definir fotografia 2 como capa' }))
    await panel.findByRole('button', { name: 'Definir fotografia 1 como capa' })
    panel.getByRole('button', { name: 'Mover fotografia 2 para cima' }).focus()
    await ui.keyboard('{Enter}')
    await waitFor(() => expect(within(panel.getByRole('button', { name: 'Ampliar fotografia 1' })).getByRole('img'))
      .toHaveAttribute('src', secondImage.thumbnail_url))
    await ui.click(panel.getByRole('button', { name: 'Excluir fotografia 1' }))
    let confirmation = within(screen.getByRole('dialog', { name: 'Excluir fotografia?' }))
    await ui.click(confirmation.getByRole('button', { name: 'Cancelar' }))
    expect(fetcher.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false)
    await ui.click(panel.getByRole('button', { name: 'Excluir fotografia 1' }))
    confirmation = within(screen.getByRole('dialog', { name: 'Excluir fotografia?' }))
    await ui.click(confirmation.getByRole('button', { name: 'Confirmar exclusão' }))
    await waitFor(() => expect(panel.queryByRole('button', { name: 'Ampliar fotografia 2' })).not.toBeInTheDocument())
    await ui.click(panel.getByRole('button', { name: 'Fechar galeria' }))
    expect(await screen.findByRole('img', { name: 'Capa de Toyota Corolla' })).toHaveAttribute('src', firstImage.thumbnail_url)
    expect(screen.getByText(/Página 2/)).toBeVisible()
    expect(screen.getByLabelText('Marca exata')).toHaveValue('Toyota')
    expect(screen.getByLabelText('ID da loja')).toHaveValue(2)
    expect(screen.getByLabelText('Disponibilidade')).toHaveValue('available')
    expect(fetcher.mock.lastCall?.[0]).toBe('/api/vehicles/?page=2&brand=Toyota&store=2&status=available')
  })
})
