from config.database import get_connection
from datetime import datetime
from zoneinfo import ZoneInfo


class AuditoriaModel:

    @staticmethod
    def registrar_no_cursor(cursor, entidade, acao, entidade_id, titulo, subtitulo=None, usuario_id=None):
        """Registra um evento de auditoria usando um cursor de transação existente."""
        usuario_nome = None
        if usuario_id:
            cursor.execute("SELECT nome FROM public.usuarios WHERE id = %s", (usuario_id,))
            user_row = cursor.fetchone()
            if user_row:
                usuario_nome = user_row["nome"]

        cursor.execute("""
            INSERT INTO public.auditoria (entidade, acao, entidade_id, titulo, subtitulo, usuario_id, usuario_nome, criado_em)
            VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
        """, (entidade, acao, entidade_id, titulo, subtitulo, usuario_id, usuario_nome))

    @staticmethod
    def registrar(entidade, acao, entidade_id, titulo, subtitulo=None, usuario_id=None):
        """Registra um evento de auditoria abrindo uma nova conexão."""
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                AuditoriaModel.registrar_no_cursor(cursor, entidade, acao, entidade_id, titulo, subtitulo, usuario_id)
                connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def listar(limite=100):
        """Lista os registros de auditoria ordenados pelos mais recentes."""
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT id, entidade, acao, entidade_id, titulo, subtitulo, usuario_id, usuario_nome, criado_em
                    FROM public.auditoria
                    ORDER BY criado_em DESC
                    LIMIT %s
                """, (limite,))
                linhas = cursor.fetchall()
                resultado = []
                for r in linhas:
                    resultado.append({
                        "id": r["id"],
                        "entidade": r["entidade"],
                        "acao": r["acao"],
                        "entidade_id": r["entidade_id"],
                        "titulo": r["titulo"],
                        "subtitulo": r["subtitulo"] or "",
                        "usuario_id": r["usuario_id"],
                        "usuario_nome": r["usuario_nome"] or "Não informado",
                        "criado_em": r["criado_em"].isoformat() if hasattr(r["criado_em"], "isoformat") else str(r["criado_em"])
                    })
                return resultado
        finally:
            connection.close()
