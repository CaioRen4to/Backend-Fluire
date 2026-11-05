---
title: "Bug Resolvido — Cobrança WhatsApp Fluire (2026-10-24)"
type: bug-resolved
status: resolved
updated: 2026-10-24
tags:
  - bug-resolvido
  - fluire
  - n8n
  - evolution-api
  - whatsapp
---

# Bug Resolvido — Cobrança WhatsApp Fluire

> Projeto: [[Fluire]] | Componente: [[Fluire-Automacao-Cobranca-WhatsApp]] | MOC: [[00-MOC-Decisoes-e-Bugs]]

## Problemas e correções

1. **Consentimento bloqueava o fluxo:** removido conforme regra de negócio definida pelo proprietário.
2. **`127.0.0.1` dentro do n8n:** substituído primeiro por acesso ao host e depois por URLs parametrizadas para local/Oracle.
3. **Migração diária ausente:** `20261023_cobranca_diaria.sql` aplicada sobre tabela vazia; unicidade passou a `(mensalidade_id, data_referencia)`.
4. **Resultado ambíguo da Evolution:** revalidação consumível, aceite idempotente e estado `falha_ambigua`; sem retry cego.
5. **Telefone brasileiro:** normalização com prefixo `55` quando necessário.
6. **Acentos apareciam como `?`:** payload publicado e enviado explicitamente em UTF-8.
7. **Imagem rejeitada:** Evolution 2.3.7 exige base64 puro; prefixo data URL removido. Prévia posterior aceita como `imageMessage`.
8. **Logo fora do n8n:** logo oficial copiada para volume persistente e lida pelo nó `Ler logo Fluire`.
9. **Duas instâncias n8n na porta 5678:** processo `npx n8n` duplicado encerrado; contêiner persistente preservado.
10. **Infra não portável:** criados Dockerfile, Compose Oracle, Caddyfile, exemplo de ambiente e guia de corte.

## Verificação

- 62 testes do backend: OK.
- Workflow ativo: 12 nós.
- Backend, n8n e Evolution: HTTP 200.
- Instância WhatsApp: `open`.
- Compose Oracle: configuração válida.
- Imagem de produção do backend: build e healthcheck OK.

## Limites

- Aceite pela API não comprova entrega/leitura.
- Chave PIX continua demonstrativa até substituição autorizada.
- Nenhum segredo ou telefone completo foi registrado nesta memória.
