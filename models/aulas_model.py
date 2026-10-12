from config.database import get_connection
from models.auditoria_model import AuditoriaModel


class AulasModel:

    @staticmethod
    def criar_aula(nome, usuario_id, horario_inicio, horario_fim, frequencia, data_aula, dia_semana, usuario_logado_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO aulas (nome, usuario_id, horario_inicio, horario_fim, frequencia, data_aula, dia_semana, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
                    """,
                    (nome, usuario_id, horario_inicio, horario_fim, frequencia, data_aula, dia_semana, usuario_logado_id)
                )
                aula_id = cursor.fetchone()["id"]
                connection.commit()
                return aula_id
        except Exception as e:
            connection.rollback()
            raise e

        finally:
            connection.close()

    @staticmethod
    def buscar_todas_aulas():
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, usuario_id, horario_inicio, horario_fim, frequencia, data_aula, dia_semana, created_by, updated_by, created_at, updated_at FROM aulas"
                )
                return [
                    {
                        "id": aula["id"],
                        "nome": aula["nome"],
                        "usuario_id": aula["usuario_id"],
                        "horario_inicio": str(aula["horario_inicio"]),
                        "horario_fim": str(aula["horario_fim"]),
                        "frequencia": aula["frequencia"],
                        "data_aula": str(aula["data_aula"]) if aula.get("data_aula") else None,
                        "dia_semana": aula["dia_semana"],
                        "created_by": aula.get("created_by"),
                        "updated_by": aula.get("updated_by"),
                        "created_at": str(aula["created_at"]) if aula.get("created_at") else None,
                        "updated_at": str(aula["updated_at"]) if aula.get("updated_at") else None,
                    }
                    for aula in cursor.fetchall()
                ]
        finally:
            connection.close()

    @staticmethod
    def buscar_aula_por_id(id):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, usuario_id, horario_inicio, horario_fim, frequencia, data_aula, dia_semana, created_by, updated_by, created_at, updated_at FROM aulas WHERE id = %s",
                    (id,)
                )
                aula = cursor.fetchone()
                if not aula:
                    return None
                return {
                    "id": aula["id"],
                    "nome": aula["nome"],
                    "usuario_id": aula["usuario_id"],
                    "horario_inicio": str(aula["horario_inicio"]),
                    "horario_fim": str(aula["horario_fim"]),
                    "frequencia": aula["frequencia"],
                    "data_aula": str(aula["data_aula"]) if aula.get("data_aula") else None,
                    "dia_semana": aula["dia_semana"],
                    "created_by": aula.get("created_by"),
                    "updated_by": aula.get("updated_by"),
                    "created_at": str(aula["created_at"]) if aula.get("created_at") else None,
                    "updated_at": str(aula["updated_at"]) if aula.get("updated_at") else None,
                }
        finally:
            connection.close()

    @staticmethod
    def atualizar_aula(id, nome, usuario_id, horario_inicio, horario_fim, frequencia, data_aula, dia_semana, usuario_logado_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE aulas SET nome = %s, usuario_id = %s, horario_inicio = %s, horario_fim = %s, frequencia = %s, data_aula = %s, dia_semana = %s, updated_by = %s WHERE id = %s",
                    (nome, usuario_id, horario_inicio, horario_fim, frequencia, data_aula, dia_semana, usuario_logado_id, id)
                )
                if cursor.rowcount == 0:
                    raise Exception("Aula não encontrada")
                connection.commit()
                return cursor.rowcount
        except Exception as e:
            connection.rollback()
            raise e
        finally:
            connection.close()

    @staticmethod
    def deletar_aula(id, usuario_logado_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, horario_inicio, horario_fim FROM public.aulas WHERE id = %s FOR UPDATE",
                    (id,)
                )
                aula = cursor.fetchone()
                if not aula:
                    return 0

                nome_aula = aula["nome"]
                inicio = str(aula.get("horario_inicio") or "")[:5]
                fim = str(aula.get("horario_fim") or "")[:5]
                subtitulo = f"{inicio} - {fim}" if inicio and fim else ""

                # Registra na auditoria antes da exclusão
                AuditoriaModel.registrar_no_cursor(
                    cursor=cursor,
                    entidade="aula",
                    acao="exclusao",
                    entidade_id=id,
                    titulo=nome_aula,
                    subtitulo=subtitulo,
                    usuario_id=usuario_logado_id,
                )

                cursor.execute("DELETE FROM aulas WHERE id = %s", (id,))
                connection.commit()

                return cursor.rowcount

        except Exception as e:
            connection.rollback()
            raise e

        finally:
            connection.close()
