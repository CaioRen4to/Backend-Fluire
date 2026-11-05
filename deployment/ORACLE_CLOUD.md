# Implantação das automações Fluire na Oracle Cloud

Este material prepara a implantação, mas não cria recursos na Oracle Cloud.

## Componentes

- `backend`: Flask servido por Gunicorn.
- `n8n`: versão 2.44.6, banco PostgreSQL e volume persistente.
- `evolution`: versão 2.3.7, PostgreSQL, Redis e volume de instâncias.
- `caddy`: HTTPS automático e proxy para os três serviços públicos.
- Rede `private`: bancos e Redis sem exposição externa.

## Pré-requisitos

1. VM Linux com Docker Engine e Docker Compose v2.
2. Portas públicas 80 e 443 liberadas; SSH restrito ao IP administrativo.
3. Três registros DNS apontando para a VM: n8n, Evolution e backend.
4. Uma cópia privada deste repositório na VM.
5. Backup do banco principal da Fluire e dos volumes locais antes da migração.

## Preparação

1. Copiar `.env.oracle.example` para `.env.oracle`.
2. Preencher domínios, `DATABASE_URL` e segredos novos. Nunca versionar `.env.oracle`.
3. Validar sem iniciar:

   `docker compose --env-file .env.oracle -f compose.oracle.yml config`

4. Construir o backend:

   `docker compose --env-file .env.oracle -f compose.oracle.yml build backend`

5. Subir inicialmente com o workflow local ainda ativo somente para configurar contas:

   `docker compose --env-file .env.oracle -f compose.oracle.yml up -d`

## n8n e logo

1. Abrir o domínio do n8n e concluir o usuário proprietário.
2. Importar `artifacts/Fluire-cobranca-diaria-n8n.json` mantendo-o inativo.
3. Copiar `logo-fluire.png` do frontend oficial para o contêiner:

   `docker compose --env-file .env.oracle -f compose.oracle.yml cp ./logo-fluire.png n8n:/home/node/.n8n/logo-fluire.png`

4. Confirmar que o arquivo pode ser lido pelo usuário `node`.
5. Manter `N8N_ENCRYPTION_KEY` fixa e incluí-la no backup seguro.

## Evolution

1. Abrir o domínio da Evolution e criar ou restaurar a instância `fluire-local`.
2. Reconectar o WhatsApp por QR Code se a sessão local não for restaurada.
3. Confirmar `connectionStatus: open` antes de qualquer teste.

## Corte sem duplicidade

1. Deixar o workflow da Oracle inativo.
2. Executar um teste controlado com o contato autorizado.
3. Desativar o workflow local e confirmar que ele ficou inativo.
4. Só então ativar a versão da Oracle.
5. Nunca manter os dois agendadores ativos ao mesmo tempo.

## Verificações finais

- Horário e timezone: `America/Sao_Paulo`, execução diária às 08h.
- Backend retorna somente mensalidades com vencimento exatamente no dia e saldo pendente.
- Reserva, revalidação, envio com logo, aceite e falha ambígua funcionam.
- Chave PIX demonstrativa foi substituída pela chave oficial antes da produção.
- Backups automáticos cobrem os bancos e todos os volumes nomeados.
- Alertas monitoram falhas do n8n, desconexão do WhatsApp e indisponibilidade do backend.
