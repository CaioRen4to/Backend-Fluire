BEGIN;
CREATE SCHEMA IF NOT EXISTS automacoes;
REVOKE ALL ON SCHEMA automacoes FROM PUBLIC;
CREATE TABLE IF NOT EXISTS automacoes.cobranca_envios (
    id uuid PRIMARY KEY,
    mensalidade_id bigint NOT NULL UNIQUE REFERENCES public.mensalidades(id),
    data_referencia date NOT NULL,
    execution_id varchar(128) NOT NULL,
    status varchar(32) NOT NULL DEFAULT 'reservado'
        CHECK (status IN ('reservado', 'aceito_pela_api')),
    evolution_message_id varchar(255),
    criado_em timestamptz NOT NULL DEFAULT now(),
    atualizado_em timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON automacoes.cobranca_envios FROM PUBLIC;
COMMIT;
