from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from config.database import get_connection


class CobrancaEnvioModel:
    @staticmethod
    def _elegivel(cur, mensalidade_id, hoje):
        # Mesmo lock utilizado pelo registro de pagamento; impede alteração concorrente
        # do saldo enquanto a elegibilidade é avaliada nesta transação.
        cur.execute('''
            SELECT m.id, m.valor, m.vencimento, m.situacao, a.telefone
            FROM public.mensalidades m
            JOIN public.alunos a ON a.id = m.aluno_id
            WHERE m.id = %s FOR UPDATE OF m
        ''', (mensalidade_id,))
        row = cur.fetchone()
        if not row or row['situacao'] != 'ativa' or row['vencimento'] != hoje or not (row['telefone'] or '').strip():
            return False
        cur.execute('''
            SELECT COALESCE(SUM(pm.valor_alocado), 0) AS valor_pago
            FROM public.pagamento_mensalidades pm
            JOIN public.pagamentos p ON p.id = pm.pagamento_id AND p.aluno_id = pm.aluno_id
            WHERE pm.mensalidade_id = %s AND p.situacao = 'confirmado'
        ''', (mensalidade_id,))
        return cur.fetchone()['valor_pago'] < row['valor']

    @staticmethod
    def reservar(mensalidade_id, data_referencia, execution_id):
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
                if str(hoje) != str(data_referencia) or not CobrancaEnvioModel._elegivel(cur, mensalidade_id, hoje):
                    conn.rollback()
                    return None
                cur.execute('''
                    INSERT INTO automacoes.cobranca_envios
                        (id, mensalidade_id, data_referencia, execution_id)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (mensalidade_id, data_referencia) DO NOTHING
                    RETURNING id
                ''', (str(uuid4()), mensalidade_id, hoje, execution_id))
                row = cur.fetchone()
            conn.commit()
            return str(row['id']) if row else None
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def revalidar(reserva_id, execution_id):
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute('''
                    SELECT mensalidade_id, data_referencia, status
                    FROM automacoes.cobranca_envios
                    WHERE id = %s AND execution_id = %s FOR UPDATE
                ''', (str(reserva_id), execution_id))
                row = cur.fetchone()
                hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
                if not row or row['status'] != 'reservado' or row['data_referencia'] != hoje:
                    conn.rollback()
                    return False
                if not CobrancaEnvioModel._elegivel(cur, row['mensalidade_id'], hoje):
                    cur.execute('''UPDATE automacoes.cobranca_envios
                                   SET status = 'inelegivel', atualizado_em = now()
                                   WHERE id = %s''', (str(reserva_id),))
                    conn.commit()
                    return False
                # Consome a autorização na mesma transação da checagem; uma segunda
                # chamada (inclusive concorrente) nunca pode liberar outro envio.
                cur.execute('''UPDATE automacoes.cobranca_envios
                               SET status = 'autorizado', atualizado_em = now()
                               WHERE id = %s AND status = 'reservado'
                               RETURNING id''', (str(reserva_id),))
                autorizado = cur.fetchone() is not None
            conn.commit()
            return autorizado
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def registrar_aceite(reserva_id, execution_id, message_id):
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute('''
                    UPDATE automacoes.cobranca_envios
                    SET status = 'aceito_pela_api', evolution_message_id = %s,
                        atualizado_em = now()
                    WHERE id = %s AND execution_id = %s
                      AND (status = 'autorizado' OR (status = 'aceito_pela_api' AND evolution_message_id = %s))
                    RETURNING id
                ''', (message_id, str(reserva_id), execution_id, message_id))
                row = cur.fetchone()
            conn.commit()
            return row is not None
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def registrar_falha(reserva_id, execution_id, motivo):
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute('''UPDATE automacoes.cobranca_envios
                               SET status = 'falha_ambigua', motivo_falha = %s, atualizado_em = now()
                               WHERE id = %s AND execution_id = %s AND status IN ('reservado', 'autorizado')
                               RETURNING id''', (motivo, str(reserva_id), execution_id))
                row = cur.fetchone()
            conn.commit()
            return row is not None
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
