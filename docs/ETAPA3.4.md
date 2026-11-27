# Etapa 3.4 — Gerenciamento de imagens

Em execução. Relatório consolidado e registro das decisões desta entrega.
Especificação: pedido completo fornecido pelo usuário na conversa. Nenhum commit,
push ou deploy autorizado. Preservar relatório e arquivos da fundação 3.4.2.1.

## Plano de execução e progresso

- [x] Diagnóstico: HEAD 93bcd50, alterações locais somente da fundação anterior;
  baseline backend 179 testes / frontend 64 testes aprovados nesta sessão.
- [ ] Processamento com limites efetivos, saída nova JPEG e miniaturas.
- [ ] Modelos auxiliares, quota individual, revisão e idempotência persistente.
- [ ] Serviços transacionais, API privada, proteção de requisições e limpeza.
- [ ] Concorrência real e falhas de storage em testes isolados.
- [ ] Interface de upload, galeria e integração ao estoque.
- [ ] Backup verificável, migrations isoladas e aplicação no desenvolvimento.
- [ ] Validação real no navegador em ambiente isolado.
- [ ] Auditoria, revisão independente e verificações finais.

## Contrato coordenado entre backend e frontend

Galeria: `vehicle`, `revision`, `count`, `can_manage`, `images`, `limits` e `usage`.
Cada imagem publica id, vehicle, is_cover, position, width, height, byte_size,
content_type, sha256, created_at, master_url e thumbnail_url. Nunca publica chaves.
ETag: `"vehicle-<id>-images-<revision>"`. Todas as escritas requerem If-Match;
upload também requer Idempotency-Key. POST retorna 201 ou 200 em replay; demais
alterações retornam 200 com a galeria atual. Conteúdo privado aceita GET/HEAD.
O resumo do estoque acrescenta somente `images_count` e `cover_image` de leitura.

## Decisões de execução

- Continuar no workspace compartilhado, preservando todas as mudanças locais,
  sem mudar branch ou criar commits. O usuário autorizou a execução completa.
- Jobs independentes de processamento e frontend possuem arquivos próprios;
  integração transacional/API e migrations ficam com o coordenador.
- Cota lógica por loja: bytes da mestre + miniatura; arquivos temporários e
  exclusões pendentes são monitorados separadamente.
- SQLite: escritas condicionais de revisão, transações curtas e retries limitados
  apenas de transações abortadas por contenção; não repetir uploads cegamente.
- A barreira de exclusão da fundação só será substituída com outbox transacional
  e testes de recuperação. Originais não serão retidos após processamento.
