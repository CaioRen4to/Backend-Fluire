from config.database import get_connection
from datetime import datetime
from zoneinfo import ZoneInfo
from models.auditoria_model import AuditoriaModel
from models.financeiro_model import FinanceiroModel


class AlunosModel:

    @staticmethod
    def buscar_todos_alunos():
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM alunos")
                return cursor.fetchall()
        finally:
            connection.close()

    @staticmethod
    def buscar_aluno_por_id(id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM alunos WHERE id = %s", (id,))
                return cursor.fetchone()
        finally:
            connection.close()

    @staticmethod
    def criar_aluno_no_cursor(cursor, nome, telefone=None, email=None, usuario_logado_id=None):
        """Insert on the caller transaction; caller owns commit/rollback."""
        cursor.execute(
            "INSERT INTO alunos (nome, telefone, email, created_by) VALUES (%s, %s, %s, %s) RETURNING id",
            (nome, telefone, email, usuario_logado_id)
        )
        return cursor.fetchone()["id"]

    @staticmethod
    def criar_aluno_com_plano(nome, telefone, email, usuario_logado_id, plano_id, inicio_em, dia_vencimento):
        """Aluno, vínculo do plano e mensalidades numa única transação: tudo ou nada."""
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                aluno_id = AlunosModel.criar_aluno_no_cursor(cursor, nome, telefone, email, usuario_logado_id)
                contrato = FinanceiroModel.contratar_aluno_no_cursor(
                    cursor, aluno_id, plano_id, inicio_em, dia_vencimento
                )
            connection.commit()
            return aluno_id, contrato
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def criar_aluno(nome, telefone=None, email=None, usuario_logado_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                aluno_id = AlunosModel.criar_aluno_no_cursor(cursor, nome, telefone, email, usuario_logado_id)
                connection.commit()
                return aluno_id
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def atualizar_aluno(id, nome=None, telefone=None, email=None, usuario_logado_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE alunos SET nome = %s, telefone = %s, email = %s, updated_by = %s WHERE id = %s",
                    (nome, telefone, email, usuario_logado_id, id)
                )
                connection.commit()
                return cursor.rowcount > 0
        finally:
            connection.close()

    @staticmethod
    def deletar_aluno(id, usuario_logado_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id, nome, email, telefone FROM public.alunos WHERE id = %s FOR UPDATE", (id,))
                aluno = cursor.fetchone()
                if not aluno:
                    return False

                nome_aluno = (aluno.get("nome") if isinstance(aluno, dict) else None) or f"Aluno #{id}"
                subtitulo = ((aluno.get("email") or aluno.get("telefone") or "") if isinstance(aluno, dict) else "")

                # 1. Registra o evento de exclusão na auditoria antes de remover do banco
                AuditoriaModel.registrar_no_cursor(
                    cursor=cursor,
                    entidade="aluno",
                    acao="exclusao",
                    entidade_id=id,
                    titulo=nome_aluno,
                    subtitulo=subtitulo,
                    usuario_id=usuario_logado_id,
                )

                # 2. Remove dependências de automações vinculadas às mensalidades do aluno
                cursor.execute("""
                    DELETE FROM automacoes.cobranca_envios
                    WHERE mensalidade_id IN (SELECT id FROM public.mensalidades WHERE aluno_id = %s)
                """, (id,))

                # 2. Remove pagamentos e alocações de mensalidades
                cursor.execute("DELETE FROM public.pagamento_mensalidades WHERE aluno_id = %s", (id,))
                cursor.execute("DELETE FROM public.pagamentos WHERE aluno_id = %s", (id,))

                # 3. Remove mensalidades e vínculos de planos do aluno
                cursor.execute("DELETE FROM public.mensalidades WHERE aluno_id = %s", (id,))
                cursor.execute("DELETE FROM public.aluno_planos WHERE aluno_id = %s", (id,))

                # 4. Remove vínculos de turmas, avaliações físicas e registros de frequência
                cursor.execute("DELETE FROM public.avaliacoes_alunos WHERE aluno_id = %s", (id,))
                cursor.execute("DELETE FROM public.turmas_aluno WHERE aluno_id = %s", (id,))
                cursor.execute("DELETE FROM public.frequencias WHERE aluno_id = %s", (id,))

                # 5. Exclusão definitiva: remove o aluno totalmente do banco de dados
                cursor.execute("DELETE FROM public.alunos WHERE id = %s", (id,))
                connection.commit()
                return cursor.rowcount > 0
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def buscar_alunos_por_nome(nome):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM alunos WHERE nome ILIKE %s", (f'%{nome}%',))
                return cursor.fetchall()
        finally:
            connection.close()
