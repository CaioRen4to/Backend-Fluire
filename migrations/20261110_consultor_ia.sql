-- Execute manually with the migration role; this file is never applied at startup.
-- One installation represents one studio. created_by is audit, not tenant isolation.
BEGIN;

CREATE TABLE IF NOT EXISTS public.consultor_propostas (
    id UUID PRIMARY KEY,
    usuario_id BIGINT NOT NULL REFERENCES public.usuarios(id),
    tipo_acao VARCHAR(50) NOT NULL DEFAULT 'cadastrar_alunos',
    alunos JSONB,
    dados_proposta JSONB,
    explicacao_humana TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expira_em TIMESTAMPTZ NOT NULL DEFAULT NOW() + INTERVAL '15 minutes',
    confirmado_em TIMESTAMPTZ,
    dados_confirmados JSONB,
    resultado JSONB
);

CREATE INDEX IF NOT EXISTS consultor_propostas_usuario_expiracao_idx
    ON public.consultor_propostas (usuario_id, expira_em);

-- Internal backend table. No anon/authenticated PostgREST policies are created.
ALTER TABLE public.consultor_propostas ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.consultor_propostas FROM PUBLIC;

COMMIT;
