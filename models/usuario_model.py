from config.database import get_connection


class UsuarioModel:

    @staticmethod
    def criar_usuario(nome, email, senha_hash):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO usuarios (nome, email, senha) VALUES (%s, %s, %s) RETURNING id",
                    (nome, email, senha_hash),
                )
                connection.commit()
                usuario_id = cursor.fetchone()["id"]
                return usuario_id

        except Exception:
            connection.rollback()
            raise

        finally:
            connection.close()

    @staticmethod
    def buscar_usuario_nome(nome):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, email, senha FROM usuarios WHERE nome = %s",
                    (nome,),
                )
                usuario = cursor.fetchone()
                if usuario:
                    return {
                        "id": usuario["id"],
                        "nome": usuario["nome"],
                        "email": usuario["email"],
                        "senha_hash": usuario["senha"],
                    }
                return None

        finally:
            connection.close()

    @staticmethod
    def atualizar_usuario(id, nome, email, senha_hash):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE usuarios SET nome = %s, email = %s, senha = %s WHERE id = %s",
                    (nome, email, senha_hash, id),
                )
                connection.commit()
                return cursor.rowcount > 0

        finally:
            connection.close()

    @staticmethod
    def deletar_usuario(id):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM usuarios WHERE id = %s",
                    (id,),
                )
                connection.commit()
                return cursor.rowcount > 0

        finally:
            connection.close()

    @staticmethod
    def buscar_usuario_email(email):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, email, senha FROM usuarios WHERE email = %s",
                    (email,),
                )
                usuario = cursor.fetchone()
                if usuario:
                    return {
                        "id": usuario["id"],
                        "nome": usuario["nome"],
                        "email": usuario["email"],
                    }
                return None

        finally:
            connection.close()