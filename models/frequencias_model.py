from config.database import get_connection

def buscar_todas_frequencias():
    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute("SELECT * FROM frequencias")
        frequencias = cursor.fetchall()

        cursor.close()
        connection.close()

        return frequencias
    except Exception as e:
        raise Exception(f"Erro ao buscar todas as frequências: {str(e)}")


def buscar_frequencias_por_aula(aula_id):
    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute("SELECT * FROM frequencias WHERE aula_id = %s", (aula_id,))
        frequencias = cursor.fetchall()

        cursor.close()
        connection.close()

        return frequencias
    except Exception as e:
        raise Exception(f"Erro ao buscar frequências por aula: {str(e)}")


def buscar_frequencias_por_id(id):
    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute("SELECT * FROM frequencias WHERE id = %s", (id,))
        frequencias = cursor.fetchone()

        cursor.close()
        connection.close()

        return frequencias
    except Exception as e:
        raise Exception(f"Erro ao buscar frequência por id: {str(e)}")


def verificar_frequencia_existente(aula_id, aluno_id):
    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute("SELECT * FROM frequencias WHERE aula_id = %s AND aluno_id = %s", (aula_id, aluno_id))
        frequencia = cursor.fetchone()

        cursor.close()
        connection.close()

        return frequencia
    except Exception as e:
        raise Exception(f"Erro ao verificar frequência existente: {str(e)}")


def inserir_frequencia(aula_id, aluno_id, presente, data_presenca):
    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            "INSERT INTO frequencias (aula_id, aluno_id, presente, data_presenca) VALUES (%s, %s, %s, %s) RETURNING id",
            (aula_id, aluno_id, bool(presente), data_presenca),
        )
        connection.commit()
        ret = cursor.fetchone()
        
        cursor.close()
        connection.close()
        return ret
    except Exception as e:
        raise Exception(f"Erro ao inserir frequência: {str(e)}")


def atualizar_frequencia(id, presente):
    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute(
            "UPDATE frequencias SET presente = %s WHERE id = %s",
            (bool(presente), id),
        )
        connection.commit()

        cursor.close()
        connection.close()
    except Exception as e:
        raise Exception(f"Erro ao atualizar frequência: {str(e)}")


def deletar_frequencia(id):
    try:
        connection = get_connection()
        cursor = connection.cursor()

        cursor.execute("DELETE FROM frequencias WHERE id = %s", (id,))
        connection.commit()

        cursor.close()
        connection.close()
    except Exception as e:
        raise Exception(f"Erro ao deletar frequência: {str(e)}")
