from config.database import get_connection
import bcrypt
from datetime import datetime, timedelta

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

    @staticmethod
    def buscar_todos_usuarios():
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, email, created_at, updated_at FROM usuarios",
                )
                usuarios = cursor.fetchall()
                return [
                    {
                        "id": u["id"],
                        "nome": u["nome"],
                        "email": u["email"],
                        "created_at": u["created_at"],
                        "updated_at": u["updated_at"],
                    }
                    for u in usuarios
                ]
        finally:
            connection.close()

    @staticmethod
    def login_usuario(email, senha):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, email, senha FROM usuarios WHERE email = %s",
                    (email,),
                )
                usuario = cursor.fetchone()
                if usuario:
                    senha_hash = usuario["senha"]
                    if bcrypt.checkpw(senha.encode('utf-8'), senha_hash.encode('utf-8')):
                        return {
                            "id": usuario["id"],
                            "nome": usuario["nome"],
                            "email": usuario["email"],
                        }
                return None
        finally:
            connection.close()

    @staticmethod
    def salvar_codigo_recuperacao(email, codigo):
        connection = get_connection()

        try:
            expiracao = datetime.now() + timedelta(minutes=15)
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE usuarios SET codigo_recuperacao = %s, codigo_expiracao = %s WHERE email = %s",
                    (codigo, expiracao, email),
                )
                connection.commit()
                return cursor.rowcount > 0
        finally:
            connection.close()

    @staticmethod
    def validar_codigo_recuperacao(email, codigo):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM usuarios WHERE email = %s AND codigo_recuperacao = %s AND codigo_expiracao > NOW()",
                    (email, codigo),
                )
                usuario = cursor.fetchone()
                if usuario:
                    cursor.execute(
                        "UPDATE usuarios SET codigo_recuperacao = NULL, codigo_expiracao = NULL WHERE id = %s",
                        (usuario["id"],),
                    )
                    connection.commit()
                    return {"id": usuario["id"]}
                return None
        finally:
            connection.close()

    @staticmethod
    def alterar_senha(id, senha_hash):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE usuarios SET senha = %s WHERE id = %s",
                    (senha_hash, id),
                )
                connection.commit()
                return cursor.rowcount > 0
        finally:
            connection.close()
