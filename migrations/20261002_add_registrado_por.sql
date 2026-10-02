-- Migration: Adicionar coluna registrado_por à tabela lancamentos_avulsos
-- Data: 2026-10-02
-- Motivo: O INSERT em FinanceiroModel.criar_lancamento() referencia a coluna
--         registrado_por que não existia na tabela, causando:
--         psycopg2.errors.UndefinedColumn: column "registrado_por" of relation
--         "lancamentos_avulsos" does not exist

BEGIN;

ALTER TABLE public.lancamentos_avulsos
    ADD COLUMN IF NOT EXISTS registrado_por INTEGER REFERENCES public.usuarios(id);

COMMIT;
