
from config.database import get_connection
import bcrypt


class UsuarioModel:

    @staticmethod
    def criar_usuario(nome, email, senha_hash, perfil="professor"):
        if perfil not in ("admin", "professor"):
            raise ValueError("Perfil inválido")
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO usuarios (nome, email, senha, ativo, perfil) VALUES (%s, %s, %s, true, %s) RETURNING id",
                    (nome, email, senha_hash, perfil)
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
                    "SELECT id, nome, email, ativo, perfil FROM usuarios WHERE nome = %s AND perfil <> 'dev'",
                    (nome,)
                )
                return cursor.fetchone()
        finally:
            connection.close()

    @staticmethod
    def buscar_todos_usuarios(incluir_inativos=False, incluir_dev=False):
        # Contas 'dev' não são elegíveis como professoras e só aparecem quando solicitado em área administrativa.
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                filtros = []
                if not incluir_inativos:
                    filtros.append("ativo = true")
                if not incluir_dev:
                    filtros.append("perfil <> 'dev'")
                where_sql = f"WHERE {' AND '.join(filtros)}" if filtros else ""
                cursor.execute(f"SELECT id, nome, email, ativo, perfil FROM usuarios {where_sql} ORDER BY nome")
                return cursor.fetchall()
        finally:
            connection.close()

    @staticmethod
    def buscar_usuario_id(id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, email, ativo, perfil FROM usuarios WHERE id = %s",
                    (id,)
                )
                return cursor.fetchone()
        finally:
            connection.close()

    @staticmethod
    def usuario_pode_ser_professor(id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT 1 FROM usuarios WHERE id = %s AND ativo = true AND perfil IN ('admin', 'professor')",
                    (id,)
                )
                return cursor.fetchone() is not None
        finally:
            connection.close()

    @staticmethod
    def alterar_perfil(id, perfil):
        # Nunca promove para 'dev' nem altera uma conta 'dev'.
        if perfil not in ("admin", "professor"):
            raise ValueError("Perfil inválido")
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE usuarios SET perfil = %s WHERE id = %s AND perfil <> 'dev'",
                    (perfil, id)
                )
                connection.commit()
                return cursor.rowcount > 0
        finally:
            connection.close()

    @staticmethod
    def alterar_ativo(id, ativo):
        # Ativa ou desativa o acesso. Nunca altera uma conta 'dev'.
        if not isinstance(ativo, bool):
            raise ValueError("ativo deve ser booleano")
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE usuarios SET ativo = %s WHERE id = %s AND perfil <> 'dev'",
                    (ativo, id)
                )
                connection.commit()
                return cursor.rowcount > 0
        finally:
            connection.close()

    @staticmethod
    def atualizar_usuario(id, nome, email, senha_hash=None):
        # Nunca altera o perfil em uma atualização comum de dados cadastrais.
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
                cursor.execute("UPDATE usuarios SET ativo = false WHERE id = %s AND perfil <> 'dev'", (id,))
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
                    "SELECT id, nome, email, ativo, perfil FROM usuarios WHERE email = %s",
                    (email,)
                )
                usuario = cursor.fetchone()
                if not usuario:
                    return None
                return {
                    "id": usuario["id"],
                    "nome": usuario["nome"],
                    "email": usuario["email"],
                    "ativo": usuario.get("ativo", True),
                    "perfil": usuario.get("perfil")
                }
        finally:
            connection.close()

    @staticmethod
    def login_usuario(email, senha):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, email, senha, ativo, perfil FROM usuarios WHERE email = %s",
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
                    "email": usuario["email"],
                    "perfil": usuario["perfil"]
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
