BEGIN;
-- Pré-condição obrigatória: 20261001_cobranca_envios.sql aplicada integralmente.
-- Se o esquema divergir, abortar sem remover uma unicidade desconhecida.
DO $$
BEGIN
    IF to_regclass('automacoes.cobranca_envios') IS NULL OR NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = to_regclass('automacoes.cobranca_envios')
          AND conname = 'cobranca_envios_mensalidade_id_key'
          AND pg_get_constraintdef(oid) = 'UNIQUE (mensalidade_id)'
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = to_regclass('automacoes.cobranca_envios')
          AND conname = 'cobranca_envios_status_check' AND contype = 'c'
    ) THEN
        RAISE EXCEPTION 'Esquema base de cobranca_envios divergente; verificar migration 20261001';
    END IF;
END $$;
-- DDL transacional: falha na criação da nova UNIQUE restaura a constraint antiga.
ALTER TABLE automacoes.cobranca_envios
    ADD CONSTRAINT cobranca_envios_mensalidade_data_key UNIQUE (mensalidade_id, data_referencia);
ALTER TABLE automacoes.cobranca_envios
    DROP CONSTRAINT cobranca_envios_mensalidade_id_key;
ALTER TABLE automacoes.cobranca_envios
    DROP CONSTRAINT cobranca_envios_status_check;
ALTER TABLE automacoes.cobranca_envios
    ADD CONSTRAINT cobranca_envios_status_check
    CHECK (status IN ('reservado', 'autorizado', 'aceito_pela_api', 'inelegivel', 'falha_ambigua'));
ALTER TABLE automacoes.cobranca_envios
    ADD COLUMN motivo_falha varchar(64);
COMMIT;
