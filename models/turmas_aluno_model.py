from datetime import date
from config.database import get_connection
from models.turmas_model import (
    NOMES_DIAS_SEMANA,
    normalizar_data,
    turma_ocorre_na_data,
    _serializar_turma,
)

TIPOS_RECORRENCIA_ALUNO = ("diaria", "semanal", "mensal", "pontual", "reposicao", "avulsa")


class CapacidadeTurmaExcedidaError(Exception):
    pass


class MatriculaDuplicadaTurmaError(Exception):
    pass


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
    if "horario_inicio" in row and row.get("horario_inicio") is not None:
        res["horario_inicio"] = str(row["horario_inicio"])[:5]
    if "horario_fim" in row and row.get("horario_fim") is not None:
        res["horario_fim"] = str(row["horario_fim"])[:5]
    return res


class TurmasAlunoModel:

    @staticmethod
    def _validar_capacidade_cursor(cursor, turma, novo_vinculo, ignorar_vinculo_id=None):
        capacidade = int(turma.get("capacidade_maxima") or 7)
        sql = """
            SELECT id, aluno_id, tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim, ativo
            FROM public.turmas_aluno
            WHERE turma_id = %s AND ativo = TRUE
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
            ocupados = sum(1 for v in existentes if aluno_programado_na_data(v, data_alvo))
            if ocupados >= capacidade:
                raise CapacidadeTurmaExcedidaError(
                    f"Capacidade máxima da turma ({capacidade} alunos) atingida para a data {data_alvo}"
                )
        elif tipo_novo == "semanal":
            dias_alvo = novo_vinculo.get("dias_semana") or [novo_vinculo["data_inicio"].weekday()]
            for dia in dias_alvo:
                ocupados = 0
                for v in existentes:
                    t_v = (v.get("tipo_recorrencia") or "semanal").lower()
                    if t_v == "diaria":
                        ocupados += 1
                    elif t_v == "semanal":
                        d_v = v.get("dias_semana")
                        if d_v and dia in d_v:
                            ocupados += 1
                if ocupados >= capacidade:
                    nome_dia = NOMES_DIAS_SEMANA[dia]
                    raise CapacidadeTurmaExcedidaError(
                        f"Capacidade máxima da turma ({capacidade} alunos) atingida para {nome_dia}"
                    )
        else:
            fixos = sum(
                1 for v in existentes
                if (v.get("tipo_recorrencia") or "semanal").lower() in ("diaria", "semanal", "mensal")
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
                    dias_semana = turma.get("dias_semana") or [data_inicio.weekday()]

                if dia_mes is None and tipo_recorrencia == "mensal":
                    dia_mes = turma.get("dia_mes") or data_inicio.day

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
                    "SELECT id, turma_id, aluno_id FROM public.turmas_aluno WHERE id = %s FOR UPDATE",
                    (vinculo_id,),
                )
                existente = cursor.fetchone()
                if not existente:
                    return None

                cursor.execute(
                    """
                    SELECT id, nome, capacidade_maxima, dias_semana, dia_mes
                    FROM public.turmas WHERE id = %s
                    """,
                    (existente["turma_id"],),
                )
                turma = cursor.fetchone()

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
    def listar_turmas_aluno():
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
                    ORDER BY t.nome, al.nome
                    """
                )
                return [_serializar_vinculo(r) for r in (cursor.fetchall() or [])]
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
                return [_serializar_vinculo(r) for r in (cursor.fetchall() or [])]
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
                return [_serializar_vinculo(r) for r in (cursor.fetchall() or [])]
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
                    SELECT id, nome, usuario_id, horario_inicio, horario_fim,
                           tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim,
                           capacidade_maxima, ativo, created_by, updated_by, created_at, updated_at
                    FROM public.turmas
                    WHERE ativo = TRUE
                      AND data_inicio <= %s
                      AND (data_fim IS NULL OR data_fim >= %s)
                    ORDER BY horario_inicio, nome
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
                      AND ta.ativo = TRUE
                      AND ta.data_inicio <= %s
                      AND (ta.data_fim IS NULL OR ta.data_fim >= %s)
                    ORDER BY al.nome
                    """,
                    (turma_ids, data_alvo, data_alvo),
                )
                vinculos = cursor.fetchall() or []

                vinculos_por_turma = {}
                for v in vinculos:
                    if aluno_programado_na_data(v, data_alvo):
                        vinculos_por_turma.setdefault(v["turma_id"], []).append(_serializar_vinculo(v))

                agenda = []
                for t in turmas_do_dia:
                    serializada = _serializar_turma(t)
                    alunos_dia = vinculos_por_turma.get(t["id"], [])
                    capacidade = int(t.get("capacidade_maxima") or 7)
                    ocupadas = len(alunos_dia)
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
