from datetime import date
from config.database import get_connection


# presente é BOOLEAN no PostgreSQL: True = presente, False = ausente

def buscar_todas_frequencias(aluno_id=None, desde=None, ate=None, limite=None):
    condicoes, valores = [], []
    for condicao, valor in (
        ("aluno_id = %s", aluno_id),
        ("data_presenca >= %s", desde),
        ("data_presenca <= %s", ate),
    ):
        if valor is not None:
            condicoes.append(condicao)
            valores.append(valor)
    sql = "SELECT * FROM frequencias"
    if condicoes:
        sql += " WHERE " + " AND ".join(condicoes)
    sql += " ORDER BY data_presenca DESC, id DESC"
    if limite is not None:
        sql += " LIMIT %s"
        valores.append(limite)

    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql, tuple(valores))
            return cursor.fetchall()
    finally:
        connection.close()


def buscar_frequencias_por_turma(turma_id, data_presenca=None):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            if data_presenca:
                cursor.execute(
                    "SELECT * FROM frequencias WHERE turma_id = %s AND data_presenca = %s ORDER BY id",
                    (turma_id, data_presenca),
                )
            else:
                cursor.execute(
                    "SELECT * FROM frequencias WHERE turma_id = %s ORDER BY data_presenca DESC, id DESC",
                    (turma_id,),
                )
            return cursor.fetchall()
    finally:
        connection.close()


def buscar_frequencias_por_id(id):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM frequencias WHERE id = %s", (id,))
            return cursor.fetchall()
    finally:
        connection.close()


def verificar_frequencia_existente(turma_id, aluno_id, data_presenca=None):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            if data_presenca is not None:
                cursor.execute(
                    "SELECT * FROM frequencias WHERE turma_id = %s AND aluno_id = %s AND data_presenca = %s",
                    (turma_id, aluno_id, data_presenca),
                )
            else:
                cursor.execute(
                    "SELECT * FROM frequencias WHERE turma_id = %s AND aluno_id = %s",
                    (turma_id, aluno_id),
                )
            return cursor.fetchone()
    finally:
        connection.close()


def inserir_frequencia(turma_id, aluno_id, presente, data_presenca=None):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO frequencias (turma_id, aluno_id, presente, data_presenca)
                VALUES (%s, %s, %s, %s)
                RETURNING id, turma_id, aluno_id, presente, data_presenca
                """,
                (turma_id, aluno_id, bool(presente), data_presenca or date.today()),
            )
            connection.commit()
            return cursor.fetchone()
    finally:
        connection.close()


def atualizar_frequencia(id, presente):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE frequencias SET presente = %s WHERE id = %s",
                (bool(presente), id),
            )
            connection.commit()
    finally:
        connection.close()


def deletar_frequencia(id):
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM frequencias WHERE id = %s", (id,))
            connection.commit()
            return cursor.rowcount
    finally:
        connection.close()
