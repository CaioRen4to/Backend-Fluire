-- Migration: Remover tabelas legadas public.aula_alunos e public.aulas e consolidar public.frequencias em turma_id
-- Data: 2026-10-23
-- Referência: ADR-002-Arquitetura-Turmas-e-Recorrencia

BEGIN;

-- 1. Remove a constraint mista e a coluna legada aula_id de public.frequencias
ALTER TABLE public.frequencias
    DROP CONSTRAINT IF EXISTS chk_frequencias_turma_ou_aula,
    DROP CONSTRAINT IF EXISTS fk_frequencias_aula,
    DROP COLUMN IF EXISTS aula_id;

-- 2. Torna turma_id obrigatório em public.frequencias
ALTER TABLE public.frequencias
    ALTER COLUMN turma_id SET NOT NULL;

-- 3. Remove as tabelas legadas public.aula_alunos e public.aulas
DROP TABLE IF EXISTS public.aula_alunos;
DROP TABLE IF EXISTS public.aulas;

COMMIT;
