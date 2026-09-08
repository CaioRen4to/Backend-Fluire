from config.database import get_connection

class AulaAlunosModel:

    @staticmethod
    def associar_aluno_a_aula(aula_id, aluno_id):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM aulas WHERE id = %s", (aula_id,))
                if not cursor.fetchone():
                    raise Exception("Aula não encontrada")

                cursor.execute("SELECT id FROM alunos WHERE id = %s", (aluno_id,))
                if not cursor.fetchone():
                    raise Exception("Aluno não encontrado")

                sql = """
                    INSERT INTO aula_alunos
                    (aula_id, aluno_id)
                    VALUES (%s, %s)
                    RETURNING id
                """

                cursor.execute(sql, (aula_id, aluno_id))
                connection.commit()
                return cursor.fetchone()["id"]

        except Exception as e:
            if "duplicate" in str(e).lower() or "unique" in str(e).lower():
                raise Exception("Aluno já está nessa aula")
            connection.rollback()
            raise e

        finally:
            connection.close()

    @staticmethod
    def obter_alunos_por_aula(aula_id):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                sql = """
                    SELECT al.id, al.id as aluno_id, al.nome, al.email, al.telefone, aa.created_at
                    FROM alunos al
                    JOIN aula_alunos aa ON al.id = aa.aluno_id
                    WHERE aa.aula_id = %s
                """
                cursor.execute(sql, (aula_id,))
                alunos = cursor.fetchall()
                return alunos

        except Exception as e:
            raise e

        finally:
            connection.close()

    @staticmethod
    def obter_aulas_por_aluno(aluno_id):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                sql = """
                    SELECT a.id, a.id as aula_id, a.nome, a.horario_inicio, a.horario_fim, a.dia_semana, a.frequencia, aa.created_at
                    FROM aulas a
                    JOIN aula_alunos aa ON a.id = aa.aula_id
                    WHERE aa.aluno_id = %s
                """
                cursor.execute(sql, (aluno_id,))
                aulas = cursor.fetchall()
                return aulas

        except Exception as e:
            raise e

        finally:
            connection.close()

    @staticmethod
    def remover_aluno_da_aula(aula_id, aluno_id):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                sql = "DELETE FROM aula_alunos WHERE aula_id = %s AND aluno_id = %s"
                cursor.execute(sql, (aula_id, aluno_id))
                connection.commit()
                return cursor.rowcount

        except Exception as e:
            connection.rollback()
            raise e

        finally:
            connection.close()

    @staticmethod
    def listar_aula_alunos():
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                sql = """
                    SELECT aa.id, aa.aula_id, aa.aluno_id, aa.created_at, a.nome as aula_nome, al.nome as aluno_nome
                    FROM aula_alunos aa
                    JOIN aulas a ON a.id = aa.aula_id
                    JOIN alunos al ON al.id = aa.aluno_id
                """
                cursor.execute(sql)
                return cursor.fetchall()
        finally:
            connection.close()

    @staticmethod
    def buscar_aula_aluno_por_id(id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                sql = """
                    SELECT aa.id, aa.aula_id, aa.aluno_id, aa.created_at, a.nome as aula_nome, al.nome as aluno_nome
                    FROM aula_alunos aa
                    JOIN aulas a ON a.id = aa.aula_id
                    JOIN alunos al ON al.id = aa.aluno_id
                    WHERE aa.id = %s
                """
                cursor.execute(sql, (id,))
                return cursor.fetchone()
        finally:
            connection.close()
