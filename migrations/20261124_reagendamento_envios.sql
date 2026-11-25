BEGIN;

CREATE SCHEMA IF NOT EXISTS automacoes;
REVOKE ALL ON SCHEMA automacoes FROM PUBLIC;

CREATE TABLE IF NOT EXISTS automacoes.reagendamento_envios (
    id uuid PRIMARY KEY,
    turma_aluno_id bigint NOT NULL,
    aluno_id bigint NOT NULL,
    data_aula date NOT NULL,
    expira_em timestamptz NOT NULL,
    execution_id varchar(128) NOT NULL,
    status text NOT NULL DEFAULT 'reservado'
        CHECK (status IN ('reservado', 'autorizado', 'enviado', 'incerto')),
    message_id varchar(255),
    reservado_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    autorizado_em timestamptz,
    concluido_em timestamptz,
    UNIQUE (turma_aluno_id, data_aula),
    CHECK ((status = 'enviado') = (message_id IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS automacoes.reagendamento_consumos (
    turma_aluno_id bigint NOT NULL,
    inicio_original timestamptz NOT NULL,
    consumido_em timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (turma_aluno_id, inicio_original)
);

CREATE OR REPLACE VIEW automacoes.reagendamento_envios_para_revisao AS
SELECT id, turma_aluno_id, data_aula, status, autorizado_em, concluido_em
FROM automacoes.reagendamento_envios
WHERE status = 'incerto'
   OR (status = 'autorizado' AND autorizado_em <= now() - interval '10 minutes');

REVOKE ALL ON automacoes.reagendamento_envios_para_revisao FROM PUBLIC;
REVOKE ALL ON automacoes.reagendamento_envios FROM PUBLIC;
REVOKE ALL ON automacoes.reagendamento_consumos FROM PUBLIC;
COMMIT;
