-- Link curto de reagendamento: /r/<codigo_curto>.
-- Requer 20261124_reagendamento_envios.sql. Aplicar antes do backend que grava estas colunas.
-- Idempotente pelos nomes: nao corrige coluna ou constraint homonima com outra definicao.
-- token_assinado e uma credencial de acesso: nao expor em views, logs ou relatorios.

BEGIN;

-- Falha em vez de enfileirar atras de transacoes abertas; basta reexecutar.
SET LOCAL lock_timeout = '5s';

ALTER TABLE automacoes.reagendamento_envios
    ADD COLUMN IF NOT EXISTS codigo_curto varchar(16),
    ADD COLUMN IF NOT EXISTS token_assinado text;

DO $$
BEGIN
    -- UNIQUE aceita varios NULL, entao os registros antigos continuam validos.
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'automacoes.reagendamento_envios'::regclass
          AND conname = 'reagendamento_envios_codigo_curto_key'
    ) THEN
        ALTER TABLE automacoes.reagendamento_envios
            ADD CONSTRAINT reagendamento_envios_codigo_curto_key UNIQUE (codigo_curto);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'automacoes.reagendamento_envios'::regclass
          AND conname = 'reagendamento_envios_codigo_curto_formato_check'
    ) THEN
        ALTER TABLE automacoes.reagendamento_envios
            ADD CONSTRAINT reagendamento_envios_codigo_curto_formato_check
            CHECK (codigo_curto IS NULL OR codigo_curto ~ '^[A-Za-z0-9_-]{8,16}$');
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'automacoes.reagendamento_envios'::regclass
          AND conname = 'reagendamento_envios_codigo_token_check'
    ) THEN
        ALTER TABLE automacoes.reagendamento_envios
            ADD CONSTRAINT reagendamento_envios_codigo_token_check
            CHECK ((codigo_curto IS NULL) = (token_assinado IS NULL));
    END IF;
END
$$;

REVOKE ALL ON automacoes.reagendamento_envios FROM PUBLIC;

COMMIT;

-- ROLLBACK (manual). Antes: voltar o backend/frontend para a versao sem /r/.
-- ATENCAO: apaga codigos e tokens; links curtos ja enviados deixam de funcionar.
-- DROP COLUMN remove junto a UNIQUE e os dois CHECK.
--
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- ALTER TABLE automacoes.reagendamento_envios
--     DROP COLUMN IF EXISTS codigo_curto,
--     DROP COLUMN IF EXISTS token_assinado;
-- COMMIT;
