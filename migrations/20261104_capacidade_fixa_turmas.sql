-- Fixa em cinco alunos a capacidade de todas as turmas existentes e futuras.
BEGIN;

UPDATE public.turmas
SET capacidade_maxima = 5
WHERE capacidade_maxima <> 5;

ALTER TABLE public.turmas
    ALTER COLUMN capacidade_maxima SET DEFAULT 5;

ALTER TABLE public.turmas
    DROP CONSTRAINT IF EXISTS turmas_capacidade_maxima_check;

ALTER TABLE public.turmas
    DROP CONSTRAINT IF EXISTS chk_turmas_capacidade_fixa;

ALTER TABLE public.turmas
    ADD CONSTRAINT chk_turmas_capacidade_fixa CHECK (capacidade_maxima = 5);

COMMIT;
