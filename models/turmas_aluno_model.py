import logging
from datetime import date, datetime, timedelta
from config.database import get_connection
from models.turmas_model import (
    CAPACIDADE_PADRAO_TURMA,
    NOMES_DIAS_SEMANA,
    normalizar_data,
    normalizar_horario,
    turma_ocorre_na_data,
    _serializar_turma,
)
from services.token_reagendamento_service import (
    TokenReagendamentoService,
    agora_sao_paulo,
    normalizar_datetime_sao_paulo,
    obter_fuso_sao_paulo,
)

TIPOS_RECORRENCIA_ALUNO = ("diaria", "semanal", "mensal", "pontual", "reposicao", "avulsa")
TIPOS_RECORRENCIA_FIXA_ALUNO = ("diaria", "semanal", "mensal")
DIAS_JANELA_REAGENDAMENTO = 7

logger = logging.getLogger(__name__)


class CapacidadeTurmaExcedidaError(Exception):
    pass


class MatriculaDuplicadaTurmaError(Exception):
    pass


class ReagendamentoError(Exception):
    status_code = 400

    def __init__(self, mensagem, status_code=None):
        super().__init__(mensagem)
        if status_code is not None:
            self.status_code = status_code


class ReservaReagendamentoNaoEncontradaError(ReagendamentoError):
    status_code = 404


class ReservaReagendamentoInativaError(ReagendamentoError):
    status_code = 409


class TokenAlunoIncompativelError(ReagendamentoError):
    status_code = 403


class PrazoReagendamentoExpiradoError(ReagendamentoError):
    status_code = 409


class ReagendamentoJaRealizadoError(ReagendamentoError):
    status_code = 409


class TurmaIncompativelReagendamentoError(ReagendamentoError):
    status_code = 400


class NotificacaoReagendamentoJaEnviadaError(ReagendamentoError):
    status_code = 409


def aluno_programado_na_data(vinculo, data_alvo):
    if not vinculo.get("ativo", True):
        return False
    data_inicio = normalizar_data(vinculo.get("data_inicio"), obrigatorio=False)
    data_fim = normalizar_data(vinculo.get("data_fim"), obrigatorio=False)
    if data_inicio and data_alvo < data_inicio:
        return False
    if data_fim and data_alvo > data_fim:
        return False

    tipo = (vinculo.get("tipo_recorrencia") or "semanal").lower()
    if tipo == "diaria":
        return True
    if tipo in ("pontual", "reposicao", "avulsa"):
        return data_inicio == data_alvo
    if tipo == "mensal":
        dia_mes = vinculo.get("dia_mes") or (data_inicio.day if data_inicio else None)
        return dia_mes == data_alvo.day
    if tipo == "semanal":
        dias = vinculo.get("dias_semana")
        if dias:
            return data_alvo.weekday() in dias
        if data_inicio:
            return data_inicio.weekday() == data_alvo.weekday()
        return False
    return False


def _eh_marcador_ocorrencia_reagendada(vinculo, data_alvo=None):
    if bool(vinculo.get("ativo", True)):
        return False
    if (vinculo.get("tipo_recorrencia") or "").lower() != "reposicao":
        return False
    ini = normalizar_data(vinculo.get("data_inicio"), obrigatorio=False)
    fim = normalizar_data(vinculo.get("data_fim"), obrigatorio=False)
    if ini is None or fim is None or ini != fim:
        return False
    if data_alvo is not None and ini != data_alvo:
        return False
    return True


def _filtrar_vinculos_ativos_na_data(vinculos, data_alvo, turma_id_padrao=None):
    reagendados = set()
    for v in vinculos or []:
        if _eh_marcador_ocorrencia_reagendada(v, data_alvo):
            tid = v.get("turma_id", turma_id_padrao)
            aid = v.get("aluno_id")
            if tid is not None and aid is not None:
                reagendados.add((int(tid), int(aid)))

    ativos = []
    alunos_vistos = set()
    for v in vinculos or []:
        if not v.get("ativo", True):
            continue
        if not aluno_programado_na_data(v, data_alvo):
            continue
        tid = v.get("turma_id", turma_id_padrao)
        aid = v.get("aluno_id")
        tipo_v = (v.get("tipo_recorrencia") or "semanal").lower()
        if (
            tipo_v in TIPOS_RECORRENCIA_FIXA_ALUNO
            and tid is not None
            and aid is not None
            and (int(tid), int(aid)) in reagendados
        ):
            continue
        chave_aluno = (
            int(tid) if tid is not None else None,
            int(aid) if aid is not None else id(v),
        )
        if chave_aluno in alunos_vistos:
            continue
        alunos_vistos.add(chave_aluno)
        ativos.append(v)

    return ativos


def _serializar_vinculo(row):
    if not row:
        return None
    dias = list(row.get("dias_semana")) if row.get("dias_semana") is not None else None
    nomes_dias = [NOMES_DIAS_SEMANA[d] for d in dias if 0 <= d <= 6] if dias else []
    res = {
        "id": row["id"],
        "turma_id": row["turma_id"],
        "aluno_id": row["aluno_id"],
        "tipo_recorrencia": row["tipo_recorrencia"],
        "dias_semana": dias,
        "dias_semana_nomes": nomes_dias,
        "dia_mes": row.get("dia_mes"),
        "data_inicio": str(row["data_inicio"]) if row.get("data_inicio") else None,
        "data_fim": str(row["data_fim"]) if row.get("data_fim") else None,
        "ativo": bool(row.get("ativo", True)),
        "created_by": row.get("created_by"),
        "updated_by": row.get("updated_by"),
        "created_at": str(row["created_at"]) if row.get("created_at") else None,
        "updated_at": str(row["updated_at"]) if row.get("updated_at") else None,
    }
    if "aluno_nome" in row:
        res["aluno_nome"] = row.get("aluno_nome")
    if "email" in row:
        res["email"] = row.get("email")
    if "telefone" in row:
        res["telefone"] = row.get("telefone")
    if "turma_nome" in row:
        res["turma_nome"] = row.get("turma_nome")
    if "professor_nome" in row:
        res["professor_nome"] = row.get("professor_nome")
    if "horario_inicio" in row and row.get("horario_inicio") is not None:
        res["horario_inicio"] = str(row["horario_inicio"])[:5]
    if "horario_fim" in row and row.get("horario_fim") is not None:
        res["horario_fim"] = str(row["horario_fim"])[:5]
    return res


def _formatar_resumo_aula(turma_id, turma_nome, data_aula, horario_inicio, horario_fim, professor_nome=None, usuario_id=None, vinculo_id=None):
    data_iso = data_aula.isoformat() if isinstance(data_aula, date) else str(data_aula)[:10]
    h_ini = str(horario_inicio)[:5] if horario_inicio is not None else ""
    h_fim = str(horario_fim)[:5] if horario_fim is not None else ""
    prof = professor_nome or (f"Professor #{usuario_id}" if usuario_id else "Professor")
    resumo = {
        "id": f"{turma_id}-{data_iso}",
        "turma_id": turma_id,
        "turmaId": turma_id,
        "data": data_iso,
        "nome": turma_nome,
        "horario_inicio": h_ini,
        "horarioInicio": h_ini,
        "horario_fim": h_fim,
        "horarioFim": h_fim,
        "professor_nome": prof,
        "professorNome": prof,
    }
    if vinculo_id is not None:
        resumo["turma_aluno_id"] = vinculo_id
        resumo["turmaAlunoId"] = vinculo_id
    return resumo


class TurmasAlunoModel:

    @staticmethod
    def _obter_capacidade_turma(turma):
        return CAPACIDADE_PADRAO_TURMA

    @staticmethod
    def _validar_capacidade_cursor(cursor, turma, novo_vinculo, ignorar_vinculo_id=None):
        capacidade = TurmasAlunoModel._obter_capacidade_turma(turma)
        sql = """
            SELECT id, turma_id, aluno_id, tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim, ativo
            FROM public.turmas_aluno
            WHERE turma_id = %s
              AND (
                  ativo = TRUE
                  OR (ativo = FALSE AND tipo_recorrencia = 'reposicao' AND data_inicio = data_fim)
              )
        """
        params = [turma["id"]]
        if ignorar_vinculo_id is not None:
            sql += " AND id != %s"
            params.append(ignorar_vinculo_id)
        cursor.execute(sql, tuple(params))
        existentes = cursor.fetchall() or []

        tipo_novo = novo_vinculo["tipo_recorrencia"]
        if tipo_novo in ("pontual", "reposicao", "avulsa"):
            data_alvo = novo_vinculo["data_inicio"]
            ocupados = len(
                _filtrar_vinculos_ativos_na_data(
                    existentes,
                    data_alvo,
                    turma_id_padrao=turma["id"],
                )
            )
            if ocupados >= capacidade:
                raise CapacidadeTurmaExcedidaError(
                    f"Capacidade máxima da turma ({capacidade} alunos) atingida para a data {data_alvo}"
                )
        elif tipo_novo == "semanal":
            data_ini_novo = normalizar_data(novo_vinculo.get("data_inicio"), obrigatorio=False) or date.today()
            data_fim_novo = normalizar_data(novo_vinculo.get("data_fim"), obrigatorio=False)
            dias_alvo = novo_vinculo.get("dias_semana") or [data_ini_novo.weekday()]
            for dia in dias_alvo:
                dia_int = int(dia)
                offset = (dia_int - data_ini_novo.weekday()) % 7
                primeira_data_dia = data_ini_novo + timedelta(days=offset)
                datas_verificar = []
                if data_fim_novo is None or primeira_data_dia <= data_fim_novo:
                    datas_verificar.append(primeira_data_dia)
                for v in existentes:
                    if not v.get("ativo", True):
                        continue
                    if (v.get("tipo_recorrencia") or "").lower() in ("pontual", "reposicao", "avulsa"):
                        d_v = normalizar_data(v.get("data_inicio"), obrigatorio=False)
                        if (
                            d_v is not None
                            and d_v.weekday() == dia_int
                            and d_v >= primeira_data_dia
                            and (data_fim_novo is None or d_v <= data_fim_novo)
                            and d_v not in datas_verificar
                        ):
                            datas_verificar.append(d_v)
                for data_verif in datas_verificar:
                    ocupados = len(
                        _filtrar_vinculos_ativos_na_data(
                            existentes,
                            data_verif,
                            turma_id_padrao=turma["id"],
                        )
                    )
                    if ocupados >= capacidade:
                        nome_dia = NOMES_DIAS_SEMANA[dia_int]
                        raise CapacidadeTurmaExcedidaError(
                            f"Capacidade máxima da turma ({capacidade} alunos) atingida para {nome_dia}"
                        )
        else:
            fixos = sum(
                1 for v in existentes
                if v.get("ativo", True)
                and (v.get("tipo_recorrencia") or "semanal").lower() in TIPOS_RECORRENCIA_FIXA_ALUNO
            )
            if fixos >= capacidade:
                raise CapacidadeTurmaExcedidaError(
                    f"Capacidade máxima da turma ({capacidade} alunos) atingida"
                )

    @staticmethod
    def associar_aluno_a_turma(
        turma_id,
        aluno_id,
        tipo_recorrencia="semanal",
        dias_semana=None,
        dia_mes=None,
        data_inicio=None,
        data_fim=None,
        ativo=True,
        usuario_logado_id=None,
    ):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, nome, horario_inicio, horario_fim, tipo_recorrencia,
                           dias_semana, dia_mes, data_inicio, data_fim, capacidade_maxima, ativo
                    FROM public.turmas
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (turma_id,),
                )
                turma = cursor.fetchone()
                if not turma:
                    raise LookupError("Turma não encontrada")

                cursor.execute("SELECT id FROM public.alunos WHERE id = %s", (aluno_id,))
                if not cursor.fetchone():
                    raise LookupError("Aluno não encontrado")

                if dias_semana is None and tipo_recorrencia == "semanal":
                    dias_semana = turma.get("dias_semana") or ([data_inicio.weekday()] if data_inicio else None)

                if dia_mes is None and tipo_recorrencia == "mensal":
                    dia_mes = turma.get("dia_mes") or (data_inicio.day if data_inicio else None)

                novo_vinculo = {
                    "turma_id": turma_id,
                    "aluno_id": aluno_id,
                    "tipo_recorrencia": tipo_recorrencia,
                    "dias_semana": dias_semana,
                    "dia_mes": dia_mes,
                    "data_inicio": data_inicio,
                    "data_fim": data_fim,
                    "ativo": ativo,
                }

                if ativo:
                    TurmasAlunoModel._validar_capacidade_cursor(cursor, turma, novo_vinculo)

                cursor.execute(
                    """
                    INSERT INTO public.turmas_aluno (
                        turma_id, aluno_id, tipo_recorrencia, dias_semana,
                        dia_mes, data_inicio, data_fim, ativo, created_by
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, turma_id, aluno_id, tipo_recorrencia, dias_semana,
                              dia_mes, data_inicio, data_fim, ativo, created_by, updated_by,
                              created_at, updated_at
                    """,
                    (
                        turma_id,
                        aluno_id,
                        tipo_recorrencia,
                        dias_semana,
                        dia_mes,
                        data_inicio,
                        data_fim,
                        ativo,
                        usuario_logado_id,
                    ),
                )
                criado = cursor.fetchone()
                connection.commit()
                return _serializar_vinculo(criado)
        except Exception as e:
            connection.rollback()
            msg = str(e).lower()
            if "duplicate" in msg or "unique" in msg or "uq_turmas_aluno_ativo" in msg:
                raise MatriculaDuplicadaTurmaError("Aluno já possui matrícula ativa nesta turma")
            raise
        finally:
            connection.close()

    @staticmethod
    def atualizar_vinculo_turma_aluno(
        vinculo_id,
        tipo_recorrencia,
        dias_semana,
        dia_mes,
        data_inicio,
        data_fim,
        ativo=True,
        usuario_logado_id=None,
    ):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, turma_id, aluno_id FROM public.turmas_aluno WHERE id = %s",
                    (vinculo_id,),
                )
                referencia = cursor.fetchone()
                if not referencia:
                    return None

                cursor.execute(
                    """
                    SELECT id, nome, capacidade_maxima, dias_semana, dia_mes
                    FROM public.turmas
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (referencia["turma_id"],),
                )
                turma = cursor.fetchone()

                cursor.execute(
                    "SELECT id, turma_id, aluno_id FROM public.turmas_aluno WHERE id = %s FOR UPDATE",
                    (vinculo_id,),
                )
                existente = cursor.fetchone()
                if not existente:
                    return None

                novo_vinculo = {
                    "turma_id": existente["turma_id"],
                    "aluno_id": existente["aluno_id"],
                    "tipo_recorrencia": tipo_recorrencia,
                    "dias_semana": dias_semana,
                    "dia_mes": dia_mes,
                    "data_inicio": data_inicio,
                    "data_fim": data_fim,
                    "ativo": ativo,
                }
                if ativo and turma:
                    TurmasAlunoModel._validar_capacidade_cursor(
                        cursor, turma, novo_vinculo, ignorar_vinculo_id=vinculo_id
                    )

                cursor.execute(
                    """
                    UPDATE public.turmas_aluno
                    SET tipo_recorrencia = %s,
                        dias_semana = %s,
                        dia_mes = %s,
                        data_inicio = %s,
                        data_fim = %s,
                        ativo = %s,
                        updated_by = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s
                    RETURNING id, turma_id, aluno_id, tipo_recorrencia, dias_semana,
                              dia_mes, data_inicio, data_fim, ativo, created_by, updated_by,
                              created_at, updated_at
                    """,
                    (
                        tipo_recorrencia,
                        dias_semana,
                        dia_mes,
                        data_inicio,
                        data_fim,
                        ativo,
                        usuario_logado_id,
                        vinculo_id,
                    ),
                )
                atualizado = cursor.fetchone()
                connection.commit()
                return _serializar_vinculo(atualizado)
        except Exception as e:
            connection.rollback()
            msg = str(e).lower()
            if "duplicate" in msg or "unique" in msg or "uq_turmas_aluno_ativo" in msg:
                raise MatriculaDuplicadaTurmaError("Aluno já possui matrícula ativa nesta turma")
            raise
        finally:
            connection.close()

    @staticmethod
    def remover_aluno_da_turma(turma_id=None, aluno_id=None, vinculo_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                if vinculo_id is not None:
                    cursor.execute("DELETE FROM public.turmas_aluno WHERE id = %s", (vinculo_id,))
                else:
                    cursor.execute(
                        "DELETE FROM public.turmas_aluno WHERE turma_id = %s AND aluno_id = %s",
                        (turma_id, aluno_id),
                    )
                connection.commit()
                return cursor.rowcount
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def listar_turmas_aluno(ativo=None):
        """`ativo`: True/False filtra os vínculos; None traz todos."""
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT ta.id, ta.turma_id, ta.aluno_id, ta.tipo_recorrencia,
                           ta.dias_semana, ta.dia_mes, ta.data_inicio, ta.data_fim, ta.ativo,
                           ta.created_by, ta.updated_by, ta.created_at, ta.updated_at,
                           t.nome AS turma_nome, t.horario_inicio, t.horario_fim,
                           al.nome AS aluno_nome, al.email, al.telefone
                    FROM public.turmas_aluno ta
                    INNER JOIN public.turmas t ON ta.turma_id = t.id
                    INNER JOIN public.alunos al ON ta.aluno_id = al.id
                    WHERE %s::boolean IS NULL OR ta.ativo = %s
                    ORDER BY t.nome, al.nome
                    """,
                    (ativo, ativo),
                )
                rows = cursor.fetchall() or []
                return [
                    _serializar_vinculo(r)
                    for r in rows
                    if not _eh_marcador_ocorrencia_reagendada(r)
                ]
        finally:
            connection.close()

    @staticmethod
    def buscar_turma_aluno_por_id(vinculo_id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT ta.id, ta.turma_id, ta.aluno_id, ta.tipo_recorrencia,
                           ta.dias_semana, ta.dia_mes, ta.data_inicio, ta.data_fim, ta.ativo,
                           ta.created_by, ta.updated_by, ta.created_at, ta.updated_at,
                           t.nome AS turma_nome, t.horario_inicio, t.horario_fim,
                           al.nome AS aluno_nome, al.email, al.telefone
                    FROM public.turmas_aluno ta
                    INNER JOIN public.turmas t ON ta.turma_id = t.id
                    INNER JOIN public.alunos al ON ta.aluno_id = al.id
                    WHERE ta.id = %s
                    """,
                    (vinculo_id,),
                )
                return _serializar_vinculo(cursor.fetchone())
        finally:
            connection.close()

    @staticmethod
    def obter_alunos_por_turma(turma_id, apenas_ativos=True):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM public.turmas WHERE id = %s", (turma_id,))
                if not cursor.fetchone():
                    raise LookupError("Turma não encontrada")

                sql = """
                    SELECT ta.id, ta.turma_id, ta.aluno_id, ta.tipo_recorrencia,
                           ta.dias_semana, ta.dia_mes, ta.data_inicio, ta.data_fim, ta.ativo,
                           ta.created_by, ta.updated_by, ta.created_at, ta.updated_at,
                           al.nome AS aluno_nome, al.email, al.telefone
                    FROM public.turmas_aluno ta
                    INNER JOIN public.alunos al ON ta.aluno_id = al.id
                    WHERE ta.turma_id = %s
                """
                if apenas_ativos:
                    sql += " AND ta.ativo = TRUE"
                sql += " ORDER BY al.nome"
                cursor.execute(sql, (turma_id,))
                rows = cursor.fetchall() or []
                return [
                    _serializar_vinculo(r)
                    for r in rows
                    if not _eh_marcador_ocorrencia_reagendada(r)
                ]
        finally:
            connection.close()

    @staticmethod
    def obter_turmas_por_aluno(aluno_id, apenas_ativas=True):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                sql = """
                    SELECT ta.id, ta.turma_id, ta.aluno_id, ta.tipo_recorrencia,
                           ta.dias_semana, ta.dia_mes, ta.data_inicio, ta.data_fim, ta.ativo,
                           ta.created_by, ta.updated_by, ta.created_at, ta.updated_at,
                           t.nome AS turma_nome, t.horario_inicio, t.horario_fim
                    FROM public.turmas_aluno ta
                    INNER JOIN public.turmas t ON ta.turma_id = t.id
                    WHERE ta.aluno_id = %s
                """
                if apenas_ativas:
                    sql += " AND ta.ativo = TRUE AND t.ativo = TRUE"
                sql += " ORDER BY t.horario_inicio, t.nome"
                cursor.execute(sql, (aluno_id,))
                rows = cursor.fetchall() or []
                return [
                    _serializar_vinculo(r)
                    for r in rows
                    if not _eh_marcador_ocorrencia_reagendada(r)
                ]
        finally:
            connection.close()

    @staticmethod
    def resolver_agenda_por_data(data_alvo):
        if not isinstance(data_alvo, date):
            data_alvo = normalizar_data(data_alvo, "data")

        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT t.id, t.nome, t.usuario_id, t.horario_inicio, t.horario_fim,
                           t.tipo_recorrencia, t.dias_semana, t.dia_mes, t.data_inicio, t.data_fim,
                           t.capacidade_maxima, t.ativo, t.created_by, t.updated_by, t.created_at, t.updated_at,
                           u.nome AS professor_nome
                    FROM public.turmas t
                    LEFT JOIN public.usuarios u ON t.usuario_id = u.id
                    WHERE t.ativo = TRUE
                      AND t.data_inicio <= %s
                      AND (t.data_fim IS NULL OR t.data_fim >= %s)
                    ORDER BY t.horario_inicio, t.nome
                    """,
                    (data_alvo, data_alvo),
                )
                todas_turmas = cursor.fetchall() or []
                turmas_do_dia = [t for t in todas_turmas if turma_ocorre_na_data(t, data_alvo)]

                if not turmas_do_dia:
                    return []

                turma_ids = [t["id"] for t in turmas_do_dia]
                cursor.execute(
                    """
                    SELECT ta.id, ta.turma_id, ta.aluno_id, ta.tipo_recorrencia,
                           ta.dias_semana, ta.dia_mes, ta.data_inicio, ta.data_fim, ta.ativo,
                           ta.created_by, ta.updated_by, ta.created_at, ta.updated_at,
                           al.nome AS aluno_nome, al.email, al.telefone
                    FROM public.turmas_aluno ta
                    INNER JOIN public.alunos al ON ta.aluno_id = al.id
                    WHERE ta.turma_id = ANY(%s)
                      AND (
                          ta.ativo = TRUE
                          OR (ta.ativo = FALSE AND ta.tipo_recorrencia = 'reposicao' AND ta.data_inicio = ta.data_fim)
                      )
                      AND ta.data_inicio <= %s
                      AND (ta.data_fim IS NULL OR ta.data_fim >= %s)
                    ORDER BY al.nome
                    """,
                    (turma_ids, data_alvo, data_alvo),
                )
                vinculos = cursor.fetchall() or []
                vinculos_ativos_dia = _filtrar_vinculos_ativos_na_data(vinculos, data_alvo)

                vinculos_por_turma = {}
                for v in vinculos_ativos_dia:
                    vinculos_por_turma.setdefault(v["turma_id"], []).append(_serializar_vinculo(v))

                agenda = []
                for t in turmas_do_dia:
                    serializada = _serializar_turma(t)
                    if t.get("professor_nome"):
                        serializada["professor_nome"] = t.get("professor_nome")
                    alunos_dia = vinculos_por_turma.get(t["id"], [])
                    capacidade = TurmasAlunoModel._obter_capacidade_turma(t)
                    ocupadas = len(alunos_dia)
                    serializada["capacidade_maxima"] = capacidade
                    serializada["data"] = data_alvo.isoformat()
                    serializada["dia_semana_data"] = NOMES_DIAS_SEMANA[data_alvo.weekday()]
                    serializada["vagas_ocupadas"] = ocupadas
                    serializada["vagas_disponiveis"] = max(0, capacidade - ocupadas)
                    serializada["lotada"] = ocupadas >= capacidade
                    serializada["alunos"] = alunos_dia
                    agenda.append(serializada)

                return agenda
        finally:
            connection.close()

    @staticmethod
    def buscar_contexto_reagendamento(vinculo_id, cursor=None):
        if cursor is None:
            connection = get_connection()
            try:
                with connection.cursor() as cursor_interno:
                    return TurmasAlunoModel.buscar_contexto_reagendamento(vinculo_id, cursor=cursor_interno)
            finally:
                connection.close()

        cursor.execute(
            """
            SELECT ta.id, ta.turma_id, ta.aluno_id, ta.tipo_recorrencia,
                   ta.dias_semana, ta.dia_mes, ta.data_inicio, ta.data_fim, ta.ativo,
                   ta.created_by, ta.updated_by, ta.created_at, ta.updated_at,
                   t.nome AS turma_nome, t.usuario_id, t.horario_inicio, t.horario_fim,
                   t.tipo_recorrencia AS turma_tipo_recorrencia,
                   t.dias_semana AS turma_dias_semana,
                   t.dia_mes AS turma_dia_mes,
                   t.data_inicio AS turma_data_inicio,
                   t.data_fim AS turma_data_fim,
                   t.capacidade_maxima,
                   t.ativo AS turma_ativa,
                   t.updated_at AS turma_updated_at,
                   al.nome AS aluno_nome, al.email, al.telefone,
                   COALESCE(al.ativo, TRUE) AS aluno_ativo,
                   u.nome AS professor_nome,
                   ARRAY(
                       SELECT ex.data_inicio
                       FROM public.turmas_aluno ex
                       WHERE ex.turma_id = ta.turma_id
                         AND ex.aluno_id = ta.aluno_id
                         AND ex.ativo = FALSE
                         AND ex.tipo_recorrencia = 'reposicao'
                         AND ex.data_inicio = ex.data_fim
                   ) AS datas_reagendadas,
                    ARRAY(
                        SELECT rc.inicio_original
                        FROM automacoes.reagendamento_consumos rc
                        WHERE rc.turma_aluno_id = ta.id
                    ) AS inicios_reagendados
            FROM public.turmas_aluno ta
            INNER JOIN public.turmas t ON ta.turma_id = t.id
            INNER JOIN public.alunos al ON ta.aluno_id = al.id
            LEFT JOIN public.usuarios u ON t.usuario_id = u.id
            WHERE ta.id = %s
            """,
            (vinculo_id,),
        )
        return cursor.fetchone()

    @staticmethod
    def _foi_reagendado_pelo_aluno_no_mesmo_dia(vinculo_row, turma_row, horario_token, dt_aula_token):
        horario_banco = normalizar_horario(turma_row.get("horario_inicio"))
        if horario_banco == horario_token:
            return False

        tipo_vinculo = (vinculo_row.get("tipo_recorrencia") or "").lower()
        if tipo_vinculo != "reposicao" or vinculo_row.get("updated_by") is not None:
            return False

        ta_updated = vinculo_row.get("updated_at")
        ta_created = vinculo_row.get("created_at")
        if not ta_updated:
            return False

        if ta_created and str(ta_updated) == str(ta_created):
            return False

        try:
            dt_ta_updated = normalizar_datetime_sao_paulo(ta_updated)
            turma_updated = turma_row.get("turma_updated_at") or turma_row.get("updated_at")
            if turma_updated:
                dt_turma_updated = normalizar_datetime_sao_paulo(turma_updated)
                if dt_turma_updated >= dt_ta_updated:
                    return False
            if dt_ta_updated >= (dt_aula_token - timedelta(hours=24)):
                return True
        except Exception:
            return True

        return True

    @staticmethod
    def validar_contexto_reagendamento(contexto, payload_token, agora_sp=None):
        if not contexto:
            raise ReservaReagendamentoNaoEncontradaError("Agendamento não encontrado.")

        if not contexto.get("ativo", True) or not contexto.get("turma_ativa", True) or not contexto.get("aluno_ativo", True):
            raise ReservaReagendamentoInativaError("Este agendamento não está mais ativo.")

        if int(contexto["aluno_id"]) != int(payload_token["aluno_id"]):
            raise TokenAlunoIncompativelError("Este link não pertence ao aluno informado.")

        agora_ref = (
            normalizar_datetime_sao_paulo(agora_sp)
            if agora_sp is not None
            else agora_sao_paulo()
        )
        data_token, horario_token, dt_aula_token = TokenReagendamentoService.extrair_referencia_original(payload_token)
        if dt_aula_token in (contexto.get("inicios_reagendados") or []):
            raise ReagendamentoJaRealizadoError("Este link de reagendamento já foi utilizado.")

        turma_info = {
            "id": contexto["turma_id"],
            "ativo": contexto.get("turma_ativa", True),
            "tipo_recorrencia": contexto.get("turma_tipo_recorrencia") or "semanal",
            "dias_semana": contexto.get("turma_dias_semana"),
            "dia_mes": contexto.get("turma_dia_mes"),
            "data_inicio": contexto.get("turma_data_inicio"),
            "data_fim": contexto.get("turma_data_fim"),
            "horario_inicio": contexto.get("horario_inicio"),
            "turma_updated_at": contexto.get("turma_updated_at"),
        }

        if not aluno_programado_na_data(contexto, data_token) or not turma_ocorre_na_data(turma_info, data_token):
            raise ReagendamentoJaRealizadoError(
                "Este reagendamento já foi realizado ou a sessão original não está mais ativa."
            )

        datas_reagendadas = {
            normalizar_data(d, obrigatorio=False)
            for d in (contexto.get("datas_reagendadas") or [])
            if d is not None
        }
        if (
            (contexto.get("tipo_recorrencia") or "semanal").lower() in TIPOS_RECORRENCIA_FIXA_ALUNO
            and data_token in datas_reagendadas
        ):
            raise ReagendamentoJaRealizadoError(
                "Este reagendamento já foi realizado ou a sessão original não está mais ativa."
            )

        if TurmasAlunoModel._foi_reagendado_pelo_aluno_no_mesmo_dia(contexto, turma_info, horario_token, dt_aula_token):
            raise ReagendamentoJaRealizadoError(
                "Este link de reagendamento já foi utilizado."
            )

        horario_inicio_banco = normalizar_horario(contexto["horario_inicio"])
        fuso = obter_fuso_sao_paulo()
        dt_aula_banco = datetime.combine(data_token, horario_inicio_banco, tzinfo=fuso)
        expira_em_banco = TokenReagendamentoService.calcular_expiracao(data_token, horario_inicio_banco)

        if agora_ref >= expira_em_banco:
            raise PrazoReagendamentoExpiradoError(
                "O prazo para reagendar esta aula encerrou (limite de 2 horas antes do início)."
            )

        return data_token, horario_inicio_banco, dt_aula_banco, expira_em_banco

    @staticmethod
    def listar_opcoes_reagendamento(aluno_id, turma_id_original, data_original, agora_sp=None, dias=DIAS_JANELA_REAGENDAMENTO, data_filtro=None):
        agora_ref = (
            normalizar_datetime_sao_paulo(agora_sp)
            if agora_sp is not None
            else agora_sao_paulo()
        )
        hoje = agora_ref.date()
        fuso = obter_fuso_sao_paulo()
        data_orig = normalizar_data(data_original, "data_original")

        datas_janela = [hoje + timedelta(days=i) for i in range(dias)]
        datas_iso = [d.isoformat() for d in datas_janela]

        if data_filtro is not None:
            data_alvo_filtro = normalizar_data(data_filtro, "data")
            if data_alvo_filtro not in datas_janela:
                raise TurmaIncompativelReagendamentoError(
                    f"A data consultada deve estar dentro dos próximos {dias} dias."
                )
            datas_consulta = [data_alvo_filtro]
        else:
            datas_consulta = datas_janela

        opcoes = []
        for data_alvo in datas_consulta:
            agenda_dia = TurmasAlunoModel.resolver_agenda_por_data(data_alvo) or []
            data_iso = data_alvo.isoformat()

            for turma_dia in agenda_dia:
                tid = int(turma_dia["id"])
                if tid == int(turma_id_original) and data_alvo == data_orig:
                    continue

                h_ini = normalizar_horario(turma_dia["horario_inicio"])
                dt_inicio_turma = datetime.combine(data_alvo, h_ini, tzinfo=fuso)
                if dt_inicio_turma <= agora_ref:
                    continue

                alunos_inscritos = turma_dia.get("alunos") or []
                if any(int(al.get("aluno_id")) == int(aluno_id) for al in alunos_inscritos):
                    continue

                capacidade = TurmasAlunoModel._obter_capacidade_turma(turma_dia)
                ocupadas = len(alunos_inscritos)
                disponiveis = max(0, capacidade - ocupadas)
                lotada = disponiveis == 0
                prof_nome = turma_dia.get("professor_nome") or f"Professor #{turma_dia.get('usuario_id')}"

                opcoes.append({
                    "id": f"{tid}-{data_iso}",
                    "turma_id": tid,
                    "turmaId": tid,
                    "data": data_iso,
                    "dia_semana_data": turma_dia.get("dia_semana_data") or NOMES_DIAS_SEMANA[data_alvo.weekday()],
                    "nome": turma_dia["nome"],
                    "usuario_id": turma_dia["usuario_id"],
                    "professor_nome": prof_nome,
                    "professorNome": prof_nome,
                    "horario_inicio": turma_dia["horario_inicio"],
                    "horarioInicio": turma_dia["horario_inicio"],
                    "horario_fim": turma_dia["horario_fim"],
                    "horarioFim": turma_dia["horario_fim"],
                    "capacidade_maxima": capacidade,
                    "capacidadeMaxima": capacidade,
                    "vagas_ocupadas": ocupadas,
                    "vagasOcupadas": ocupadas,
                    "vagas_disponiveis": disponiveis,
                    "vagasDisponiveis": disponiveis,
                    "lotada": lotada,
                })

        return {
            "datas": datas_iso,
            "aulas": opcoes,
        }

    @staticmethod
    def confirmar_reagendamento_atomico(
        vinculo_id,
        aluno_id,
        payload_token,
        nova_turma_id,
        nova_data,
        agora_sp=None,
    ):
        agora_ref = (
            normalizar_datetime_sao_paulo(agora_sp)
            if agora_sp is not None
            else agora_sao_paulo()
        )
        fuso = obter_fuso_sao_paulo()
        hoje = agora_ref.date()
        nova_data_obj = normalizar_data(nova_data, "data", obrigatorio=True)

        limite_superior_data = hoje + timedelta(days=DIAS_JANELA_REAGENDAMENTO - 1)
        if nova_data_obj < hoje or nova_data_obj > limite_superior_data:
            raise TurmaIncompativelReagendamentoError(
                f"A nova data deve estar dentro dos próximos {DIAS_JANELA_REAGENDAMENTO} dias."
            )

        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, turma_id, aluno_id, tipo_recorrencia, dias_semana, dia_mes,
                           data_inicio, data_fim, ativo, created_by, updated_by, created_at, updated_at
                    FROM public.turmas_aluno
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (vinculo_id,),
                )
                vinculo = cursor.fetchone()
                if not vinculo:
                    raise ReservaReagendamentoNaoEncontradaError("Agendamento não encontrado.")

                if not vinculo.get("ativo", True):
                    raise ReservaReagendamentoInativaError("Este agendamento não está mais ativo.")

                if int(vinculo["aluno_id"]) != int(aluno_id):
                    raise TokenAlunoIncompativelError("Este link não pertence ao aluno informado.")

                cursor.execute(
                    """
                    SELECT id, nome, email, telefone, COALESCE(ativo, TRUE) AS ativo
                    FROM public.alunos
                    WHERE id = %s
                    """,
                    (aluno_id,),
                )
                aluno_row = cursor.fetchone()
                if not aluno_row or not aluno_row.get("ativo", True):
                    raise ReservaReagendamentoInativaError("Cadastro do aluno inativo ou não encontrado.")

                turma_origem_id = int(vinculo["turma_id"])
                turma_destino_id = int(nova_turma_id)
                turmas_locked = {}

                for tid in sorted({turma_origem_id, turma_destino_id}):
                    cursor.execute(
                        """
                        SELECT t.id, t.nome, t.usuario_id, t.horario_inicio, t.horario_fim,
                               t.tipo_recorrencia, t.dias_semana, t.dia_mes, t.data_inicio, t.data_fim,
                               t.capacidade_maxima, t.ativo, t.updated_at AS turma_updated_at,
                               u.nome AS professor_nome
                        FROM public.turmas t
                        LEFT JOIN public.usuarios u ON t.usuario_id = u.id
                        WHERE t.id = %s
                        FOR UPDATE OF t
                        """,
                        (tid,),
                    )
                    t_row = cursor.fetchone()
                    if t_row:
                        turmas_locked[tid] = t_row

                turma_origem = turmas_locked.get(turma_origem_id)
                if not turma_origem or not turma_origem.get("ativo", True):
                    raise ReservaReagendamentoInativaError("A turma original não está mais ativa.")

                cursor.execute(
                    """
                    SELECT id, turma_id, aluno_id, tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim, ativo
                    FROM public.turmas_aluno
                    WHERE aluno_id = %s
                      AND turma_id = ANY(%s)
                      AND id != %s
                    FOR UPDATE
                    """,
                    (aluno_id, sorted({turma_origem_id, turma_destino_id}), vinculo_id),
                )
                vinculos_aluno = cursor.fetchall() or []

                datas_reagendadas_origem = [
                    normalizar_data(v.get("data_inicio"), obrigatorio=False)
                    for v in vinculos_aluno
                    if int(v.get("turma_id", turma_origem_id)) == turma_origem_id
                    and _eh_marcador_ocorrencia_reagendada(v)
                ]

                contexto_validacao = {
                    **vinculo,
                    "turma_ativa": turma_origem.get("ativo", True),
                    "turma_tipo_recorrencia": turma_origem.get("tipo_recorrencia"),
                    "turma_dias_semana": turma_origem.get("dias_semana"),
                    "turma_dia_mes": turma_origem.get("dia_mes"),
                    "turma_data_inicio": turma_origem.get("data_inicio"),
                    "turma_data_fim": turma_origem.get("data_fim"),
                    "horario_inicio": turma_origem.get("horario_inicio"),
                    "horario_fim": turma_origem.get("horario_fim"),
                    "turma_updated_at": turma_origem.get("turma_updated_at"),
                    "aluno_ativo": aluno_row.get("ativo", True),
                    "datas_reagendadas": datas_reagendadas_origem,
                }

                data_original, _, _, _ = TurmasAlunoModel.validar_contexto_reagendamento(
                    contexto_validacao,
                    payload_token,
                    agora_sp=agora_ref,
                )

                turma_destino = turmas_locked.get(turma_destino_id)
                if not turma_destino or not turma_destino.get("ativo", True):
                    raise LookupError("Turma de destino não encontrada ou inativa.")

                if turma_destino_id == turma_origem_id and nova_data_obj == data_original:
                    raise TurmaIncompativelReagendamentoError(
                        "Selecione uma turma ou data diferente da aula atual."
                    )

                if not turma_ocorre_na_data(turma_destino, nova_data_obj):
                    raise TurmaIncompativelReagendamentoError(
                        "A turma selecionada não ocorre na data escolhida."
                    )

                horario_inicio_destino = normalizar_horario(turma_destino["horario_inicio"])
                dt_inicio_destino = datetime.combine(nova_data_obj, horario_inicio_destino, tzinfo=fuso)
                if dt_inicio_destino <= agora_ref:
                    raise TurmaIncompativelReagendamentoError(
                        "Não é possível reagendar para uma turma que já iniciou."
                    )

                tipo_vinculo = (vinculo.get("tipo_recorrencia") or "semanal").lower()
                vinculos_aluno_destino = [
                    v for v in vinculos_aluno
                    if int(v.get("turma_id", turma_destino_id)) == turma_destino_id
                ]
                if tipo_vinculo in TIPOS_RECORRENCIA_FIXA_ALUNO and turma_destino_id == turma_origem_id:
                    vinculos_aluno_destino.append(vinculo)

                if _filtrar_vinculos_ativos_na_data(
                    vinculos_aluno_destino,
                    nova_data_obj,
                    turma_id_padrao=turma_destino_id,
                ):
                    raise MatriculaDuplicadaTurmaError(
                        "Você já possui uma aula agendada nesta turma para a data selecionada."
                    )

                novo_vinculo = {
                    "turma_id": turma_destino_id,
                    "aluno_id": aluno_id,
                    "tipo_recorrencia": "reposicao",
                    "dias_semana": None,
                    "dia_mes": None,
                    "data_inicio": nova_data_obj,
                    "data_fim": nova_data_obj,
                    "ativo": True,
                }
                ignorar_id = None if tipo_vinculo in TIPOS_RECORRENCIA_FIXA_ALUNO else vinculo_id
                TurmasAlunoModel._validar_capacidade_cursor(
                    cursor,
                    turma_destino,
                    novo_vinculo,
                    ignorar_vinculo_id=ignorar_id,
                )

                _, _, inicio_original = TokenReagendamentoService.extrair_referencia_original(payload_token)
                cursor.execute(
                    """
                    INSERT INTO automacoes.reagendamento_consumos (turma_aluno_id, inicio_original)
                    VALUES (%s, %s)
                    ON CONFLICT DO NOTHING
                    RETURNING turma_aluno_id
                    """,
                    (vinculo_id, inicio_original),
                )
                if not cursor.fetchone():
                    raise ReagendamentoJaRealizadoError("Este link de reagendamento já foi utilizado.")

                if tipo_vinculo in TIPOS_RECORRENCIA_FIXA_ALUNO:
                    cursor.execute(
                        """
                        INSERT INTO public.turmas_aluno (
                            turma_id, aluno_id, tipo_recorrencia, dias_semana, dia_mes,
                            data_inicio, data_fim, ativo, created_by, updated_by
                        )
                        VALUES (%s, %s, 'reposicao', NULL, NULL, %s, %s, FALSE, NULL, NULL)
                        """,
                        (turma_origem_id, aluno_id, data_original, data_original),
                    )
                    cursor.execute(
                        """
                        INSERT INTO public.turmas_aluno (
                            turma_id, aluno_id, tipo_recorrencia, dias_semana, dia_mes,
                            data_inicio, data_fim, ativo, created_by, updated_by
                        )
                        VALUES (%s, %s, 'reposicao', NULL, NULL, %s, %s, TRUE, NULL, NULL)
                        RETURNING id, turma_id, aluno_id, tipo_recorrencia, dias_semana,
                                  dia_mes, data_inicio, data_fim, ativo, created_by, updated_by,
                                  created_at, updated_at
                        """,
                        (turma_destino_id, aluno_id, nova_data_obj, nova_data_obj),
                    )
                    atualizado = cursor.fetchone()
                else:
                    cursor.execute(
                        """
                        UPDATE public.turmas_aluno
                        SET turma_id = %s,
                            tipo_recorrencia = 'reposicao',
                            dias_semana = NULL,
                            dia_mes = NULL,
                            data_inicio = %s,
                            data_fim = %s,
                            updated_by = NULL,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = %s
                        RETURNING id, turma_id, aluno_id, tipo_recorrencia, dias_semana,
                                  dia_mes, data_inicio, data_fim, ativo, created_by, updated_by,
                                  created_at, updated_at
                        """,
                        (turma_destino_id, nova_data_obj, nova_data_obj, vinculo_id),
                    )
                    atualizado = cursor.fetchone()

                connection.commit()

                novo_vinculo_id = (
                    atualizado["id"]
                    if isinstance(atualizado, dict) and "id" in atualizado
                    else vinculo_id
                )

                aula_anterior = _formatar_resumo_aula(
                    turma_id=turma_origem["id"],
                    turma_nome=turma_origem["nome"],
                    data_aula=data_original,
                    horario_inicio=turma_origem["horario_inicio"],
                    horario_fim=turma_origem["horario_fim"],
                    professor_nome=turma_origem.get("professor_nome"),
                    usuario_id=turma_origem.get("usuario_id"),
                    vinculo_id=vinculo_id,
                )
                nova_aula = _formatar_resumo_aula(
                    turma_id=turma_destino["id"],
                    turma_nome=turma_destino["nome"],
                    data_aula=nova_data_obj,
                    horario_inicio=turma_destino["horario_inicio"],
                    horario_fim=turma_destino["horario_fim"],
                    professor_nome=turma_destino.get("professor_nome"),
                    usuario_id=turma_destino.get("usuario_id"),
                    vinculo_id=novo_vinculo_id,
                )

                return {
                    "vinculo": _serializar_vinculo(atualizado),
                    "aluno": {
                        "id": aluno_row["id"],
                        "nome": aluno_row["nome"],
                        "telefone": aluno_row.get("telefone"),
                    },
                    "aula_anterior": aula_anterior,
                    "nova_aula": nova_aula,
                }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def listar_elegiveis_reagendamento_n8n(agora_sp=None, janela_minutos=5, retomar_vespera=False):
        agora_ref = (
            normalizar_datetime_sao_paulo(agora_sp)
            if agora_sp is not None
            else agora_sao_paulo()
        )
        fuso = obter_fuso_sao_paulo()
        inicio_janela = agora_ref - timedelta(minutes=janela_minutos)
        hoje = agora_ref.date()
        amanha = (agora_ref + timedelta(hours=24)).date()
        datas_candidatas = [amanha] if retomar_vespera else sorted({hoje, amanha})
        envios_bloqueados = set()

        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT ta.id AS turma_aluno_id, ta.turma_id, ta.aluno_id,
                           ta.tipo_recorrencia, ta.dias_semana, ta.dia_mes,
                           ta.data_inicio, ta.data_fim, ta.ativo,
                           ta.created_at AS vinculo_created_at,
                           ta.updated_at AS vinculo_updated_at,
                           t.nome AS turma_nome, t.usuario_id,
                           t.horario_inicio, t.horario_fim,
                           t.tipo_recorrencia AS turma_tipo_recorrencia,
                           t.dias_semana AS turma_dias_semana,
                           t.dia_mes AS turma_dia_mes,
                           t.data_inicio AS turma_data_inicio,
                           t.data_fim AS turma_data_fim,
                           t.created_at AS turma_created_at,
                           al.nome AS aluno_nome, al.telefone,
                           ARRAY(
                               SELECT au.titulo
                               FROM public.auditoria au
                               WHERE au.entidade = 'notificacao_reagendamento'
                                 AND au.acao = 'enviado'
                                 AND au.entidade_id = ta.id
                           ) AS datas_notificadas,
                           u.nome AS professor_nome
                    FROM public.turmas_aluno ta
                    INNER JOIN public.turmas t ON ta.turma_id = t.id
                    INNER JOIN public.alunos al ON ta.aluno_id = al.id
                    LEFT JOIN public.usuarios u ON t.usuario_id = u.id
                    WHERE (
                          ta.ativo = TRUE
                          OR (ta.ativo = FALSE AND ta.tipo_recorrencia = 'reposicao' AND ta.data_inicio = ta.data_fim)
                    )
                      AND t.ativo = TRUE
                      AND COALESCE(al.ativo, TRUE) = TRUE
                      AND ta.data_inicio <= %s
                      AND (ta.data_fim IS NULL OR ta.data_fim >= %s)
                    ORDER BY t.horario_inicio, ta.id
                    """,
                    (amanha, hoje),
                )
                registros = cursor.fetchall() or []
                cursor.execute(
                    """
                    SELECT turma_aluno_id, data_aula
                    FROM automacoes.reagendamento_envios
                    WHERE data_aula BETWEEN %s AND %s
                      AND (status <> 'reservado'
                        OR reservado_em > clock_timestamp() - interval '2 minutes')
                    """,
                    (datas_candidatas[0], datas_candidatas[-1]),
                )
                envios_bloqueados = {
                    (row["turma_aluno_id"], row["data_aula"]) for row in cursor.fetchall()
                }
        finally:
            connection.close()

        reagendados_por_data = set()
        for reg in registros:
            if _eh_marcador_ocorrencia_reagendada(reg):
                d_ex = normalizar_data(reg.get("data_inicio"), obrigatorio=False)
                if d_ex is not None:
                    reagendados_por_data.add((int(reg["turma_id"]), int(reg["aluno_id"]), d_ex))

        elegiveis = []
        for reg in registros:
            if not reg.get("ativo", True):
                continue

            datas_notificadas = {
                normalizar_data(d, obrigatorio=False)
                for d in (reg.get("datas_notificadas") or [])
                if d is not None
            }

            turma_dict = {
                "ativo": True,
                "tipo_recorrencia": reg.get("turma_tipo_recorrencia") or "semanal",
                "dias_semana": reg.get("turma_dias_semana"),
                "dia_mes": reg.get("turma_dia_mes"),
                "data_inicio": reg.get("turma_data_inicio"),
                "data_fim": reg.get("turma_data_fim"),
            }
            h_ini = normalizar_horario(reg["horario_inicio"])
            h_fim = normalizar_horario(reg["horario_fim"])
            tipo_reg = (reg.get("tipo_recorrencia") or "semanal").lower()

            for data_alvo in datas_candidatas:
                if (
                    data_alvo in datas_notificadas
                    or (reg["turma_aluno_id"], data_alvo) in envios_bloqueados
                ):
                    continue
                if not turma_ocorre_na_data(turma_dict, data_alvo):
                    continue
                if not aluno_programado_na_data(reg, data_alvo):
                    continue
                if (
                    tipo_reg in TIPOS_RECORRENCIA_FIXA_ALUNO
                    and (int(reg["turma_id"]), int(reg["aluno_id"]), data_alvo) in reagendados_por_data
                ):
                    continue

                dt_aula = datetime.combine(data_alvo, h_ini, tzinfo=fuso)
                expira_em = TokenReagendamentoService.calcular_expiracao(data_alvo, h_ini)

                if agora_ref >= expira_em or dt_aula > (agora_ref + timedelta(hours=24)):
                    continue

                dt_envio_24h = dt_aula - timedelta(hours=24)

                timestamps_criacao = []
                for campo_ts in ("vinculo_created_at", "vinculo_updated_at", "turma_created_at"):
                    val_ts = reg.get(campo_ts)
                    if val_ts is not None:
                        try:
                            timestamps_criacao.append(normalizar_datetime_sao_paulo(val_ts))
                        except (TypeError, ValueError) as erro:
                            logger.warning(
                                "Data inválida ignorada: campo=%s turma_aluno_id=%s erro=%s",
                                campo_ts, reg.get("turma_aluno_id"), type(erro).__name__,
                            )

                momento_registro = max(timestamps_criacao) if timestamps_criacao else dt_envio_24h
                instante_disparo = max(dt_envio_24h, momento_registro)

                if retomar_vespera:
                    if instante_disparo > agora_ref:
                        continue
                elif not (inicio_janela < instante_disparo <= agora_ref):
                    continue

                telefone_limpo = "".join(
                    c for c in str(reg.get("telefone") or "") if c.isdigit()
                )
                if len(telefone_limpo) in (10, 11):
                    telefone_limpo = "55" + telefone_limpo

                token = TokenReagendamentoService.gerar_token(
                    aluno_id=int(reg["aluno_id"]),
                    turma_aluno_id=int(reg["turma_aluno_id"]),
                    expira_em=expira_em,
                )
                link = TokenReagendamentoService.montar_link_reagendamento(token)
                motivo_envio = (
                    "agendamento_menos_24h"
                    if momento_registro > dt_envio_24h
                    else "24h_antes"
                )

                elegiveis.append({
                    "turma_aluno_id": int(reg["turma_aluno_id"]),
                    "aluno_id": int(reg["aluno_id"]),
                    "aluno_nome": reg["aluno_nome"],
                    "telefone": telefone_limpo,
                    "turma_id": int(reg["turma_id"]),
                    "turma_nome": reg["turma_nome"],
                    "professor_nome": reg.get("professor_nome") or f"Professor #{reg.get('usuario_id')}",
                    "data": data_alvo.isoformat(),
                    "horario_inicio": h_ini.strftime("%H:%M"),
                    "horario_fim": h_fim.strftime("%H:%M"),
                    "expira_em": expira_em.isoformat(),
                    "token": token,
                    "link": link,
                    "tipo_aviso": "reagendamento_aula",
                    "motivo_envio": motivo_envio,
                })

        return {
            "data_referencia": agora_ref.date().isoformat(),
            "horario_referencia": agora_ref.isoformat(),
            "janela_minutos": janela_minutos,
            "total": len(elegiveis),
            "agendamentos": elegiveis,
        }

    @staticmethod
    def registrar_resultado_notificacao_reagendamento(
        turma_aluno_id,
        data_aula,
        status,
        aluno_id=None,
        message_id=None,
        execution_id=None,
        erro=None,
    ):
        if type(turma_aluno_id) is not int or turma_aluno_id <= 0:
            raise ValueError("turma_aluno_id inválido.")

        data_alvo = normalizar_data(data_aula, "data", obrigatorio=True)
        status_norm = str(status or "").strip().lower()
        if status_norm not in ("enviado", "falha"):
            raise ValueError("status de notificação inválido.")

        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(%s, %s)",
                    (turma_aluno_id, data_alvo.toordinal()),
                )

                cursor.execute(
                    """
                    SELECT ta.id, ta.turma_id, ta.aluno_id, ta.tipo_recorrencia,
                           ta.dias_semana, ta.dia_mes, ta.data_inicio, ta.data_fim, ta.ativo,
                           ta.created_at, ta.updated_at, ta.updated_by,
                           t.ativo AS turma_ativa, t.tipo_recorrencia AS turma_tipo_recorrencia,
                           t.dias_semana AS turma_dias_semana, t.dia_mes AS turma_dia_mes,
                           t.data_inicio AS turma_data_inicio, t.data_fim AS turma_data_fim,
                           ARRAY(
                               SELECT ex.data_inicio
                               FROM public.turmas_aluno ex
                               WHERE ex.turma_id = ta.turma_id
                                 AND ex.aluno_id = ta.aluno_id
                                 AND ex.ativo = FALSE
                                 AND ex.tipo_recorrencia = 'reposicao'
                                 AND ex.data_inicio = ex.data_fim
                           ) AS datas_reagendadas
                    FROM public.turmas_aluno ta
                    INNER JOIN public.turmas t ON ta.turma_id = t.id
                    WHERE ta.id = %s
                    FOR UPDATE OF ta
                    """,
                    (turma_aluno_id,),
                )
                vinculo = cursor.fetchone()
                if not vinculo:
                    raise ReservaReagendamentoNaoEncontradaError("Agendamento não encontrado.")

                if aluno_id is not None:
                    if type(aluno_id) is not int or aluno_id != int(vinculo["aluno_id"]):
                        raise TokenAlunoIncompativelError("O aluno_id informado não corresponde ao agendamento.")

                if not vinculo.get("ativo", True) or not vinculo.get("turma_ativa", True):
                    raise ReagendamentoJaRealizadoError(
                        "Esta ocorrência de aula já foi reagendada ou não está mais ativa."
                    )

                tipo_v = (vinculo.get("tipo_recorrencia") or "semanal").lower()
                datas_reagendadas = {
                    normalizar_data(d, obrigatorio=False)
                    for d in (vinculo.get("datas_reagendadas") or [])
                    if d is not None
                }
                if tipo_v in TIPOS_RECORRENCIA_FIXA_ALUNO and data_alvo in datas_reagendadas:
                    raise ReagendamentoJaRealizadoError(
                        "Esta ocorrência de aula já foi reagendada e não pode ser notificada."
                    )

                if (
                    tipo_v in ("pontual", "reposicao", "avulsa")
                    and normalizar_data(vinculo.get("data_inicio"), obrigatorio=False) != data_alvo
                    and vinculo.get("updated_by") is None
                    and vinculo.get("updated_at") is not None
                    and str(vinculo.get("updated_at")) != str(vinculo.get("created_at"))
                ):
                    raise ReagendamentoJaRealizadoError(
                        "Esta ocorrência de aula já foi reagendada e não pode ser notificada."
                    )

                turma_info = {
                    "ativo": vinculo.get("turma_ativa", True),
                    "tipo_recorrencia": vinculo.get("turma_tipo_recorrencia") or "semanal",
                    "dias_semana": vinculo.get("turma_dias_semana"),
                    "dia_mes": vinculo.get("turma_dia_mes"),
                    "data_inicio": vinculo.get("turma_data_inicio"),
                    "data_fim": vinculo.get("turma_data_fim"),
                }

                if not aluno_programado_na_data(vinculo, data_alvo) or not turma_ocorre_na_data(turma_info, data_alvo):
                    raise TurmaIncompativelReagendamentoError(
                        "O aluno não possui aula programada nesta turma para a data informada."
                    )

                data_iso = data_alvo.isoformat()
                cursor.execute(
                    """
                    SELECT id, acao, entidade_id, titulo, subtitulo, usuario_id, usuario_nome, criado_em
                    FROM public.auditoria
                    WHERE entidade = 'notificacao_reagendamento'
                      AND entidade_id = %s
                      AND titulo = %s
                      AND acao = 'enviado'
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (turma_aluno_id, data_iso),
                )
                ja_enviado = cursor.fetchone()
                if ja_enviado:
                    raise NotificacaoReagendamentoJaEnviadaError(
                        "A notificação para esta ocorrência de aula já foi enviada."
                    )

                if status_norm == "enviado":
                    subtitulo_val = str(message_id).strip()[:255] if message_id else None
                else:
                    subtitulo_val = str(erro).strip()[:255] if erro else "Falha no envio da notificação"

                usuario_nome_val = str(execution_id).strip()[:255] if execution_id else "n8n"

                cursor.execute(
                    """
                    INSERT INTO public.auditoria
                        (entidade, acao, entidade_id, titulo, subtitulo, usuario_id, usuario_nome, criado_em)
                    VALUES
                        ('notificacao_reagendamento', %s, %s, %s, %s, %s, %s, NOW())
                    RETURNING id, entidade, acao, entidade_id, titulo, subtitulo, usuario_id, usuario_nome, criado_em
                    """,
                    (
                        status_norm,
                        turma_aluno_id,
                        data_iso,
                        subtitulo_val,
                        int(vinculo["aluno_id"]),
                        usuario_nome_val,
                    ),
                )
                registro = cursor.fetchone() or {}
                connection.commit()

                criado_em_val = registro.get("criado_em")
                criado_em_iso = (
                    criado_em_val.isoformat()
                    if hasattr(criado_em_val, "isoformat")
                    else (str(criado_em_val) if criado_em_val is not None else None)
                )

                resultado = {
                    "registrado": True,
                    "notificacao_id": int(registro["id"]) if registro.get("id") is not None else None,
                    "turma_aluno_id": turma_aluno_id,
                    "turma_id": int(vinculo["turma_id"]),
                    "aluno_id": int(vinculo["aluno_id"]),
                    "data": data_iso,
                    "status": status_norm,
                    "execution_id": str(execution_id).strip() if execution_id else None,
                    "criado_em": criado_em_iso,
                }
                if status_norm == "enviado":
                    resultado["message_id"] = subtitulo_val
                else:
                    resultado["erro"] = subtitulo_val
                return resultado
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
