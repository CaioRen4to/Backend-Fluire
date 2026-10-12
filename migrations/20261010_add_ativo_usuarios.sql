-- Migration: Adicionar coluna ativo na tabela usuarios
-- Data: 2026-10-10
-- Motivo: Suporte a soft delete (desativação de usuários em vez de remoção física)

BEGIN;

ALTER TABLE public.usuarios
    ADD COLUMN IF NOT EXISTS ativo BOOLEAN NOT NULL DEFAULT TRUE;

COMMIT;
