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
                    (nome,),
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
                        (nome, email, senha_hash, id),
                    )
                else:
                    cursor.execute(
                        "UPDATE usuarios SET nome = %s, email = %s WHERE id = %s",
                        (nome, email, id),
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
                    (email,),
                )
                usuario = cursor.fetchone()
                if not usuario:
                    return None
                return {"id": usuario["id"], "nome": usuario["nome"], "email": usuario["email"], "ativo": usuario.get("ativo", True)}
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

                return {"id": usuario["id"], "nome": usuario["nome"], "email": usuario["email"]}
        finally:
            connection.close()

    @staticmethod
    def salvar_codigo_recuperacao(email, codigo):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE usuarios SET codigo_recuperacao = %s, codigo_expiracao = NOW() + INTERVAL '15 minutes' WHERE email = %s AND ativo = true",
                    (codigo, email),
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
                    "SELECT id, nome, email FROM usuarios WHERE email = %s AND codigo_recuperacao = %s AND codigo_expiracao > NOW() AND ativo = true",
                    (email, codigo),
                )
                usuario = cursor.fetchone()
                if not usuario:
                    return None

                return {"id": usuario["id"], "nome": usuario["nome"], "email": usuario["email"]}
        finally:
            connection.close()

    @staticmethod
    def alterar_senha(id, senha_hash):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE usuarios SET senha = %s, codigo_recuperacao = NULL, codigo_expiracao = NULL WHERE id = %s",
                    (senha_hash, id),
                )
                connection.commit()
                return cursor.rowcount > 0
        finally:
            connection.close()
