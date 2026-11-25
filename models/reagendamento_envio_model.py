import re
import secrets
from contextlib import closing
from datetime import datetime, time, timedelta
from uuid import uuid4

from psycopg2.errors import UniqueViolation

from config.database import get_connection
from models.turmas_aluno_model import ReagendamentoError, TurmasAlunoModel
from services.token_reagendamento_service import TokenReagendamentoService, agora_sao_paulo


def _telefone_whatsapp(value):
    numero = re.sub(r"[^0-9]", "", str(value or ""))
    if len(numero) in (10, 11):
        numero = "55" + numero
    return numero if re.fullmatch(r"55[1-9][0-9][2-9][0-9]{7,8}", numero) else None


MAX_TENTATIVAS_CODIGO_CURTO = 5


def _gravar_autorizacao(cursor, reserva_id, token):
    """Autoriza a reserva com um código curto único; retorna (codigo, linha)."""
    for tentativa in range(1, MAX_TENTATIVAS_CODIGO_CURTO + 1):
        codigo_curto = secrets.token_urlsafe(9)
        # Sem o savepoint, a colisão abortaria a transação inteira no PostgreSQL.
        cursor.execute("SAVEPOINT codigo_curto")
        try:
            cursor.execute(
                """
                UPDATE automacoes.reagendamento_envios
                SET status = 'autorizado', autorizado_em = clock_timestamp(),
                    codigo_curto = %s, token_assinado = %s
                WHERE id = %s AND reservado_em > clock_timestamp() - interval '2 minutes'
                RETURNING id
                """,
                (codigo_curto, token, reserva_id),
            )
        except UniqueViolation:
            cursor.execute("ROLLBACK TO SAVEPOINT codigo_curto")
            if tentativa == MAX_TENTATIVAS_CODIGO_CURTO:
                raise
            continue
        return codigo_curto, cursor.fetchone()


def _ocorrencia_elegivel(payload, agora):
    data, _, aula = TokenReagendamentoService.extrair_referencia_original(payload)
    return data == agora.date() + timedelta(days=1) and aula <= agora + timedelta(hours=24)


def _dados_atuais(payload, agora, *, cursor=None):
    if not _ocorrencia_elegivel(payload, agora):
        return None
    contexto = TurmasAlunoModel.buscar_contexto_reagendamento(payload["turma_aluno_id"], cursor=cursor)
    try:
        data, horario, aula, expira = TurmasAlunoModel.validar_contexto_reagendamento(
            contexto, payload, agora_sp=agora
        )
    except ReagendamentoError:
        return None
    _, _, aula_original = TokenReagendamentoService.extrair_referencia_original(payload)
    telefone = _telefone_whatsapp(contexto.get("telefone"))
    if aula != aula_original or not telefone:
        return None
    return contexto, data, horario, expira, telefone


class ReagendamentoEnvioModel:
    @staticmethod
    def reservar(payload, execution_id):
        dados = _dados_atuais(payload, agora_sao_paulo())
        if dados is None:
            return None
        _, data, _, expira, _ = dados
        reserva_id = str(uuid4())
        with closing(get_connection()) as connection, connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO automacoes.reagendamento_envios AS atual
                    (id, turma_aluno_id, aluno_id, data_aula, expira_em, execution_id)
                SELECT %s, %s, %s, %s, %s, %s
                WHERE NOT EXISTS (
                    SELECT 1 FROM public.auditoria
                    WHERE entidade = 'notificacao_reagendamento' AND acao = 'enviado'
                      AND entidade_id = %s AND titulo = %s
                )
                ON CONFLICT (turma_aluno_id, data_aula) DO UPDATE SET
                    id = EXCLUDED.id,
                    aluno_id = EXCLUDED.aluno_id,
                    expira_em = EXCLUDED.expira_em,
                    execution_id = EXCLUDED.execution_id,
                    reservado_em = clock_timestamp()
                WHERE atual.status = 'reservado'
                  AND atual.reservado_em <= clock_timestamp() - interval '2 minutes'
                RETURNING id
                """,
                (
                    reserva_id, payload["turma_aluno_id"], payload["aluno_id"], data,
                    expira, execution_id, payload["turma_aluno_id"], data.isoformat(),
                ),
            )
            return reserva_id if cursor.fetchone() else None

    @staticmethod
    def autorizar(reserva_id, execution_id):
        with closing(get_connection()) as connection, connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT turma_aluno_id, aluno_id, data_aula, expira_em
                FROM automacoes.reagendamento_envios
                WHERE id = %s AND execution_id = %s AND status = 'reservado'
                  AND reservado_em > clock_timestamp() - interval '2 minutes'
                FOR UPDATE
                """,
                (reserva_id, execution_id),
            )
            reserva = cursor.fetchone()
            if not reserva:
                return None
            cursor.execute(
                """
                SELECT ta.id FROM public.turmas_aluno ta
                JOIN public.turmas t ON t.id = ta.turma_id
                JOIN public.alunos al ON al.id = ta.aluno_id
                WHERE ta.id = %s FOR SHARE OF ta, t, al
                """,
                (reserva["turma_aluno_id"],),
            )
            if not cursor.fetchone():
                return None
            cursor.execute(
                """
                SELECT 1 FROM public.auditoria
                WHERE entidade = 'notificacao_reagendamento' AND acao = 'enviado'
                  AND entidade_id = %s AND titulo = %s
                """,
                (reserva["turma_aluno_id"], reserva["data_aula"].isoformat()),
            )
            if cursor.fetchone():
                return None
            dados = _dados_atuais(reserva, agora_sao_paulo(), cursor=cursor)
            if dados is None:
                return None
            contexto, data, horario, expira, telefone = dados
            token = TokenReagendamentoService.gerar_token(
                reserva["aluno_id"], reserva["turma_aluno_id"], expira, novo_envio=True
            )
            codigo_curto, autorizada = _gravar_autorizacao(cursor, reserva_id, token)
            if not autorizada:
                return None
            link = TokenReagendamentoService.montar_link_curto(codigo_curto)
            return {
                "telefone": telefone,
                "link": link,
                "aluno_nome": contexto["aluno_nome"],
                "data": data.isoformat(),
                "horario_inicio": horario.strftime("%H:%M"),
                "enviar_ate": min(expira, datetime.combine(data, time.min, tzinfo=expira.tzinfo)).isoformat(),
            }

    @staticmethod
    def buscar_token_por_codigo_curto(codigo_curto):
        with closing(get_connection()) as connection, connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT token_assinado FROM automacoes.reagendamento_envios
                WHERE codigo_curto = %s
                """,
                (codigo_curto,),
            )
            registro = cursor.fetchone()
            return registro["token_assinado"] if registro else None

    @staticmethod
    def registrar_resultado(reserva_id, execution_id, status, message_id):
        with closing(get_connection()) as connection, connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT status, message_id FROM automacoes.reagendamento_envios
                WHERE id = %s AND execution_id = %s
                FOR UPDATE
                """,
                (reserva_id, execution_id),
            )
            reserva = cursor.fetchone()
            if not reserva:
                return False
            if reserva["status"] == status:
                return reserva["message_id"] == message_id
            if reserva["status"] != "autorizado":
                return False
            cursor.execute(
                """
                UPDATE automacoes.reagendamento_envios
                SET status = %s, message_id = %s, concluido_em = clock_timestamp()
                WHERE id = %s
                RETURNING turma_aluno_id, aluno_id, data_aula
                """,
                (status, message_id, reserva_id),
            )
            registro = cursor.fetchone()
            if status == "enviado":
                cursor.execute(
                    """
                    INSERT INTO public.auditoria
                        (entidade, acao, entidade_id, titulo, subtitulo, usuario_id, usuario_nome, criado_em)
                    VALUES ('notificacao_reagendamento', 'enviado', %s, %s, %s, %s, 'n8n', NOW())
                    """,
                    (registro["turma_aluno_id"], registro["data_aula"].isoformat(), message_id, registro["aluno_id"]),
                )
            return True
