---
title: "Fluire — Automação de Cobrança por WhatsApp"
type: project-component
status: active-local-ready-for-cloud
updated: 2026-10-24
tags:
  - fluire
  - automacao
  - n8n
  - evolution-api
  - whatsapp
  - cobranca
  - oracle-cloud
---

# Fluire — Automação de Cobrança por WhatsApp

> Projeto: [[Fluire]] | Padrões: [[Padroes-Automacao-e-n8n]] e [[Padroes-Docker-Git-Deploy]] | Decisão: [[ADR-002-Cobranca-WhatsApp-n8n-Evolution-Oracle]] | Correções: [[Bug-Resolvido-Cobranca-WhatsApp-2026-10-24]]

## Estado atual verificado

- Backend Flask, n8n 2.44.6 e Evolution API 2.3.7 funcionam localmente via Docker/host.
- Instância WhatsApp `fluire-local` foi verificada com estado `open`.
- Workflow `Fluire - Cobrança diária WhatsApp`, ID `f2PW7y8qZWk2IEM3`, possui 12 nós e está ativo localmente.
- Agendamento: todos os dias às 08h, timezone `America/Sao_Paulo`.
- Regra atual: somente mensalidades ativas com vencimento exatamente no dia, telefone preenchido e saldo pendente.
- Antes do envio, o backend reserva e revalida a cobrança; aceite e falha ambígua são registrados.
- A Evolution envia a logo oficial como `imageMessage` e a cobrança como legenda UTF-8.
- O workflow usa URLs por variáveis (`FLUIRE_BACKEND_URL` e `EVOLUTION_API_URL`), portáveis entre local e Oracle.

## Evidências

- Uma mensagem de cobrança foi aceita pela Evolution e registrada como `aceito_pela_api` no backend.
- Uma prévia com logo foi aceita como `imageMessage` pela Evolution.
- A suíte completa executou 62 testes com resultado OK.
- O Compose de Oracle passou em `docker compose ... config --quiet`.
- A imagem `backend-fluire:oracle-ready` foi construída e respondeu HTTP 200 no `/health`.
- n8n alcançou backend e Evolution de dentro do contêiner.

## Arquivos oficiais no backend

- `artifacts/Fluire-cobranca-diaria-n8n.json`
- `docs/cobrancas_automacao.md`
- `docs/mensagem_cobranca_whatsapp.md`
- `Dockerfile`
- `compose.oracle.yml`
- `.env.oracle.example`
- `deployment/Caddyfile`
- `deployment/ORACLE_CLOUD.md`

## Segurança e operação

- Não guardar credenciais no Obsidian ou no Git.
- Substituir a chave PIX demonstrativa pela oficial antes da produção.
- Não manter workflow local e Oracle ativos simultaneamente.
- `aceito_pela_api` comprova aceite da Evolution, não entrega ou leitura no WhatsApp.
- Se o servidor ficar indisponível durante todo o dia do vencimento, a regra atual não recupera a cobrança em dias posteriores.

## Próxima etapa — implantação completa na Oracle Cloud

> Objetivo: deixar backend, n8n e Evolution ativos 24 horas por dia e executar a cobrança diariamente às 08h em `America/Sao_Paulo`. Este roteiro ainda não foi executado na Oracle.

### Regra funcional que será colocada em produção

- O agendamento roda todos os dias às 08h.
- O backend retorna somente mensalidades cujo vencimento é exatamente o dia corrente.
- O aluno precisa ter telefone preenchido e saldo pendente.
- O backend reserva e revalida a mensalidade imediatamente antes do WhatsApp.
- Pagamento confirmado antes da revalidação impede o envio.
- O envio inclui a logo Fluire e a legenda UTF-8.
- Se o servidor ficar indisponível durante todo o dia do vencimento, a regra atual não recupera a cobrança no dia seguinte.

### Fase 0 — preparar sem interromper o ambiente local

1. Não desativar ainda o workflow local.
2. Confirmar acesso ao repositório privado do backend e ao frontend que contém `logo-fluire.png`.
3. Separar um domínio próprio e três subdomínios:
   - `n8n.seudominio.com.br`
   - `evolution.seudominio.com.br`
   - `api.seudominio.com.br`
4. Separar a chave SSH da Oracle e guardar uma cópia segura.
5. Fazer backup do banco principal e dos volumes locais de n8n/Evolution.
6. Não copiar `.env`, senhas, API keys ou tokens para Git/Obsidian.

### Fase 1 — criar a VM Oracle

1. Entrar no Oracle Cloud Console.
2. Abrir **Compute → Instances → Create instance**.
3. Nome sugerido: `fluire-automacoes-prod`.
4. Escolher a região mais próxima dos usuários e manter todos os recursos no mesmo compartment.
5. Usar Ubuntu LTS x86_64 para máxima compatibilidade com as imagens atuais.
6. Dimensionamento inicial prudente: pelo menos 2 OCPUs, 8–12 GB de RAM e 80–100 GB de disco. Ajustar conforme métricas e custo da conta.
7. Criar ou selecionar uma VCN e uma subnet pública regional.
8. Atribuir IPv4 público à VM.
9. Adicionar a chave SSH pública; baixar e proteger a chave privada se a Oracle gerar uma.
10. Criar a instância e anotar o IP público. Não registrar o IP como segredo no Obsidian.

### Fase 2 — rede e firewall

No Network Security Group ou Security List da subnet:

1. Liberar TCP 80 de `0.0.0.0/0` para validação e redirecionamento HTTP.
2. Liberar TCP 443 de `0.0.0.0/0` para HTTPS.
3. Liberar TCP 22 somente para o IP público administrativo; nunca deixar SSH irrestrito permanentemente.
4. Não liberar publicamente 5000, 5432, 5678, 6379 ou 8080.
5. Manter regra de saída necessária para baixar imagens, certificados e atualizações.
6. Aplicar a mesma política no firewall do Ubuntu. Exemplo, depois de confirmar o IP administrativo:

```bash
sudo ufw allow from SEU_IP_PUBLICO/32 to any port 22 proto tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status verbose
```

### Fase 3 — DNS

No provedor do domínio, criar registros `A` apontando para o IP público da VM:

- `n8n` → IP da VM
- `evolution` → IP da VM
- `api` → IP da VM

Antes de subir o Caddy, confirmar a propagação:

```bash
dig +short n8n.seudominio.com.br
dig +short evolution.seudominio.com.br
dig +short api.seudominio.com.br
```

Os três resultados devem ser o IP público da VM. O Caddy usa as portas 80/443 e emite certificados automaticamente quando DNS e firewall estão corretos.

### Fase 4 — conectar por SSH e instalar Docker

```bash
ssh -i /caminho/chave.pem ubuntu@IP_DA_VM
sudo apt update
sudo apt install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
```

Criar `/etc/apt/sources.list.d/docker.sources` seguindo a documentação oficial do Docker para a versão do Ubuntu instalada. Depois:

```bash
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker run --rm hello-world
sudo docker compose version
```

Opcionalmente adicionar o usuário ao grupo Docker, sabendo que esse grupo concede privilégios equivalentes a root:

```bash
sudo usermod -aG docker "$USER"
```

Sair e entrar novamente no SSH antes de testar `docker ps` sem `sudo`.

### Fase 5 — copiar o projeto

```bash
sudo mkdir -p /opt/fluire
sudo chown "$USER":"$USER" /opt/fluire
cd /opt/fluire
git clone URL_PRIVADA_DO_BACKEND backend-fluire
cd backend-fluire
```

Confirmar a presença de:

- `Dockerfile`
- `compose.oracle.yml`
- `.env.oracle.example`
- `deployment/Caddyfile`
- `deployment/ORACLE_CLOUD.md`
- `artifacts/Fluire-cobranca-diaria-n8n.json`

### Fase 6 — configurar segredos privados

```bash
cp .env.oracle.example .env.oracle
chmod 600 .env.oracle
openssl rand -hex 32
```

Editar `.env.oracle` e preencher:

- `N8N_DOMAIN`, `EVOLUTION_DOMAIN`, `BACKEND_DOMAIN`
- `DATABASE_URL` do banco principal Fluire
- `JSECRET_KEY`
- `N8N_API_KEY`
- `N8N_ENCRYPTION_KEY` — guardar em backup; não trocar depois
- `N8N_DB_PASSWORD`
- `EVOLUTION_API_KEY`
- `EVOLUTION_DB_PASSWORD`
- `EVOLUTION_REDIS_PASSWORD`
- credenciais de e-mail, se usadas

Regras:

- Usar segredos longos e diferentes.
- Nunca enviar `.env.oracle` ao Git.
- Guardar uma cópia criptografada da `N8N_ENCRYPTION_KEY`; sem ela, credenciais n8n restauradas podem ficar ilegíveis.

### Fase 7 — validar antes de iniciar

```bash
docker compose --env-file .env.oracle -f compose.oracle.yml config --quiet
docker compose --env-file .env.oracle -f compose.oracle.yml pull
docker compose --env-file .env.oracle -f compose.oracle.yml build backend
```

Se `config --quiet` falhar, não iniciar os serviços. Corrigir primeiro variáveis ausentes ou sintaxe.

### Fase 8 — iniciar a stack 24/7

```bash
docker compose --env-file .env.oracle -f compose.oracle.yml up -d
docker compose --env-file .env.oracle -f compose.oracle.yml ps
docker compose --env-file .env.oracle -f compose.oracle.yml logs --tail=100 backend n8n evolution caddy
```

O Compose usa `restart: unless-stopped`. Depois de reinicialização da VM ou do Docker, os serviços devem voltar automaticamente.

Verificar:

```bash
curl -I https://api.seudominio.com.br/health
curl -I https://n8n.seudominio.com.br/healthz
curl -I https://evolution.seudominio.com.br/
```

Resultados esperados: HTTPS válido e HTTP 200. PostgreSQL e Redis não devem aceitar conexões públicas.

### Fase 9 — configurar n8n sem ativar ainda

1. Abrir `https://n8n.seudominio.com.br`.
2. Criar o usuário proprietário ou restaurar os dados conforme a estratégia escolhida.
3. Importar `artifacts/Fluire-cobranca-diaria-n8n.json`.
4. Confirmar que o workflow permanece inativo durante a configuração.
5. Conferir as variáveis do contêiner:
   - `FLUIRE_BACKEND_URL=http://backend:5000`
   - `EVOLUTION_API_URL=http://evolution:8080`
   - chaves correspondentes ao backend e Evolution
6. Copiar a logo oficial do frontend:

```bash
docker compose --env-file .env.oracle -f compose.oracle.yml cp /caminho/logo-fluire.png n8n:/home/node/.n8n/logo-fluire.png
docker compose --env-file .env.oracle -f compose.oracle.yml exec -u node n8n sh -c 'test -r /home/node/.n8n/logo-fluire.png && echo LOGO_OK'
```

7. Abrir o workflow e verificar 12 nós, timezone São Paulo e cron `0 8 * * *`.

### Fase 10 — configurar Evolution

1. Abrir `https://evolution.seudominio.com.br`.
2. Autenticar usando a chave privada configurada no servidor.
3. Criar ou restaurar a instância com nome exato `fluire-local`.
4. Conectar o WhatsApp por QR Code.
5. Confirmar `connectionStatus: open`.
6. Não alterar o nome da instância sem atualizar o endpoint do workflow.

### Fase 11 — teste controlado antes do corte

1. Manter o workflow Oracle inativo.
2. Testar `/health` do backend e a consulta de cobranças usando autenticação, sem imprimir a chave.
3. Confirmar que o n8n alcança `backend:5000` e `evolution:8080` pela rede privada.
4. Executar somente um teste controlado para o contato autorizado.
5. Confirmar que a Evolution retorna `key.id` e que o backend registra `aceito_pela_api`.
6. Confirmar visualmente imagem, acentos, valor, vencimento e chave PIX.
7. Se o resultado for ambíguo, não repetir o envio automaticamente; investigar primeiro.

### Fase 12 — substituir dados demonstrativos

Antes da ativação real:

1. Substituir `financeiro@pix.fluire.invalid` pela chave PIX oficial autorizada.
2. Revisar o texto final com a empresa.
3. Publicar novamente o workflow e verificar que ele continua inativo.
4. Executar os 62 testes do backend na versão que será implantada.

### Fase 13 — corte sem cobrança duplicada

Executar preferencialmente depois da execução local do dia e antes das 07h45 do dia seguinte:

1. Desativar o workflow local.
2. Atualizar a página e confirmar visualmente `active=false` no n8n local.
3. Confirmar que não existe outro processo `npx n8n` ou outro contêiner com o mesmo workflow.
4. No n8n Oracle, revisar novamente cron, timezone, endpoints e instância.
5. Ativar somente o workflow Oracle.
6. Confirmar visualmente `active=true`.
7. Manter o n8n local desligado ou com o workflow inativo.

Nunca manter local e Oracle ativos simultaneamente.

### Fase 14 — garantir a execução de amanhã às 08h

Para executar amanhã:

- Concluir DNS, HTTPS, QR Code, teste e corte antes das 07h45 em `America/Sao_Paulo`.
- Confirmar o relógio do servidor:

```bash
timedatectl
date
docker compose --env-file .env.oracle -f compose.oracle.yml exec n8n date
```

- O host pode usar UTC, mas n8n precisa mostrar `GENERIC_TIMEZONE=America/Sao_Paulo`.
- Às 07h55, confirmar que backend, n8n, Evolution, bancos, Redis e Caddy estão `Up/healthy`.
- Não executar manualmente o workflow além do teste autorizado.
- Após as 08h, verificar a execução do n8n e os registros de aceite/falha sem reenviar mensagens.

### Fase 15 — monitoramento e backups

Diariamente:

- Verificar workflow com erro no n8n.
- Verificar se `fluire-local` continua `open`.
- Monitorar espaço em disco, memória e reinícios de contêineres.

Backups devem incluir:

- Banco principal Fluire/Supabase.
- `n8n_postgres_data` e `n8n_data`.
- `evolution_postgres_data`, `evolution_instances` e `evolution_redis_data`.
- `.env.oracle` e `N8N_ENCRYPTION_KEY` em armazenamento criptografado fora da VM.

Testar restauração periodicamente; backup não testado não é garantia de recuperação.

### Fase 16 — rollback

Se houver falha antes das 08h:

1. Desativar o workflow Oracle.
2. Corrigir o serviço sem disparar manualmente.
3. Se necessário, reativar temporariamente o local somente depois de comprovar que Oracle está inativo.

Se houver resultado ambíguo depois de uma tentativa de envio:

1. Não repetir o envio.
2. Consultar execução n8n, backend e Evolution.
3. Preservar `falha_ambigua` para investigação.
4. Registrar o incidente no Obsidian em `03-Decisoes-e-Bugs`.

### Checklist de aceite da produção

- [ ] VM, IP público e acesso SSH funcionando.
- [ ] Somente portas 80/443 públicas; SSH restrito.
- [ ] DNS dos três subdomínios propagado.
- [ ] HTTPS válido no Caddy.
- [ ] Todos os contêineres `Up/healthy`.
- [ ] Segredos diferentes e fora do Git/Obsidian.
- [ ] n8n com 12 nós, cron 08h e timezone São Paulo.
- [ ] Logo legível no volume do n8n.
- [ ] Evolution `fluire-local` em `open`.
- [ ] Teste controlado confirmado.
- [ ] PIX demonstrativo substituído.
- [ ] Workflow local inativo.
- [ ] Workflow Oracle ativo.
- [ ] Backup e monitoramento configurados.
- [ ] Primeira execução das 08h auditada sem reenvio cego.

### Referências oficiais consultadas em 2026-10-24

- Oracle — Creating an Instance: `https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/launchinginstance.htm`
- Oracle — Networking Security: `https://docs.oracle.com/en-us/iaas/Content/Security/Reference/networking_security.htm`
- Oracle — Security Rules: `https://docs.oracle.com/en-us/iaas/Content/Network/Concepts/securityrules.htm`
- Docker — Install Engine on Ubuntu: `https://docs.docker.com/engine/install/ubuntu/`
- Docker — Compose plugin: `https://docs.docker.com/compose/install/linux/`
