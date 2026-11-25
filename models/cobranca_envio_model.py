from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from config.database import get_connection


class CobrancaEnvioModel:
    @staticmethod
    def _obter_cobranca_elegivel(cur, mensalidade_id, hoje):
        # Mesmo lock utilizado pelo registro de pagamento; impede alteração concorrente
        # do saldo enquanto a elegibilidade é avaliada nesta transação.
        cur.execute('''
            SELECT m.id, m.valor, m.vencimento, m.situacao, a.telefone,
                   a.nome AS aluno_nome, pl.nome AS plano_nome
            FROM public.mensalidades m
            JOIN public.alunos a ON a.id = m.aluno_id
            LEFT JOIN public.aluno_planos ap ON ap.id = m.aluno_plano_id AND ap.aluno_id = m.aluno_id
            LEFT JOIN public.planos pl ON pl.id = ap.plano_id
            WHERE m.id = %s FOR UPDATE OF m
        ''', (mensalidade_id,))
        row = cur.fetchone()
        if not row or row['situacao'] != 'ativa' or row['vencimento'] != hoje:
            return None
        telefone = ''.join(c for c in (row['telefone'] or '') if c in '0123456789')
        if len(telefone) in (10, 11):
            telefone = '55' + telefone
        if len(telefone) not in (12, 13) or not telefone.startswith('55'):
            return None
        cur.execute('''
            SELECT COALESCE(SUM(pm.valor_alocado), 0) AS valor_pago
            FROM public.pagamento_mensalidades pm
            JOIN public.pagamentos p ON p.id = pm.pagamento_id AND p.aluno_id = pm.aluno_id
            WHERE pm.mensalidade_id = %s AND p.situacao = 'confirmado'
        ''', (mensalidade_id,))
        saldo = row['valor'] - cur.fetchone()['valor_pago']
        if saldo <= 0:
            return None
        return {
            'telefone': telefone,
            'saldo': f'{saldo:.2f}',
            'aluno_nome': row['aluno_nome'],
            'plano_nome': row['plano_nome'],
            'vencimento': row['vencimento'].isoformat(),
        }

    @staticmethod
    def reservar(mensalidade_id, data_referencia, execution_id):
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
                if str(hoje) != str(data_referencia) or not CobrancaEnvioModel._obter_cobranca_elegivel(cur, mensalidade_id, hoje):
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
    def recuperar_reserva_do_primeiro_horario(mensalidade_id, data_referencia, execution_id):
        agora = datetime.now(ZoneInfo('America/Sao_Paulo'))
        limite = agora.replace(hour=9, minute=0, second=0, microsecond=0)
        if str(agora.date()) != str(data_referencia) or agora < limite:
            return None

        # Uma reserva sem autorização ainda não chegou ao nó de envio.
        # A troca de titularidade invalida a autorização da execução anterior.
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE automacoes.cobranca_envios
                       SET execution_id = %s, atualizado_em = %s
                     WHERE mensalidade_id = %s
                       AND data_referencia = %s
                       AND status = 'reservado'
                       AND atualizado_em < %s
                       AND execution_id <> %s
                     RETURNING id
                """, (execution_id, agora, mensalidade_id, data_referencia, limite, execution_id))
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
                    return None
                cobranca = CobrancaEnvioModel._obter_cobranca_elegivel(cur, row['mensalidade_id'], hoje)
                if cobranca is None:
                    cur.execute('''UPDATE automacoes.cobranca_envios
                                   SET status = 'inelegivel', atualizado_em = now()
                                   WHERE id = %s''', (str(reserva_id),))
                    conn.commit()
                    return None
                # Consome a autorização na mesma transação da checagem; uma segunda
                # chamada (inclusive concorrente) nunca pode liberar outro envio.
                cur.execute('''UPDATE automacoes.cobranca_envios
                               SET status = 'autorizado', atualizado_em = now()
                               WHERE id = %s AND status = 'reservado'
                               RETURNING id''', (str(reserva_id),))
                autorizado = cur.fetchone() is not None
            conn.commit()
            return cobranca if autorizado else None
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
