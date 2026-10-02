from uuid import uuid4
from config.database import get_connection


class CobrancaEnvioModel:
    @staticmethod
    def reservar(mensalidade_id, data_referencia, execution_id):
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute('''
                    INSERT INTO automacoes.cobranca_envios
                        (id, mensalidade_id, data_referencia, execution_id)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (mensalidade_id) DO NOTHING
                    RETURNING id
                ''', (str(uuid4()), mensalidade_id, data_referencia, execution_id))
                row = cur.fetchone()
            conn.commit()
            return str(row['id']) if row else None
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
                      AND (status = 'reservado' OR evolution_message_id = %s)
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
