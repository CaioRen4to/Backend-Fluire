---
title: "ADR-002 — Cobrança WhatsApp com n8n, Evolution e Oracle Cloud"
type: adr
status: accepted
updated: 2026-10-24
tags:
  - adr
  - fluire
  - n8n
  - evolution-api
  - oracle-cloud
  - cobranca
---

# ADR-002 — Cobrança WhatsApp com n8n, Evolution e Oracle Cloud

> Projeto: [[Fluire]] | Componente: [[Fluire-Automacao-Cobranca-WhatsApp]] | MOC: [[00-MOC-Decisoes-e-Bugs]]

## Contexto

O Fluire precisa enviar cobranças automáticas pelo WhatsApp sem duplicidade e sem cobrar mensalidades já pagas.

## Decisão

- Backend Flask é a fonte de verdade financeira.
- n8n agenda e orquestra; não decide elegibilidade sozinho.
- Evolution API 2.3.7 envia a mensagem via instância `fluire-local`.
- Fluxo: listar vencimentos do dia → reservar → revalidar → ler logo → `sendMedia` → registrar aceite ou falha ambígua.
- Uma cobrança é elegível somente no dia exato do vencimento, às 08h em `America/Sao_Paulo`.
- URLs e segredos são variáveis de ambiente; versões dos contêineres são fixadas.
- Produção planejada em Oracle Cloud com Docker Compose, Caddy/HTTPS, PostgreSQL, Redis e volumes persistentes.

## Consequências

- Pagamento confirmado antes da revalidação bloqueia o envio.
- Reserva diária reduz duplicidade concorrente.
- Falha ambígua não gera retry cego.
- Indisponibilidade durante todo o dia do vencimento pode perder aquela cobrança; recuperação segura é melhoria futura.
- Corte local → Oracle exige um único agendador ativo.
