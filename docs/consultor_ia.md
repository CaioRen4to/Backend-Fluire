# FluirIA — Assistente Inteligente do Estúdio Fluire

A **FluirIA** atua como assistente inteligente integrada ao estúdio de Pilates para **Alunos**, **Turmas**, **Agenda**, **Financeiro**, **Relatórios** e **Dúvidas do sistema**. O modelo de linguagem/visão recebe texto ou foto e estrutura propostas de ação; ele nunca executa alterações nem exibe dados internos do estúdio sem antes gerar uma proposta (`public.consultor_propostas`) e receber a confirmação explícita do administrador autenticado (`POST /consultor/confirmacoes`). Todas as explicações apresentadas ao usuário são em linguagem simples e cotidiana do estúdio, sem jargões técnicos de TI.

## Escopo de Ações Suportadas (`tipo_acao`)

1. **Alunos:** `cadastrar_alunos` (via texto, lista ou foto), `atualizar_aluno`, `remover_aluno`, `consultar_alunos`.
2. **Turmas e Agenda:** `consultar_turmas`, `consultar_agenda` (por data), `criar_turma`, `atualizar_turma`, `remover_turma`.
3. **Financeiro:** `consultar_financeiro` (`mensalidades`, `planos`, `resumo` do mês), `vincular_plano` (contratação de plano para aluno), `registrar_pagamento` (baixa de mensalidade em aberto).
4. **Dúvidas do Sistema (`acao: null`):** responde diretamente no chat sobre o funcionamento do Fluire e organização da agenda, sem acessar dados sensíveis sem autorização.

## Ativação

1. No ambiente Python do backend, instale `pip install -r requirements.txt`. Pillow valida e reencoda as fotos; a ausência dele não impede o backend de iniciar nem o chat de texto, mas fotos retornam 503.
2. Aplique `migrations/20261110_consultor_ia.sql` no PostgreSQL (Supabase). A tabela `public.consultor_propostas` armazena propostas, `tipo_acao`, `dados_proposta`, `explicacao_humana` e recibos auditáveis.
3. Adicione as variáveis de `.env.consultor.example` ao ambiente existente (`CONSULTOR_ENABLED=true` e `NVIDIA_KEY` / `NVIDIA_API_KEY`).
4. Qualquer administrador ativo em `public.usuarios` autenticado via JWT pode utilizar o Consultor IA (opcionalmente, `CONSULTOR_ALLOWED_USER_IDS` pode restringir a IDs específicos).
5. O modelo padrão configurado é `nvidia/nemotron-3.5-super-vl-120b-a12b` (suporte multimodal a texto e imagem via NVIDIA NIM).

## Contrato do frontend

O nome recomendado da chave é `NVIDIA_API_KEY`. O alias `NVIDIA_KEY` também é aceito para configurações existentes. Quando mais de uma chave estiver preenchida, a precedência é `CONSULTOR_API_KEY` > `NVIDIA_API_KEY` > `NVIDIA_KEY`.

`POST /consultor/mensagens`, com Bearer JWT e JSON:

```json
{
  "mensagem": "Prepare o cadastro: Ana Exemplo, ana@example.test, 11987654321",
  "historico": [{"autor": "usuario", "texto": "Vou enviar uma lista."}],
  "imagem": "data:image/jpeg;base64,..."
}
```

`historico` e `imagem` são opcionais. Foto pode vir sem mensagem. A resposta contém `mensagem`, `proposta` (null ou `{id, alunos, expira_em}`) e `uso` (contagens informadas pelo provedor, quando disponíveis). Alunos têm somente `nome`, `email` e `telefone`. Campos faltantes são vazios para preenchimento humano. Uma proposta não cadastra nenhum aluno.

`POST /consultor/confirmacoes`, com Bearer JWT e JSON:

```json
{
  "proposta_id": "uuid-recebido-do-backend",
  "confirmar": true,
  "alunos": [{"nome": "Ana Exemplo", "email": "ana@example.test", "telefone": "11987654321"}]
}
```

O usuário pode corrigir os campos e remover linhas antes de confirmar; não pode acrescentar mais linhas que a proposta original. Campos obrigatórios e formatos são validados novamente no servidor. A resposta é `{mensagem, alunos: [{id, nome, email, telefone}], total}`.

Erros: 400 entrada/campos inválidos; 401 JWT ausente/inválido; 403 acesso negado/inativo; 404 proposta não pertence ao usuário ou não existe; 409 duplicata/conflito; 410 proposta expirada; 413 corpo grande; 429 limite; 502 resposta/provedor inválido; 503 configuração ou infraestrutura indisponível; 504 timeout de IA. Mensagens não expõem erros SQL, payload do provedor ou credenciais.

## Confirmação, transação e repetição

- A proposta pertence ao ID autenticado e expira em 15 minutos. O cliente não escolhe `created_by` nem o usuário executor.
- Confirmação usa bloqueio de linha e um advisory lock comum às importações IA; verifica duplicatas e insere o lote inteiro e o recibo na mesma transação. Uma falha reverte o lote completo.
- Repetir a mesma proposta com os mesmos dados normalizados devolve o recibo anterior. Alterar dados depois de confirmar retorna 409. A verificação de atividade/allowlist continua necessária no replay.
- Email (trim/minúsculas) e telefone (dígitos) repetidos no lote ou já existentes bloqueiam todo o lote; esta versão não atualiza nem mescla alunos existentes.
- **Limite conhecido:** o cadastro manual atual não usa o advisory lock nem tem unicidade garantida verificada nesta tarefa. Cadastro manual concorrente com importação ainda pode criar duplicata. Não foi imposta uma constraint global, pois pode haver dados existentes e regras de telefones compartilhados a decidir.
- Remover registros antigos da tabela faz futuras tentativas dessas propostas retornarem 404, sem reinserir alunos. Defina retenção operacional conforme o estúdio; propostas e recibos contêm dados pessoais. Limpeza não é automática nesta versão.

## Limites e privacidade

- Entrada: 6000 caracteres de mensagem; até 12 itens/12000 caracteres no histórico; até 20 alunos por proposta; corpo HTTP de 8 MB apenas no blueprint novo.
- Foto: JPEG, PNG ou WebP até 5 MB/20 megapixels, uma imagem estática; bytes são verificados e reencodados em JPEG sem EXIF, com dimensão máxima de 2400 pixels. URLs de imagens externas não são buscadas.
- A imagem e o histórico não são gravados pela aplicação. O texto e a imagem enviados são transmitidos ao provedor configurado; propostas e recibos de cadastro ficam no PostgreSQL. Use somente dados que o estúdio tenha autorização para processar nesse serviço.
- Limites de chamadas por endpoint: 10/minuto por usuário e 30/minuto por IP. O limiter atual usa memória por padrão; múltiplos workers exigem `RATELIMIT_STORAGE_URI` compartilhado, como Redis, para um limite agregado. Isso não substitui limites de gasto na conta NVIDIA.
- Timeout do provedor: 5 segundos de conexão/40 segundos de leitura. Sem redirecionamentos ou retries automáticos. Retorno HTTP 202 da NVIDIA é tratado como indisponibilidade; não há polling assíncrono nesta versão.
- Conversa não lê alunos/financeiro do banco nem executa ações além de cadastro após confirmação. O modelo não deve afirmar que consultou dados reais do sistema.

## Verificação local

Os testes em `tests/test_consultor_ia.py` usam mocks de banco e provedor. Rode a suíte com segredos desabilitados e acesso de rede bloqueado, ou em um ambiente de teste dedicado. Testes automatizados não comprovam credencial/modelo habilitados na conta NVIDIA nem a migração aplicada no PostgreSQL real; esses pontos exigem o smoke test de ativação.
