-- ============================================================================
-- MIGRATION: Criação da tabela public.avaliacoes_alunos (Fluire Pilates Studio)
-- Data: 2026-11-04
-- Objetivo: Armazenar os dados clínicos da Ficha de Avaliação e apenas os IDs/URLs
--           dos arquivos (PDF, Foto Antes e Foto Depois) salvos no Google Drive
--           (fluirepilates.studio@gmail.com) via API Google Apps Script.
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.avaliacoes_alunos (
    id SERIAL PRIMARY KEY,
    aluno_id INTEGER NOT NULL REFERENCES public.alunos(id) ON DELETE CASCADE,
    data_avaliacao DATE NOT NULL DEFAULT CURRENT_DATE,

    -- 1. Identificação Complementar da Ficha de Avaliação
    sexo VARCHAR(1) CHECK (sexo IN ('F', 'M') OR sexo IS NULL),
    idade SMALLINT CHECK (idade IS NULL OR (idade >= 0 AND idade <= 130)),
    data_nascimento DATE,
    endereco VARCHAR(255),
    profissao VARCHAR(120),
    diagnostico_clinico TEXT,

    -- 2. Anamnese & Dor
    qp TEXT,
    hda TEXT,
    dor TEXT,
    eva SMALLINT CHECK (eva IS NULL OR (eva >= 0 AND eva <= 10)),
    periodo_dia VARCHAR(120),
    melhora_piora_com TEXT,
    medicamentos_em_uso TEXT,

    -- 3. Histórico Familiar e Pessoal (JSONB estruturado para os checkboxes e campos "Qual"/"Outra")
    historico_familiar JSONB NOT NULL DEFAULT '{"doenca_cardiaca": false, "has": false, "diabetes": false, "doenca_neurologica": false, "qual_neurologica": "", "outra": ""}'::jsonb,
    historico_pessoal JSONB NOT NULL DEFAULT '{"doenca_cardiaca": false, "has": false, "diabetes": false, "doenca_neurologica": false, "qual_neurologica": "", "outra": ""}'::jsonb,

    -- 4. Exame Clínico
    cirurgia_recente TEXT,
    fisioterapia TEXT,
    exame_fisico TEXT,
    svv TEXT,

    -- 5. Metadados e Referências do Google Drive (Sem armazenar binários no banco)
    drive_student_folder_id VARCHAR(128),
    drive_folder_id VARCHAR(128),
    drive_folder_url TEXT,
    pdf_file_id VARCHAR(128),
    pdf_url TEXT,
    foto_antes_file_id VARCHAR(128),
    foto_antes_url TEXT,
    data_foto_antes DATE,
    foto_depois_file_id VARCHAR(128),
    foto_depois_url TEXT,
    data_foto_depois DATE,

    -- 6. Auditoria e Controle
    created_by INTEGER REFERENCES public.usuarios(id) ON DELETE SET NULL,
    updated_by INTEGER REFERENCES public.usuarios(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_avaliacoes_alunos_aluno_data
    ON public.avaliacoes_alunos (aluno_id, data_avaliacao DESC);

ALTER TABLE public.avaliacoes_alunos ENABLE ROW LEVEL SECURITY;
