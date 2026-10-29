-- Migration: Vincular public.frequencias diretamente a public.turmas (turma_id)
-- Data: 2026-10-23
-- Referência: ADR-002-Arquitetura-Turmas-e-Recorrencia

BEGIN;

-- 1. Adiciona turma_id na tabela public.frequencias
ALTER TABLE public.frequencias
    ADD COLUMN IF NOT EXISTS turma_id INTEGER NULL REFERENCES public.turmas(id) ON DELETE CASCADE;

-- 2. Torna aula_id anulável para que a chamada possa ser registrada diretamente pela turma
ALTER TABLE public.frequencias
    ALTER COLUMN aula_id DROP NOT NULL;

-- 3. Garante que pelo menos turma_id ou aula_id seja informado
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_frequencias_turma_ou_aula'
    ) THEN
        ALTER TABLE public.frequencias
            ADD CONSTRAINT chk_frequencias_turma_ou_aula
            CHECK (turma_id IS NOT NULL OR aula_id IS NOT NULL);
    END IF;
END $$;

-- 4. Evita duplicidade de frequência do mesmo aluno na mesma turma e data
CREATE UNIQUE INDEX IF NOT EXISTS uq_frequencias_turma_aluno_data
    ON public.frequencias (turma_id, aluno_id, data_presenca)
    WHERE turma_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_frequencias_turma_data
    ON public.frequencias (turma_id, data_presenca);

-- 5. Habilita Row Level Security (RLS) em public.frequencias
ALTER TABLE public.frequencias ENABLE ROW LEVEL SECURITY;

COMMIT;
