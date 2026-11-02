import json
from datetime import date, datetime
from config.database import get_connection
from models.auditoria_model import AuditoriaModel

PADRAO_HISTORICO = {
    "doenca_cardiaca": False,
    "has": False,
    "diabetes": False,
    "doenca_neurologica": False,
    "qual_neurologica": "",
    "outra": "",
}


def normalizar_historico_clinico(valor) -> dict:
    if isinstance(valor, str) and valor.strip():
        try:
            valor = json.loads(valor)
        except json.JSONDecodeError:
            valor = {}
    if not isinstance(valor, dict):
        valor = {}

    return {
        "doenca_cardiaca": bool(valor.get("doenca_cardiaca", False)),
        "has": bool(valor.get("has", False)),
        "diabetes": bool(valor.get("diabetes", False)),
        "doenca_neurologica": bool(valor.get("doenca_neurologica", False)),
        "qual_neurologica": str(valor.get("qual_neurologica") or "").strip(),
        "outra": str(valor.get("outra") or "").strip(),
    }


def serializar_avaliacao(row: dict | None) -> dict | None:
    if not row:
        return None
    dados = dict(row)
    for campo_data in ("data_avaliacao", "data_nascimento", "data_foto_antes", "data_foto_depois"):
        val = dados.get(campo_data)
        if isinstance(val, (date, datetime)):
            dados[campo_data] = val.strftime("%Y-%m-%d")
    for campo_ts in ("created_at", "updated_at"):
        val = dados.get(campo_ts)
        if isinstance(val, (date, datetime)):
            dados[campo_ts] = val.isoformat()

    dados["historico_familiar"] = normalizar_historico_clinico(dados.get("historico_familiar"))
    dados["historico_pessoal"] = normalizar_historico_clinico(dados.get("historico_pessoal"))
    dados["possui_foto_antes"] = bool(dados.get("foto_antes_file_id"))
    dados["possui_foto_depois"] = bool(dados.get("foto_depois_file_id"))
    dados["possui_pdf"] = bool(dados.get("pdf_file_id") or dados.get("pdf_url"))
    return dados


class AvaliacoesModel:
    """Model de acesso a dados para a tabela public.avaliacoes_alunos."""

    @staticmethod
    def listar_por_aluno(aluno_id: int) -> list[dict]:
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT av.*, a.nome AS nome_aluno, a.telefone AS telefone_aluno
                    FROM public.avaliacoes_alunos av
                    JOIN public.alunos a ON a.id = av.aluno_id
                    WHERE av.aluno_id = %s
                    ORDER BY av.data_avaliacao DESC, av.id DESC
                    """,
                    (aluno_id,),
                )
                rows = cursor.fetchall() or []
                return [serializar_avaliacao(r) for r in rows]
        finally:
            connection.close()

    @staticmethod
    def buscar_por_id(avaliacao_id: int) -> dict | None:
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT av.*, a.nome AS nome_aluno, a.telefone AS telefone_aluno
                    FROM public.avaliacoes_alunos av
                    JOIN public.alunos a ON a.id = av.aluno_id
                    WHERE av.id = %s
                    """,
                    (avaliacao_id,),
                )
                row = cursor.fetchone()
                return serializar_avaliacao(row)
        finally:
            connection.close()

    @staticmethod
    def criar_avaliacao(dados: dict, usuario_logado_id: int | None = None) -> dict:
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                hist_familiar = json.dumps(
                    normalizar_historico_clinico(dados.get("historico_familiar"))
                )
                hist_pessoal = json.dumps(
                    normalizar_historico_clinico(dados.get("historico_pessoal"))
                )

                cursor.execute(
                    """
                    INSERT INTO public.avaliacoes_alunos (
                        aluno_id,
                        data_avaliacao,
                        sexo,
                        idade,
                        data_nascimento,
                        endereco,
                        profissao,
                        diagnostico_clinico,
                        qp,
                        hda,
                        dor,
                        eva,
                        periodo_dia,
                        melhora_piora_com,
                        medicamentos_em_uso,
                        historico_familiar,
                        historico_pessoal,
                        cirurgia_recente,
                        fisioterapia,
                        exame_fisico,
                        svv,
                        drive_student_folder_id,
                        drive_folder_id,
                        drive_folder_url,
                        pdf_file_id,
                        pdf_url,
                        foto_antes_file_id,
                        foto_antes_url,
                        data_foto_antes,
                        foto_depois_file_id,
                        foto_depois_url,
                        data_foto_depois,
                        created_by,
                        updated_by
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s
                    )
                    RETURNING *
                    """,
                    (
                        dados["aluno_id"],
                        dados.get("data_avaliacao") or date.today().isoformat(),
                        dados.get("sexo"),
                        dados.get("idade"),
                        dados.get("data_nascimento"),
                        dados.get("endereco"),
                        dados.get("profissao"),
                        dados.get("diagnostico_clinico"),
                        dados.get("qp"),
                        dados.get("hda"),
                        dados.get("dor"),
                        dados.get("eva"),
                        dados.get("periodo_dia"),
                        dados.get("melhora_piora_com"),
                        dados.get("medicamentos_em_uso"),
                        hist_familiar,
                        hist_pessoal,
                        dados.get("cirurgia_recente"),
                        dados.get("fisioterapia"),
                        dados.get("exame_fisico"),
                        dados.get("svv"),
                        dados.get("drive_student_folder_id"),
                        dados.get("drive_folder_id"),
                        dados.get("drive_folder_url"),
                        dados.get("pdf_file_id"),
                        dados.get("pdf_url"),
                        dados.get("foto_antes_file_id"),
                        dados.get("foto_antes_url"),
                        dados.get("data_foto_antes"),
                        dados.get("foto_depois_file_id"),
                        dados.get("foto_depois_url"),
                        dados.get("data_foto_depois"),
                        usuario_logado_id,
                        usuario_logado_id,
                    ),
                )
                criada = cursor.fetchone()
                connection.commit()
                return serializar_avaliacao(criada)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def atualizar_avaliacao(
        avaliacao_id: int, dados: dict, usuario_logado_id: int | None = None
    ) -> dict | None:
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                hist_familiar = json.dumps(
                    normalizar_historico_clinico(dados.get("historico_familiar"))
                )
                hist_pessoal = json.dumps(
                    normalizar_historico_clinico(dados.get("historico_pessoal"))
                )

                cursor.execute(
                    """
                    UPDATE public.avaliacoes_alunos
                    SET data_avaliacao = %s,
                        sexo = %s,
                        idade = %s,
                        data_nascimento = %s,
                        endereco = %s,
                        profissao = %s,
                        diagnostico_clinico = %s,
                        qp = %s,
                        hda = %s,
                        dor = %s,
                        eva = %s,
                        periodo_dia = %s,
                        melhora_piora_com = %s,
                        medicamentos_em_uso = %s,
                        historico_familiar = %s::jsonb,
                        historico_pessoal = %s::jsonb,
                        cirurgia_recente = %s,
                        fisioterapia = %s,
                        exame_fisico = %s,
                        svv = %s,
                        drive_student_folder_id = %s,
                        drive_folder_id = %s,
                        drive_folder_url = %s,
                        pdf_file_id = %s,
                        pdf_url = %s,
                        foto_antes_file_id = %s,
                        foto_antes_url = %s,
                        data_foto_antes = %s,
                        foto_depois_file_id = %s,
                        foto_depois_url = %s,
                        data_foto_depois = %s,
                        updated_by = %s,
                        updated_at = NOW()
                    WHERE id = %s
                    RETURNING *
                    """,
                    (
                        dados.get("data_avaliacao"),
                        dados.get("sexo"),
                        dados.get("idade"),
                        dados.get("data_nascimento"),
                        dados.get("endereco"),
                        dados.get("profissao"),
                        dados.get("diagnostico_clinico"),
                        dados.get("qp"),
                        dados.get("hda"),
                        dados.get("dor"),
                        dados.get("eva"),
                        dados.get("periodo_dia"),
                        dados.get("melhora_piora_com"),
                        dados.get("medicamentos_em_uso"),
                        hist_familiar,
                        hist_pessoal,
                        dados.get("cirurgia_recente"),
                        dados.get("fisioterapia"),
                        dados.get("exame_fisico"),
                        dados.get("svv"),
                        dados.get("drive_student_folder_id"),
                        dados.get("drive_folder_id"),
                        dados.get("drive_folder_url"),
                        dados.get("pdf_file_id"),
                        dados.get("pdf_url"),
                        dados.get("foto_antes_file_id"),
                        dados.get("foto_antes_url"),
                        dados.get("data_foto_antes"),
                        dados.get("foto_depois_file_id"),
                        dados.get("foto_depois_url"),
                        dados.get("data_foto_depois"),
                        usuario_logado_id,
                        avaliacao_id,
                    ),
                )
                atualizada = cursor.fetchone()
                connection.commit()
                return serializar_avaliacao(atualizada)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def deletar_avaliacao(avaliacao_id: int, usuario_logado_id: int | None = None) -> bool:
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT av.id, av.aluno_id, av.data_avaliacao, a.nome AS nome_aluno
                    FROM public.avaliacoes_alunos av
                    LEFT JOIN public.alunos a ON a.id = av.aluno_id
                    WHERE av.id = %s
                    FOR UPDATE OF av
                    """,
                    (avaliacao_id,),
                )
                existente = cursor.fetchone()
                if not existente:
                    return False

                titulo = f"Avaliação #{avaliacao_id} - {existente.get('nome_aluno') or 'Aluno'}"
                subtitulo = f"Data: {existente.get('data_avaliacao')}"
                AuditoriaModel.registrar_no_cursor(
                    cursor=cursor,
                    entidade="avaliacao",
                    acao="exclusao",
                    entidade_id=avaliacao_id,
                    titulo=titulo,
                    subtitulo=subtitulo,
                    usuario_id=usuario_logado_id,
                )

                cursor.execute(
                    "DELETE FROM public.avaliacoes_alunos WHERE id = %s",
                    (avaliacao_id,),
                )
                connection.commit()
                return cursor.rowcount > 0
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
