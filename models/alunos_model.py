from config.database import get_connection
from datetime import datetime
from zoneinfo import ZoneInfo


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
    def criar_aluno(nome, telefone=None, email=None, usuario_logado_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO alunos (nome, telefone, email, created_by) VALUES (%s, %s, %s, %s) RETURNING id",
                    (nome, telefone, email, usuario_logado_id)
                )
                aluno_id = cursor.fetchone()["id"]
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
                cursor.execute("SELECT id FROM alunos WHERE id = %s FOR UPDATE", (id,))
                aluno = cursor.fetchone()
                if not aluno:
                    return False

                hoje = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
                mes = hoje.replace(day=1)

                # 1. Cancela mensalidades ativas a partir do mes atual que nao possuem pagamento
                cursor.execute("""
                    UPDATE public.mensalidades m
                    SET situacao = 'cancelada'
                    WHERE m.aluno_id = %s
                      AND m.situacao = 'ativa'
                      AND m.competencia >= %s
                      AND NOT EXISTS (
                          SELECT 1 FROM public.pagamento_mensalidades pm
                          WHERE pm.mensalidade_id = m.id
                      )
                """, (id, mes))

                # 2. Encerra ou cancela vinculos de planos ativos
                cursor.execute("""
                    UPDATE public.aluno_planos
                    SET situacao = CASE WHEN inicio_em >= %(mes)s THEN 'cancelado' ELSE 'encerrado' END,
                        fim_em   = CASE WHEN inicio_em >= %(mes)s THEN fim_em ELSE (%(mes)s::date - 1) END
                    WHERE aluno_id = %(id)s AND situacao = 'ativo'
                """, {"id": id, "mes": mes})

                # 3. Remove das turmas futuras
                cursor.execute("""
                    DELETE FROM public.aula_alunos aa
                    USING public.aulas a
                    WHERE aa.aula_id = a.id
                      AND aa.aluno_id = %s
                      AND (a.data_aula IS NULL OR a.data_aula >= %s)
                """, (id, hoje))

                # 4. Soft delete: desativa o aluno preservando integridade e historico
                cursor.execute(
                    "UPDATE public.alunos SET ativo = false, updated_by = %s WHERE id = %s",
                    (usuario_logado_id, id)
                )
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
                cursor.execute("SELECT * FROM alunos WHERE nome LIKE %s", (f'%{nome}%',))
                return cursor.fetchall()
        finally:
            connection.close()
