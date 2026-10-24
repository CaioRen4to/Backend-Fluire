
from config.database import get_connection
import bcrypt


class UsuarioModel:

    @staticmethod
    def criar_usuario(nome, email, senha_hash):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO usuarios (nome, email, senha, ativo) VALUES (%s, %s, %s, true) RETURNING id",
                    (nome, email, senha_hash)
                )
                usuario_id = cursor.fetchone()["id"]
                connection.commit()
                return usuario_id
        finally:
            connection.close()

    @staticmethod
    def buscar_usuario_nome(nome):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, email, ativo FROM usuarios WHERE nome = %s",
                    (nome,)
                )
                return cursor.fetchone()
        finally:
            connection.close()

    @staticmethod
    def buscar_todos_usuarios(incluir_inativos=False):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                if incluir_inativos:
                    cursor.execute("SELECT id, nome, email, ativo FROM usuarios ORDER BY nome")
                else:
                    cursor.execute("SELECT id, nome, email, ativo FROM usuarios WHERE ativo = true ORDER BY nome")
                return cursor.fetchall()
        finally:
            connection.close()

    @staticmethod
    def atualizar_usuario(id, nome, email, senha_hash=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                if senha_hash:
                    cursor.execute(
                        "UPDATE usuarios SET nome = %s, email = %s, senha = %s WHERE id = %s",
                        (nome, email, senha_hash, id)
                    )
                else:
                    cursor.execute(
                        "UPDATE usuarios SET nome = %s, email = %s WHERE id = %s",
                        (nome, email, id)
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
                cursor.execute("UPDATE usuarios SET ativo = false WHERE id = %s", (id,))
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
                    "SELECT id, nome, email, ativo FROM usuarios WHERE email = %s",
                    (email,)
                )
                usuario = cursor.fetchone()
                if not usuario:
                    return None
                return {
                    "id": usuario["id"],
                    "nome": usuario["nome"],
                    "email": usuario["email"],
                    "ativo": usuario.get("ativo", True)
                }
        finally:
            connection.close()

    @staticmethod
    def login_usuario(email, senha):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, email, senha, ativo FROM usuarios WHERE email = %s",
                    (email,)
                )
                usuario = cursor.fetchone()
                if not usuario:
                    return None

                if usuario.get("ativo") is False:
                    return {"inativo": True}

                senha_hash = usuario["senha"]
                if isinstance(senha_hash, str):
                    senha_hash = senha_hash.encode("utf-8")

                if not bcrypt.checkpw(senha.encode("utf-8"), senha_hash):
                    return None

                return {
                    "id": usuario["id"],
                    "nome": usuario["nome"],
                    "email": usuario["email"]
                }
        finally:
            connection.close()

    @staticmethod
    def salvar_codigo_recuperacao(email, codigo):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM usuarios WHERE email = %s AND ativo = true FOR UPDATE",
                    (email,)
                )
                usuario = cursor.fetchone()

                if not usuario:
                    connection.rollback()
                    return False

                usuario_id = usuario["id"]

                cursor.execute(
                    "UPDATE recuperacao_senha SET usado = true WHERE usuario_id = %s AND usado = false",
                    (usuario_id,)
                )

                cursor.execute(
                    "INSERT INTO recuperacao_senha (usuario_id, codigo, usado, data_criacao) VALUES (%s, %s, false, NOW())",
                    (usuario_id, codigo)
                )

                connection.commit()
                return True
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def validar_codigo_recuperacao(email, codigo):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT u.id, u.nome, u.email, r.id AS recuperacao_id
                    FROM usuarios u
                    JOIN recuperacao_senha r ON r.usuario_id = u.id
                    WHERE u.email = %s
                    AND u.ativo = true
                    AND r.codigo = %s
                    AND r.usado = false
                    AND r.data_criacao > NOW() - INTERVAL '5 minutes'
                    AND r.id = (
                        SELECT MAX(r2.id)
                        FROM recuperacao_senha r2
                        WHERE r2.usuario_id = u.id
                    )
                    LIMIT 1
                    """,
                    (email, codigo)
                )
                usuario = cursor.fetchone()

                if not usuario:
                    return None

                return {
                    "id": usuario["id"],
                    "nome": usuario["nome"],
                    "email": usuario["email"],
                    "recuperacao_id": usuario["recuperacao_id"]
                }
        finally:
            connection.close()

    @staticmethod
    def senha_igual_atual(usuario_id, nova_senha):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT senha FROM usuarios WHERE id = %s",
                    (usuario_id,)
                )
                usuario = cursor.fetchone()

                if not usuario:
                    return False

                senha_hash = usuario["senha"]
                if isinstance(senha_hash, str):
                    senha_hash = senha_hash.encode("utf-8")

                return bcrypt.checkpw(nova_senha.encode("utf-8"), senha_hash)
        finally:
            connection.close()

    @staticmethod
    def alterar_senha(id, senha_hash, recuperacao_id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id FROM recuperacao_senha
                    WHERE id = %s
                    AND usuario_id = %s
                    AND usado = false
                    AND data_criacao > NOW() - INTERVAL '5 minutes'
                    FOR UPDATE
                    """,
                    (recuperacao_id, id)
                )
                recuperacao = cursor.fetchone()

                if not recuperacao:
                    connection.rollback()
                    return False

                cursor.execute(
                    "UPDATE usuarios SET senha = %s WHERE id = %s AND ativo = true",
                    (senha_hash, id)
                )

                if cursor.rowcount == 0:
                    connection.rollback()
                    return False

                cursor.execute(
                    "UPDATE recuperacao_senha SET usado = true WHERE id = %s",
                    (recuperacao_id,)
                )

                connection.commit()
                return True
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
