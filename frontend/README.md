# AutoCRM — Frontend

React 19, TypeScript, Vite 7 e Tailwind CSS 4 conectados ao Django por sessão.
O login, a consulta de Estoque, o cadastro e a edição de veículos e a galeria de fotografias usam a API real. Dashboard e Clientes continuam
preparatórios: seus avisos e indicadores não representam dados consultados.
Não há dados fictícios de fallback. O cadastro exige papel manager na loja.

## Iniciar localmente

Pré-requisitos: Python 3.13 e Node.js 22.13+ na série 22, ou 24+; npm.
No PowerShell, a partir da raiz do repositório, prepare o backend:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r backend/requirements-lock.txt
cd backend
..\.venv\Scripts\python manage.py migrate
..\.venv\Scripts\python manage.py createsuperuser
..\.venv\Scripts\python manage.py runserver
```

Se o ambiente e o usuário já existem, basta iniciar o servidor. No Linux/macOS,
use os caminhos equivalentes em `.venv/bin/python`.

No Admin em http://127.0.0.1:8000/admin/, cadastre **Store**, associe o usuário
à loja em **StoreMembership** (seller ou manager) e cadastre veículos reais.
Até superusuários precisam de associação à loja para ler seu estoque pela API.
Usuários ativos comuns podem entrar no React sem acesso ao Admin; um gerente
ou administrador deve preparar suas associações e o estoque.

Em outro terminal, a partir da raiz:

```powershell
cd frontend
npm ci
npm run dev
```

Abra http://127.0.0.1:5173/estoque e entre com usuário e senha do Django.
O login preserva a URL solicitada. Ao recarregar, o React consulta a sessão.
O Django precisa estar em execução. Use `127.0.0.1` consistentemente no React
e no Admin; `localhost` possui cookies próprios.

## Comunicação e autenticação

O proxy de desenvolvimento já existente encaminha `/api` ao Django, por padrão
`http://127.0.0.1:8000`. Pode-se copiar `.env.example` para `.env.local` e alterar
`DJANGO_PROXY_TARGET`. `VITE_API_BASE_URL` aceita um caminho na mesma origem,
como `/api`; URLs externas não são aceitas neste fluxo de sessão. Variáveis
`VITE_*` são públicas e nunca devem conter segredos.

| Método e rota | Contrato |
| --- | --- |
| `GET /api/auth/session/` | `{user: {id, username} ou null, csrfToken}`; também fornece cookie CSRF |
| `POST /api/auth/login/` | JSON `{username, password}`, cookie CSRF e `X-CSRFToken`; retorna sessão |
| `POST /api/auth/logout/` | Cookie CSRF e `X-CSRFToken`; invalida sessão e retorna usuário nulo |
| `GET /api/vehicles/` | Estoque autorizado, com filtros `store`, `brand` exata, `status`, `page` |
| `GET /api/stores/` | Lista sem paginação das lojas vinculadas ao usuário: `[{id, name, role}]` |
| `POST /api/vehicles/` | Cadastro por gerente da loja, com sessão e CSRF; retorna veículo (201) ou erros (400/403) |
| `PATCH /api/vehicles/{id}/` | Atualização parcial por gerente da loja original; retorna veículo (200), validação (400), acesso negado (403) ou veículo inacessível (404) |
| `GET /api/vehicles/{id}/images/` | Galeria do veículo com revisão, permissões, limites e uso da loja |
| `POST /api/vehicles/{id}/images/` | Upload multipart com um campo `image`, revisão e chave de idempotência |
| `PATCH /api/vehicles/{id}/images/{uuid}/` | Define a capa com `{"is_cover":true}` |
| `PATCH /api/vehicles/{id}/images/order/` | Reordena a galeria com todos os IDs em `image_ids` |
| `DELETE /api/vehicles/{id}/images/{uuid}/` | Exclui uma fotografia e retorna a galeria atualizada |
| `GET /api/vehicles/{id}/images/{uuid}/content/` | JPEG privado na mesma origem em `variant=thumbnail` ou `variant=master`, sujeito à sessão e à associação à loja |

Na Etapa 3.3.2, `services/stores.ts` disponibiliza `listStores(signal?)`, com
retorno `Promise<Store[]>`. Os tipos `Store` e `StoreRole` ficam em `types/api.ts`.
O papel é específico de cada loja; lojas sem veículos também são retornadas.
Sem vínculos, a resposta é `[]`, inclusive para superusuários. O endpoint permite
somente GET, HEAD e OPTIONS e não oferece rota de detalhe ou filtros por usuário.
O serviço reutiliza o cliente HTTP de sessão. Contrato e roteiro manual dessa
entrega: [Etapa 3.3.2](../docs/ETAPA3.3.2.md).

Na Etapa 3.3.3, o estoque consulta essas lojas e mostra **Novo veículo** quando
há ao menos uma associação manager. O formulário oferece somente lojas
gerenciadas, pré-selecionando quando há uma única opção. Marca, modelo, ano,
quilometragem, preço e loja são obrigatórios; versão, câmbio e combustível são
opcionais. Câmbio e combustível são textos livres. Status e tipo de estoque
começam como disponível e próprio, seguindo os padrões do backend.

O preço aceita vírgula ou ponto decimal, sem separador de milhar, e permanece
texto até o POST. Campos e botões do formulário ficam desabilitados durante o
envio, com uma trava imediata contra submissões repetidas. Erros da API aparecem
no formulário e nos campos, com dados preservados. Após sucesso, o formulário
fecha, mostra confirmação e consulta novamente a página 1 sem filtros. Se essa
consulta falhar, **Tentar novamente** repete somente o GET. Detalhes, resultados
e roteiro manual: [Etapa 3.3.3](../docs/ETAPA3.3.3.md).

Na Etapa 3.3.4, cada card de uma loja gerenciada oferece **Editar**. O mesmo
`VehicleForm` atende cadastro e edição, com dados atuais do card e loja somente
para leitura. É possível alterar os demais campos, incluindo status disponível,
reservado e vendido. O PATCH envia somente diferenças, sem `store` ou campos de
origem, referência e auditoria. Sem alterações, o formulário não envia PATCH.

Depois de editar, o estoque consulta novamente os filtros e a página atuais.
O veículo deixa a lista se não atender mais aos filtros; se a página deixar de
existir, a tela recua até uma página válida. A confirmação informa o status salvo
mesmo quando o veículo sai do filtro. Um erro na consulta posterior permite
repetir somente o GET. Falhas na escrita preservam os campos e não geram reenvio
automático. Um único formulário fica aberto por vez. A API continua verificando
o papel na loja, inclusive se a permissão mudar durante a edição.
Veja o [relatório da Etapa 3.3.4](../docs/ETAPA3.3.4.md) para testes e revisão manual.

`services/api.ts` centraliza Fetch, XMLHttpRequest, cookies, CSRF, cancelamento e erros.
Antes de cada escrita, consulta um token CSRF fresco na sessão. Isso acomoda a
rotação feita pelo Django no login e também um login em outra aba. Os endpoints
de autenticação não usam cache. O cookie de sessão permanece HttpOnly conforme
os padrões do Django; nenhuma senha ou token é gravado em localStorage ou
sessionStorage. A senha é limpa após a tentativa de login.

O Django usa `SessionAuthentication` e `IsAuthenticated`. Seu DRF devolve 403
quando falta sessão e também quando faltam permissões. Depois de 401/403 em um
recurso protegido, o cliente consulta a sessão: se não há usuário, desmonta as
telas protegidas e solicita novo login com aviso de expiração; se há usuário,
mostra o erro de acesso e mantém a sessão. Uma senha incorreta no login gera
mensagem própria, sem aviso indevido de sessão expirada. Falhas de rede, proxy,
consulta da sessão e logout apresentam erros com possibilidade de repetir.

O proxy troca o Host para o do Django e preserva Origin. Por isso,
`CSRF_TRUSTED_ORIGINS` aceita somente `http://127.0.0.1:5173` e
`http://localhost:5173` por padrão quando DEBUG está ativo. Para outro endereço,
configure `DJANGO_CSRF_TRUSTED_ORIGINS` no ambiente do processo Django com URLs
completas separadas por vírgulas. No PowerShell, antes de iniciar o Django:

```powershell
$env:DJANGO_CSRF_TRUSTED_ORIGINS = 'http://127.0.0.1:5173,http://localhost:5173'
```

Não foi desativada a proteção CSRF nem adicionada liberação de CORS. O login é
uma view Django protegida mesmo quando o usuário ainda é anônimo. Só usar a
verificação de CSRF do DRF no login deixaria essa proteção incompleta.

Referência de CSRF: [documentação do Django](https://docs.djangoproject.com/en/5.2/ref/csrf/).
Proxy: [documentação do Vite](https://vite.dev/config/server-options#server-proxy).

## Estoque e paginação

A resposta DRF é `{count, next, previous, results}`, com 20 itens por página.
A tela usa `count` e a presença de `next`/`previous` para navegação. As chamadas
continuam relativas ao proxy, incrementando ou decrementando `page`; não seguem
as URLs absolutas que o Django pode gerar com a porta 8000. Filtros novos voltam
à página 1. Mudanças de consulta cancelam pedidos anteriores, evitando exibir
resultados atrasados. A tela não conserva dados de uma consulta anterior quando
começa outra; mostra carregamento, resultado, vazio ou erro separadamente.

Os cards mostram marca, modelo, versão, ano, quilometragem, câmbio, combustível,
preço, disponibilidade, tipo de estoque e ID da loja. Campos opcionais vazios
são identificados como não informados. `price` permanece string no contrato e é
convertido apenas para apresentação em reais. `images_count` e `cover_image`
fornecem a contagem e a miniatura da capa. A lista reserva a proporção da
miniatura e carrega o arquivo sob demanda. A galeria completa é consultada
quando o usuário abre um veículo.

O backend continua limitando a leitura às associações do usuário. Filtros não
ampliam esse acesso. Escritas permanecem limitadas a gerentes da loja. Uma lista
vazia significa ausência de veículos acessíveis nos filtros atuais.

## Galeria de fotografias

Acesse **Galeria** no card do veículo. O seller pode consultar e ampliar
fotografias. O manager da loja do veículo também pode enviar, definir a capa,
reordenar e excluir. Após o cadastro, **Adicionar fotografias** abre a galeria
com o ID salvo. As operações de imagens recarregam o estoque com os filtros e
a página atuais. É possível abrir a galeria enquanto há um rascunho no
formulário de edição comercial.

Selecione vários arquivos ou arraste-os para a área de seleção. A interface
mostra os limites da API, a cota da loja e as prévias locais. **Enviar
fotografias** processa a fila em sequência. O progresso do XMLHttpRequest
mede a transmissão. A tela mostra **Processando no servidor** após o envio dos
bytes e confirma o arquivo após a resposta do backend. As prévias são liberadas
quando o arquivo é removido da fila, confirmado ou o painel é fechado.

As escritas incluem `If-Match` com a revisão da galeria. Cada arquivo possui
uma chave de idempotência, reutilizada na nova tentativa daquele item.
Um conflito recarrega a galeria e preserva a fila para revisão e nova tentativa
manual. **Cancelar envio** interrompe o pedido ativo e consulta a galeria para
verificar o que o servidor chegou a concluir. As fotos já confirmadas saem das
tentativas pendentes. Cotas, permissões e validação do conteúdo são aplicadas
pelo backend.

Para reordenar, arraste um cartão de foto ou use os botões de seta. A exclusão
pede confirmação. No visualizador de tamanho ampliado, use Escape ou
**Fechar visualização** para retornar ao controle que abriu a fotografia.
Confira as rotas, o armazenamento e as verificações no
[relatório da Etapa 3.4](../docs/ETAPA3.4.md).

## Verificar

Dentro de `frontend/`:

```powershell
npm test
npm run lint
npm run build
npm run test:watch
npm audit
npm audit --omit=dev
```

`npm test` executa Vitest, Testing Library e jsdom. Os testes de interface montam
a aplicação em StrictMode e simulam as fronteiras Fetch e XMLHttpRequest
com respostas no contrato da API. Use o roteiro manual para conferir a
integração visual no navegador.
`build` também checa TypeScript nos testes e na configuração do Vitest.

Dentro de `backend/`, onde está `pytest.ini`:

```powershell
..\.venv\Scripts\python -m pytest -q
..\.venv\Scripts\python manage.py check
..\.venv\Scripts\python manage.py makemigrations --check --dry-run
..\.venv\Scripts\python -m pip check
```

Os novos testes de backend usam sessões reais com `enforce_csrf_checks=True`,
sem `force_authenticate`, e um banco de testes isolado. Verificam login, logout,
rotação do CSRF, origens, usuário inativo, isolamento entre lojas e paginação.
Consulte os resultados finais no [relatório da entrega](../docs/ETAPA3.2.md).

## Roteiro manual

1. Inicie os dois servidores e abra `/estoque` sem sessão: deve aparecer login.
2. Informe senha incorreta: confira a mensagem e que a senha foi limpa.
3. Entre com usuário associado a uma loja com veículos reais. Confira os cards
   com os registros do Django, valores em reais e estados de disponibilidade.
4. Aplique marca exata, ID da loja e status; confirme retorno à página 1.
   Com mais de 20 veículos acessíveis, avance e retorne pelas páginas.
5. Consulte com filtros sem resultados e com usuário sem associação a lojas:
   confira o estado vazio. Um usuário de outra loja não deve ver seu estoque.
6. Saia pelo React e confira que os dados desaparecem. Entre novamente e
   recarregue `/estoque`: a sessão deve ser reconhecida sem um novo login.
7. Com o estoque aberto, saia pelo Admin em outra aba do mesmo host, ou remova
   o cookie `sessionid` nas ferramentas do navegador. Clique em Filtrar estoque:
   deve aparecer aviso de sessão expirada e novo login, sem os cards anteriores.
8. Pare o Django e consulte o estoque ou recarregue a página. Confira o erro,
   reinicie o Django e use Tentar novamente. Um erro não deve parecer lista vazia.
9. Nas ferramentas de rede, confira login/logout por POST com `X-CSRFToken`;
   sem esse cabeçalho ou com Origin não confiável, o Django deve rejeitar o POST.
10. Em 360 px, tablet e desktop, confira cards, filtros, botões, menu móvel,
    navegação por Tab, foco visível e fechamento do menu por Escape.
11. Como manager, cadastre um veículo e abra **Adicionar fotografias**.
    Selecione ou arraste imagens, remova uma prévia e envie as restantes.
    Confira a capa e a contagem no estoque e o resultado por arquivo na fila.
12. Amplie uma fotografia e use Escape. Troque a capa, reordene com as setas
    e arraste uma foto para outra posição. Recarregue para conferir a ordem.
    Exclua a capa e confira a promoção da primeira fotografia restante.
13. Consulte o estoque como seller e verifique que a galeria oferece leitura.
    Em duas sessões de gerente, mude a galeria em uma e tente escrever com a
    revisão anterior na outra. Confira a atualização e repita a ação.

## Produção e escopo

`npm run build` gera `dist/`. `npm run preview` serve apenas esse build para
inspeção e não configura o proxy de `/api` usado no desenvolvimento. A publicação
precisa servir o frontend e encaminhar `/api` na mesma origem, com fallback das
rotas do React para `index.html`, preservando as rotas do backend. HTTPS, segredos,
cookies seguros e demais configurações de produção pertencem à implantação.

A interface usa marinho `#0d2039`, azul `#004a8c`, fundo neutro e menu
responsivo. A suíte React usa DOM simulado e a suíte Django usa banco de
testes isolado.
