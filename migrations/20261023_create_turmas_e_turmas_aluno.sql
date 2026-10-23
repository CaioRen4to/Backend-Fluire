-- Migration: Criar tabelas public.turmas e public.turmas_aluno e vincular public.aulas
-- Data: 2026-10-23
-- Referência: ADR-002-Arquitetura-Turmas-e-Recorrencia
BEGIN;
-- 1. Tabela Mestre de Turmas (Grupos Recorrentes / Pontuais)
CREATE TABLE IF NOT EXISTS public.turmas (
    id SERIAL PRIMARY KEY,
    nome VARCHAR(120) NOT NULL CHECK (length(btrim(nome)) > 0),
    usuario_id INTEGER NOT NULL REFERENCES public.usuarios(id),
    horario_inicio TIME NOT NULL,
    horario_fim TIME NOT NULL,
    tipo_recorrencia VARCHAR(20) NOT NULL DEFAULT 'semanal' CHECK (
        tipo_recorrencia IN ('diaria', 'semanal', 'mensal', 'pontual')
    ),
    dias_semana SMALLINT [] NULL,
    dia_mes SMALLINT NULL CHECK (
        dia_mes IS NULL
        OR (
            dia_mes >= 1
            AND dia_mes <= 31
        )
    ),
    data_inicio DATE NOT NULL DEFAULT CURRENT_DATE,
    data_fim DATE NULL,
    capacidade_maxima SMALLINT NOT NULL DEFAULT 7 CHECK (capacidade_maxima >= 1),
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    created_by INTEGER NULL REFERENCES public.usuarios(id),
    updated_by INTEGER NULL REFERENCES public.usuarios(id),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_turmas_horarios CHECK (horario_fim > horario_inicio),
    CONSTRAINT chk_turmas_datas CHECK (
        data_fim IS NULL
        OR data_fim >= data_inicio
    )
);
-- 2. Tabela de Vínculo e Recorrência por Aluno na Turma (turmas_aluno)
CREATE TABLE IF NOT EXISTS public.turmas_aluno (
    id SERIAL PRIMARY KEY,
    turma_id INTEGER NOT NULL REFERENCES public.turmas(id) ON DELETE CASCADE,
    aluno_id INTEGER NOT NULL REFERENCES public.alunos(id) ON DELETE CASCADE,
    tipo_recorrencia VARCHAR(20) NOT NULL DEFAULT 'semanal' CHECK (
        tipo_recorrencia IN (
            'diaria',
            'semanal',
            'mensal',
            'pontual',
            'reposicao',
            'avulsa'
        )
    ),
    dias_semana SMALLINT [] NULL,
    dia_mes SMALLINT NULL CHECK (
        dia_mes IS NULL
        OR (
            dia_mes >= 1
            AND dia_mes <= 31
        )
    ),
    data_inicio DATE NOT NULL DEFAULT CURRENT_DATE,
    data_fim DATE NULL,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    created_by INTEGER NULL REFERENCES public.usuarios(id),
    updated_by INTEGER NULL REFERENCES public.usuarios(id),
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_turmas_aluno_datas CHECK (
        data_fim IS NULL
        OR data_fim >= data_inicio
    )
);
-- Evita duplicidade de matrícula ativa do mesmo aluno na mesma turma para recorrência fixa
CREATE UNIQUE INDEX IF NOT EXISTS uq_turmas_aluno_ativo ON public.turmas_aluno (turma_id, aluno_id)
WHERE ativo = TRUE
    AND tipo_recorrencia IN ('diaria', 'semanal', 'mensal');
-- 3. Vínculo Opcional de Ocorrências Diárias na tabela existente public.aulas
ALTER TABLE public.aulas
ADD COLUMN IF NOT EXISTS turma_id INTEGER NULL REFERENCES public.turmas(id) ON DELETE
SET NULL;
-- 4. Índices de Performance para Resolução de Agenda e Conflitos de Horário
CREATE INDEX IF NOT EXISTS idx_turmas_agenda_ativa ON public.turmas (ativo, horario_inicio, horario_fim);
CREATE INDEX IF NOT EXISTS idx_turmas_usuario_id ON public.turmas (usuario_id);
CREATE INDEX IF NOT EXISTS idx_turmas_aluno_turma_ativo ON public.turmas_aluno (turma_id, ativo);
CREATE INDEX IF NOT EXISTS idx_turmas_aluno_aluno_ativo ON public.turmas_aluno (aluno_id, ativo);
CREATE INDEX IF NOT EXISTS idx_aulas_turma_data ON public.aulas (turma_id, data_aula);
-- 5. Habilita Row Level Security (RLS) nas novas tabelas
ALTER TABLE public.turmas ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.turmas_aluno ENABLE ROW LEVEL SECURITY;
COMMIT;