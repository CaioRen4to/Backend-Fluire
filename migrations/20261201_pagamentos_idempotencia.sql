-- Idempotencia do registro de pagamentos (cabecalho Idempotency-Key).
-- SQL validado pelo Atlas. Aplicar ANTES de publicar o backend que usa estas colunas.
-- IF NOT EXISTS compara nomes, nao definicoes: rode a verificacao ao final.
-- O indice e criado sem CONCURRENTLY e bloqueia escritas em pagamentos enquanto roda.

BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE public.pagamentos
    ADD COLUMN IF NOT EXISTS idempotency_key uuid,
    ADD COLUMN IF NOT EXISTS idempotency_hash varchar(64);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.pagamentos'::regclass
          AND conname = 'pagamentos_idempotencia_check'
    ) THEN
        ALTER TABLE public.pagamentos
            ADD CONSTRAINT pagamentos_idempotencia_check CHECK (
                (idempotency_key IS NULL) = (idempotency_hash IS NULL)
                AND (idempotency_hash IS NULL OR idempotency_hash ~ '^[0-9a-f]{64}$')
            );
    END IF;
END
$$;

CREATE UNIQUE INDEX IF NOT EXISTS pagamentos_aluno_idempotency_key_uidx
    ON public.pagamentos (aluno_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
COMMIT;

-- VERIFICACAO (somente leitura). Esperado: 2 colunas, 1 constraint validada,
-- 1 indice valido e unico.
-- SELECT column_name, data_type, is_nullable FROM information_schema.columns
-- WHERE table_schema='public' AND table_name='pagamentos'
--   AND column_name IN ('idempotency_key','idempotency_hash');
-- SELECT conname, convalidated, pg_get_constraintdef(oid) FROM pg_constraint
-- WHERE conrelid='public.pagamentos'::regclass AND conname='pagamentos_idempotencia_check';
-- SELECT i.indisvalid, i.indisunique, pg_get_indexdef(i.indexrelid) FROM pg_index i
-- WHERE i.indexrelid=to_regclass('public.pagamentos_aluno_idempotency_key_uidx');

-- ROLLBACK (manual). Antes: voltar o backend. Apaga as chaves gravadas,
-- entao reenvios antigos perdem a protecao.
--
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- DROP INDEX IF EXISTS public.pagamentos_aluno_idempotency_key_uidx;
-- ALTER TABLE public.pagamentos
--     DROP CONSTRAINT IF EXISTS pagamentos_idempotencia_check,
--     DROP COLUMN IF EXISTS idempotency_key,
--     DROP COLUMN IF EXISTS idempotency_hash;
-- COMMIT;
