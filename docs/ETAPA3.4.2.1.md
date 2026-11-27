# Etapa 3.4.2.1 — Fundação do backend de imagens

Implementação de 27/11/2026 para revisão. Este arquivo registra a entrega,
as decisões e os resultados de validação. Sem commit, push, deploy ou avanço
para a Etapa 3.4.2.2.

## Escopo e execução

- Especificação: pedido do usuário em `Pasted text.txt`, recebido nesta etapa,
  e decisões arquiteturais aprovadas na conversa da Etapa 3.4.1.
- Base: `93bcd50`, checkout `main` inicialmente limpo.
- Execução no workspace compartilhado indicado pelo usuário, sem criar worktree,
  mudar branch, escrever commits ou publicar. Os scripts de execução da skill
  que pressupõem commits foram substituídos por registro neste relatório.
- Linha de base: 128 testes backend e 64 frontend passaram nesta sessão.
- Banco de desenvolvimento: não autoriza aplicação de migrations. SHA-256
  inicial: `B562A67E58B4E8A873073729126E30790BD738E314C46F8E31A29E4F256BF7D8`.

## Decisões técnicas

- Manter os limites aprovados, inclusive 50 MP e 20 MiB de entrada, em configuração
  central. Um buffer RGBA de 50 MP ocupa aproximadamente 191 MiB; cópias podem
  elevar o pico a várias centenas de MiB. Processamento isolado, limites de memória,
  tempo e concorrência serão necessários antes de disponibilizar uploads.
- Pillow 13.0.0: PyPI informa Python >=3.11, compatível com o Python 3.13.1 local.
  PyPI retornou `vulnerabilities: []` e OSV retornou `{}` para a versão em consulta
  nesta sessão. Isso não constitui garantia de ausência de falhas futuras.
- Sem processamento, upload ou entrega de arquivos nesta etapa.
- A limpeza persistente será implementada em etapa posterior. Até lá, bloquear
  exclusão de imagens e de veículos que as contenham; veículos sem imagens mantêm
  o comportamento anterior. Isso evita introduzir exclusão que deixe arquivos órfãos.

## Progresso

- [x] Inspecionar Git, modelos, Admin, configurações, dependências e migration inicial.
- [x] Estabelecer linha de base de backend/frontend.
- [x] Consultar versão e segurança do Pillow e instalar somente essa dependência.
- [x] Executar testes novos antes da implementação e observar falha esperada.
- [x] Implementar modelo, storage, políticas e proteções administrativas.
- [x] Gerar/revisar migration e testar preservação de dados em banco isolado.
- [x] Executar verificações completas, revisão independente e relatório definitivo.

## Registro dos ciclos de teste

- Teste inicial de descoberta de `VehicleImage`: falhou por ausência do modelo.
  A primeira versão fazia a asserção em fixture (erro de preparação); a asserção
  foi movida para o corpo do teste, confirmando falha explícita antes da implementação.
- Primeiro conjunto direcionado: 34 aprovações e 7 falhas, em três causas:
  campo não editável validava MIME apenas pela constraint geral; FileSystemStorage
  normalizava chaves para barras invertidas no Windows; o bloqueio em `pre_delete`
  precisava de savepoint próprio na API para não deixar a transação inválida.
- Correções observadas separadamente: validação por campo (7 testes), chaves
  portáveis (5 testes) e erro HTTP com rollback isolado (1 teste), todos aprovados.
- A migration 0002 foi gerada e revisada; hash do banco de desenvolvimento permaneceu igual.

## Diagnóstico inicial

Git inicialmente limpo em `main`, acompanhando a referência local `origin/main`.
Últimos commits: `93bcd50` (edição/status), `bf30ee3` (cadastro) e `3c997b5`
(API de lojas/usuários). Não foi feito fetch nem mudança de branch.

O estoque está no módulo `crm/inventory`, dentro do app `crm`. Os modelos são
reexportados em `crm/models.py`. O Django usa SQLite, sessão e CSRF; a API exige
associação à loja para leitura e manager na loja original para escrita.
Não havia modelo de imagens, configuração própria de mídia/storage ou Pillow.
O Admin registrava Vehicle sem personalização e permitia transferência de loja.

Ambiente: Python 3.13.1, Django 5.2.18, DRF 3.18.3; frontend React 19,
TypeScript, Vite e Tailwind. Suítes iniciais: 128 backend e 64 frontend aprovados.

## Resumo implementado

- `VehicleImage` com UUID, FK para Vehicle e `related_name="images"`.
- Constraints de capa, posição, métricas e MIME da saída JPEG.
- Revisão `Vehicle.images_version` independente, inicialmente zero e não editável.
- Storage privado por alias, com chaves geradas pelo servidor e compatíveis
  com Windows e object storage. Nenhuma regra de domínio chama `.path`.
- Políticas centralizadas em settings, mantendo todos os limites aprovados.
- Bloqueio administrativo de transferência quando existem imagens.
- Barreiras temporárias de exclusão no ORM, cascatas, Admin e API existente,
  até haver limpeza persistente. Sem efeitos sobre exclusões de veículos vazios.
- Descoberta dos modelos e registro dos sinais pelo `CrmConfig`.
- Sem novos endpoints, serializers de imagens, processamento ou frontend.

## Modelo definitivo desta etapa

| Campo | Definição e finalidade |
| --- | --- |
| `id` | UUID, PK, gerado no servidor e não editável. |
| `vehicle` | FK para Vehicle, `CASCADE`, `related_name="images"`; sem FK duplicada para Store. |
| `image` | ImageField privado, até 255 caracteres de chave; imagem mestre processada futura. |
| `thumbnail` | ImageField privado com chave própria; miniatura processada futura. |
| `is_cover` | Booleano, padrão falso. |
| `position` | Inteiro não negativo, padrão zero. |
| `width`, `height` | Inteiros positivos; dimensões da imagem mestre. |
| `byte_size` | Inteiro grande positivo; soma dos bytes persistidos da mestre e miniatura. |
| `content_type` | `image/jpeg`; validado no modelo e em constraint no banco. |
| `sha256` | 64 caracteres hexadecimais minúsculos; hash da mestre, a ser calculado pelo processador futuro. |
| `created_at` | Data de criação automática. |

Ordenação por `position`, depois UUID. Constraints:

- `unique_vehicle_image_cover`: no máximo uma capa por veículo.
- `unique_vehicle_image_position`: posições únicas no veículo, sem interferir em outros veículos.
- `vehicle_image_position_nonnegative`: posição >= 0.
- `vehicle_image_positive_metrics`: largura, altura e bytes > 0.
- `vehicle_image_jpeg_content_type`: MIME de saída JPEG.
- `vehicle_image_required_assets`: mestre, miniatura e hash não podem ser vazios,
  inclusive para gravações que não chamem `full_clean()`.

**No máximo uma capa não significa exatamente uma.** A constraint aceita
galeria não vazia sem capa. Eleição automática, troca de capa, promoção na
exclusão e posições contíguas dependerão do serviço transacional futuro.

`images_version` é `PositiveBigIntegerField(default=0, editable=False)`.
O campo está criado e protegido do formulário Admin, mas **ainda não é
incrementado automaticamente**. Não há CAS, ETag, idempotência ou controle de
concorrência nesta etapa. O serializer atual de veículos não publica nem aceita
alteração desse campo, preservando o contrato anterior.

ImageField e metadados não provam que bytes foram decodificados, sanitizados
ou regravados. Sem serviço de entrada, não se deve chamar `.save()` de arquivos
com dados recebidos de clientes. O processamento e a validação do conteúdo
serão implementados e testados depois.

## Configuração e armazenamento

Alias: `STORAGES["vehicle_images"]`, resolvido por callable nos ImageFields.
Foram preservados os aliases `default` e `staticfiles` com os backends padrão
do Django. O alias de imagens pode ser trocado na configuração, com reinício
do processo, sem mudar as regras de domínio nem gerar migration por troca de ambiente.

Local padrão: `backend/media/private/vehicle_images/`, substituível pela variável
`VEHICLE_IMAGE_ROOT`. O `.gitignore` já ignorava `media/`; foi confirmado com
`git check-ignore backend/media/private/vehicle_images/probe.jpg`.

`PrivateFileSystemStorage.url()` recusa URLs públicas. Não foram criados
`MEDIA_URL`, rotas `static(...)`, endpoints de upload ou entrega, nem previews
no Admin. Isso não substitui a configuração privada de um futuro proxy/bucket.

Cada chave usa UUID da imagem, UUID aleatório por arquivo e nome fixo mestre
ou miniatura, por exemplo `vehicle-images/<uuid>/<uuid>/master.jpg`.
O nome/extensão do cliente é ignorado, e as chaves mantêm barras POSIX no Windows.
Não há sobrescrita determinística da chave anterior ao gerar uma nova versão.

O storage local configura permissões POSIX 0600 para arquivos e 0700 para
diretórios novos. No Windows, as ACLs NTFS dependem do ambiente e precisam de
verificação operacional; esses valores não implementam isolamento de processos.

Política em `settings.VEHICLE_IMAGE_POLICY`:

| Chave | Valor inicial | Variável de ambiente, quando aplicável |
| --- | --- | --- |
| `max_images_per_vehicle` | 30 | `VEHICLE_IMAGE_MAX_COUNT` |
| `max_upload_bytes` | 20 MiB | `VEHICLE_IMAGE_MAX_UPLOAD_BYTES` |
| `max_pixels` | 50.000.000 | `VEHICLE_IMAGE_MAX_PIXELS` |
| `max_input_side` | 8192 | `VEHICLE_IMAGE_MAX_INPUT_SIDE` |
| `input_formats` | JPEG, PNG, WebP | Configuração Django central |
| `max_webp_frames` | 1 (estático) | Configuração Django central |
| `output_format` | JPEG | Configuração Django central; contrato atual restringe saída JPEG |
| `max_output_side` | 2560 | `VEHICLE_IMAGE_MAX_OUTPUT_SIDE` |
| `jpeg_quality` | 85 | `VEHICLE_IMAGE_JPEG_QUALITY` |
| `max_thumbnail_side` | 480 | `VEHICLE_IMAGE_MAX_THUMBNAIL_SIDE` |
| `store_quota_bytes` | 5 GiB | `VEHICLE_IMAGE_STORE_QUOTA_BYTES` |

Esses valores são **configuração preparada, não limites de upload já aplicados**.
Não há cota individual no modelo Store nem contador de uso nesta etapa.
Animação, pixels, bytes, quota, EXIF e saída JPEG serão efetivamente controlados
pelo serviço futuro, que descartará os originais recebidos.

## Integridade, Admin e exclusão

O VehicleAdmin mantém `images_version` somente para leitura. Com imagens,
também torna `store` somente leitura e revalida a transferência em `save_model`,
mesmo para chamada direta ou formulário anteriormente aberto. Sem imagens,
transferência, edição e exclusão seguem o comportamento anterior.

VehicleImage não é registrado no Admin e não há inline de imagens. Não há
mecanismo administrativo de upload, substituição, capa ou reordenação.

Como a limpeza persistente ainda não existe, o sinal `pre_delete` de VehicleImage
levanta `ProtectedError`. Ele cobre exclusão de instância, queryset e cascata de
Vehicle. Não executa operações no storage. No Admin, remoção individual e em
lote de veículos com imagens fica bloqueada; uma seleção mista não é removida
parcialmente. A API mantém a autorização manager e retorna HTTP 400 com mensagem
de indisponibilidade. Um savepoint próprio evita invalidar uma transação externa.

O `CASCADE` define o relacionamento definitivo, mas **a remoção em cascata está
temporariamente indisponível quando há imagens**. Não existe fila de limpeza,
worker, tarefa de exclusão ou reconciliação implementada. A barreira deverá ser
substituída pelo registro transacional de tarefas duráveis, somente depois de
testar execução, retries, rollback e exclusões em lote.

Caminhos internos a proteger nas próximas etapas: serviços de galeria, Admin,
importadores, `save()` de instância antiga, `QuerySet.update()`, `bulk_update`,
substituição de FieldFile, operações diretas no Storage e scripts de manutenção.
Raw SQL e acesso direto ao disco são operações confiáveis e não passam pelos
sinais. As checagens administrativas atuais não são uma implementação de
concorrência para uploads futuros.

## Dependência e segurança verificada

Somente Pillow foi acrescentado:

- `requirements.txt`: `Pillow>=13.0.0,<14.0`.
- `requirements-lock.txt`: `Pillow==13.0.0`.
- Instalação: `.\.venv\Scripts\python.exe -m pip install --no-deps --only-binary=:all: Pillow==13.0.0`, na raiz.
- Wheel CPython 3.13/Windows x64 instalado, sem atualização de outras dependências.
- Python exigido >=3.11; ambiente atual 3.13.1.
- Consultas em 27/11/2026: PyPI `vulnerabilities: []`; OSV `{}` para Pillow 13.0.0.

Fontes: [PyPI](https://pypi.org/project/pillow/13.0.0/),
[metadados PyPI](https://pypi.org/pypi/pillow/json),
[notas de segurança da versão](https://pillow.readthedocs.io/en/stable/releasenotes/13.0.0.html)
e [API OSV](https://api.osv.dev/v1/query), consultada para pacote PyPI Pillow,
versão 13.0.0. A consulta direta usou a biblioteca padrão, sem instalar auditor.

A primeira consulta de rede pelo shell foi bloqueada pelo sandbox; a consulta
e a instalação foram repetidas com a autorização de rede correspondente.
Não foram instalados django-storages, boto3, Celery ou Redis.

## Migration e preservação de dados

`backend/crm/migrations/0002_vehicle_image_foundation.py` contém apenas:

1. Inclusão de `Vehicle.images_version`, padrão zero.
2. Criação de VehicleImage, FK, índices e constraints.

Não há transformação ou exclusão dos dados comerciais existentes. A migration
foi gerada por `manage.py makemigrations crm --name vehicle_image_foundation`,
revisada e ajustada junto ao validator de MIME antes de qualquer aplicação no
banco de desenvolvimento.

O teste com MigrationExecutor executa 0001 → 0002 no banco de testes: prepara
usuário, loja, associação, cliente e veículo na versão anterior, compara todos
os campos do veículo e os demais registros após migrar, verifica revisão zero
e testa constraints na tabela realmente migrada. Restaura o esquema ao final.

O banco de desenvolvimento **não foi migrado**. `showmigrations crm` confirmou
`[X] 0001_initial` e `[ ] 0002_vehicle_image_foundation`. Seu hash SHA-256
continua igual ao inicial registrado acima.

Após sua revisão e quando autorizar a aplicação, o comando em `backend/` será:

```powershell
..\.venv\Scripts\python manage.py migrate crm
```

O checkout passa a exigir essa migration antes de usar o servidor com o banco
existente: o modelo já inclui a nova coluna. Não foi iniciado servidor sobre o
banco antigo, nem inserida imagem nele.

## Arquivos criados e modificados

Criados:

- `backend/crm/inventory/image_storage.py`: storage privado e geração de chaves.
- `backend/crm/inventory/image_signals.py`: barreira temporária de exclusão.
- `backend/crm/migrations/0002_vehicle_image_foundation.py`.
- `backend/crm/tests/test_vehicle_images.py`.
- `backend/crm/tests/test_vehicle_image_admin.py`.
- `backend/crm/tests/test_vehicle_image_migrations.py`.
- `docs/ETAPA3.4.2.1.md`: relatório e registro de execução.

Modificados:

- `backend/config/settings.py`: alias, raiz privada e políticas.
- `backend/crm/inventory/models.py`: VehicleImage e images_version.
- `backend/crm/models.py`: descoberta/reexportação do modelo.
- `backend/crm/apps.py`: registro do sinal.
- `backend/crm/admin.py`: controles administrativos.
- `backend/crm/inventory/views.py`: erro seguro para exclusão bloqueada.
- `backend/requirements.txt` e `backend/requirements-lock.txt`: somente Pillow.
- `README.md`: referência ao estado da fundação e à migration manual.

Nenhum arquivo do frontend foi modificado.

## Verificações finais

A suíte completa posterior às correções passou com **179 testes de backend**
em 101,71 segundos; todos os **64 testes de frontend** passaram. Os 51 testes
novos direcionados também passaram. Antes das correções finais, a suíte completa
havia passado com 173 testes. Todos os comandos de verificação final encerraram
com código 0.

| Diretório | Comando executado | Resultado observado |
| --- | --- | --- |
| `backend/` | `..\.venv\Scripts\python -m pytest -q` | Baseline: 128 aprovados; execução anterior à revisão: 173 aprovados; final: **179 aprovados em 101,71 s**. |
| `backend/` | `..\.venv\Scripts\python -m pytest crm/tests/test_vehicle_images.py crm/tests/test_vehicle_image_admin.py crm/tests/test_vehicle_image_migrations.py -q` | 51 aprovados após as correções, incluindo migration em banco isolado. |
| `backend/` | `..\.venv\Scripts\python manage.py check` | `System check identified no issues (0 silenced).` |
| `backend/` | `..\.venv\Scripts\python manage.py makemigrations --check --dry-run` | `No changes detected`: modelos e migration 0002 estão sincronizados. |
| `backend/` | `..\.venv\Scripts\python -m pip check` | `No broken requirements found.` |
| `backend/` | `..\.venv\Scripts\python manage.py showmigrations crm` | 0001 aplicada e 0002 ainda não aplicada ao banco de desenvolvimento. |
| `frontend/` | `npm run test` | 64 testes aprovados, tanto no baseline quanto na verificação posterior. |
| `frontend/` | `npm run lint` | Aprovado sem erros ou avisos do ESLint. |
| `frontend/` | `npm run build` | TypeScript e Vite aprovados; 1609 módulos transformados. |
| Raiz | `git diff --check` | Aprovado, sem erros de whitespace; Git informa futura conversão LF → CRLF conforme configuração local. |
| Raiz | `git --no-optional-locks status --short --branch --untracked-files=all` | Somente os arquivos da entrega alterados/novos; sem descarte de mudanças prévias. |
| Raiz | `Get-FileHash -LiteralPath backend/db.sqlite3 -Algorithm SHA256` | Mesmo hash antes e após a implementação e testes. |

Nenhuma aplicação de migration no banco de desenvolvimento foi executada. Os
artefatos de teste e build permanecem nos locais já ignorados pelo Git. A
verificação frontend ocorreu antes das últimas correções exclusivas de backend;
nenhum arquivo ou dependência frontend mudou durante a entrega.

## Revisão independente e decisões

Foi realizada uma revisão estática de contexto independente, sem mudanças de
arquivo pelo revisor. Nenhum achado crítico. Os dois achados importantes foram
tratados em uma rodada de correção com testes que falharam antes do ajuste:

1. ImageField/CharField não editáveis podiam aceitar strings vazias. Foram
   acrescentados seis casos de teste (banco e `full_clean`) e a constraint
   `vehicle_image_required_assets` na única migration ainda não aplicada.
2. A política precisava expressar WebP estático: `max_webp_frames=1` foi
   acrescentado à configuração central e ao teste de valores aprovados.

Os sete casos dessa rodada falharam antes das correções e passaram depois;
o conjunto novo completo passou com 51 casos. A migration também testa os três
campos vazios no esquema efetivamente aplicado em banco isolado.

Decisões de escopo mantidas: trabalhar no checkout solicitado sem alterar Git;
preservar os limites aprovados sem ativar processamento; impedir exclusões
que dependem de limpeza persistente; não tratar controles futuros como ativos.

Duas sugestões menores foram registradas, sem mudança adicional de produto:

- Fortalecer a asserção de contrato da API com uma lista fixa de campos ou
  ausência explícita de campos de galeria. Atualmente o teste compara respostas
  antes/depois de anexar metadados; o serializer existente tem lista explícita
  de campos e não foi alterado nesta entrega.
- Otimizar as consultas na confirmação de exclusão em lote do Admin: a
  verificação atual chama `images.exists()` por veículo. Não afeta consultas
  ou paginação do estoque React.

Itens futuros julgados fora do escopo: escritores transacionais da galeria,
incremento de revisão, idempotência, quota, autorização de entrega, sanitização,
limpeza recuperável e testes com fornecedor S3 real. A barreira mantém as
exclusões indisponíveis enquanto essas garantias ainda não existem.

O Admin e o `ModelSerializer.update` atual do DRF salvam a instância completa
de Vehicle. Antes de existir o primeiro escritor concorrente de galeria, esses
caminhos deverão preservar a revisão corrente, e a proteção de transferência
deverá ser serializada com a criação da primeira imagem. Isso não está
implementado nem anunciado como controle concorrente nesta fundação.

## Validação manual após autorização da migration

1. Com o servidor parado e uma cópia de segurança do banco, revisar a migration
   e aplicar o comando acima. Conferir `showmigrations crm` com 0002 aplicada.
2. Entrar no React e conferir cadastro, edição, status, filtros e paginação.
   Não deve aparecer nenhuma nova interface de imagens.
3. No Admin, conferir transferência e exclusão de um veículo sem imagens.
4. Em banco descartável, preparar metadados de VehicleImage por código confiável:
   conferir revisão somente leitura, loja somente leitura e exclusões bloqueadas.
   Não há formulário para carregar arquivos nem promoção automática de capa.
5. Confirmar ausência de VehicleImage/inline no Admin, 404 nas rotas de mídia
   e ausência de URL pública no storage. Verificar permissões/ACLs da raiz privada.
6. Não usar arquivos reais de clientes para testar o modelo: o processador seguro
   ainda não existe. Os testes automatizados usam arquivos temporários isolados.

## Limitações e preparação para 3.4.2.2

- Aprovar a entrega antes de iniciar outra etapa.
- Definir e implementar o pipeline limitado de JPEG/PNG/WebP estático, identificação
  real por conteúdo, verificação + decodificação, orientação EXIF, remoção de
  metadados, saída JPEG, miniatura e descarte do original.
- Validar a configuração e aplicar os limites aprovados, incluindo soma de bytes
  armazenados e cota por loja. Configuração individual será uma evolução própria.
- Isolar processamento e medir picos de CPU/memória com fotos de 50 MP; não
  multiplicar buffers grandes por uploads concorrentes sem orçamento de recursos.
- Criar serviço transacional para capa, posição e revisão; adaptar todos os
  caminhos que salvam Vehicle para não sobrescrever uma revisão de galeria antiga.
- Implementar concorrência e idempotência, sem confiar em `select_for_update`
  no SQLite como se oferecesse bloqueio de linha.
- Projetar tarefas persistentes de limpeza e reconciliação antes de liberar
  exclusões. Não retirar a barreira atual antes de provar recuperação de falhas.
- Storage privado não representa autorização por loja para arquivos: a entrega
  autenticada e a permissão dos futuros endpoints ainda precisarão ser implementadas.
- Não há object storage, serviços externos, upload, entrega, processamento,
  gerenciamento de galeria ou alterações no frontend nesta entrega.
