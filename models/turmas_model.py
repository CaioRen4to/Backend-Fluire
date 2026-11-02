from datetime import date, datetime, time, timedelta
from config.database import get_connection
from models.auditoria_model import AuditoriaModel


CAPACIDADE_MAXIMA_TURMA = 5
TIPOS_RECORRENCIA_TURMA = ("diaria", "semanal", "mensal", "pontual")

MAPA_DIAS_SEMANA = {
    "segunda": 0, "segunda-feira": 0, "seg": 0, "0": 0,
    "terca": 1, "terça": 1, "terca-feira": 1, "terça-feira": 1, "ter": 1, "1": 1,
    "quarta": 2, "quarta-feira": 2, "qua": 2, "2": 2,
    "quinta": 3, "quinta-feira": 3, "qui": 3, "3": 3,
    "sexta": 4, "sexta-feira": 4, "sex": 4, "4": 4,
    "sabado": 5, "sábado": 5, "sab": 5, "5": 5,
    "domingo": 6, "dom": 6, "6": 6,
}

NOMES_DIAS_SEMANA = (
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
)


def normalizar_horario(valor, campo="horario"):
    if valor is None or valor == "":
        return None
    if isinstance(valor, time):
        return valor.replace(second=0, microsecond=0)
    texto = str(valor).strip()
    formatos = ("%H:%M", "%H:%M:%S")
    for fmt in formatos:
        try:
            dt = datetime.strptime(texto, fmt)
            return dt.time().replace(second=0, microsecond=0)
        except ValueError:
            continue
    raise ValueError(f"Formato inválido para {campo}. Use HH:MM")


def calcular_horario_fim_padrao(horario_inicio_obj, horario_fim_valor=None):
    if horario_fim_valor is not None and str(horario_fim_valor).strip() != "":
        fim = normalizar_horario(horario_fim_valor, "horario_fim")
    else:
        dt_inicio = datetime.combine(date.today(), horario_inicio_obj)
        dt_fim = dt_inicio + timedelta(hours=1)
        if dt_fim.date() > date.today():
            fim = time(23, 59)
        else:
            fim = dt_fim.time()
    if fim <= horario_inicio_obj:
        raise ValueError("O horário de fim deve ser maior que o horário de início")
    return fim


def normalizar_data(valor, campo="data", obrigatorio=True):
    if valor is None or valor == "":
        if obrigatorio:
            raise ValueError(f"{campo} é obrigatória no formato AAAA-MM-DD")
        return None
    if isinstance(valor, date) and not isinstance(valor, datetime):
        return valor
    texto = str(valor).strip()
    try:
        dt = date.fromisoformat(texto)
        if dt.isoformat() != texto:
            raise ValueError()
        return dt
    except (TypeError, ValueError):
        raise ValueError(f"{campo} inválida. Use o formato AAAA-MM-DD")


def normalizar_dias_semana(dias_semana):
    if dias_semana is None:
        return None
    if isinstance(dias_semana, (int, str)):
        dias_semana = [dias_semana]
    if not isinstance(dias_semana, (list, tuple, set)):
        raise ValueError("dias_semana deve ser uma lista de dias da semana (0=Segunda a 6=Domingo)")
    resultado = set()
    for item in dias_semana:
        if isinstance(item, bool):
            raise ValueError("Dia da semana inválido")
        if isinstance(item, int):
            if 0 <= item <= 6:
                resultado.add(item)
            else:
                raise ValueError("Dia da semana deve estar entre 0 (Segunda) e 6 (Domingo)")
        else:
            chave = str(item).strip().lower()
            if chave in MAPA_DIAS_SEMANA:
                resultado.add(MAPA_DIAS_SEMANA[chave])
            else:
                raise ValueError(f"Dia da semana inválido: {item}")
    return sorted(resultado)


def turma_ocorre_na_data(turma, data_alvo):
    if not turma.get("ativo", True):
        return False
    data_inicio = normalizar_data(turma.get("data_inicio"), "data_inicio", obrigatorio=False)
    data_fim = normalizar_data(turma.get("data_fim"), "data_fim", obrigatorio=False)
    if data_inicio and data_alvo < data_inicio:
        return False
    if data_fim and data_alvo > data_fim:
        return False

    tipo = (turma.get("tipo_recorrencia") or "semanal").lower()
    if tipo == "diaria":
        return True
    if tipo == "pontual":
        return data_inicio == data_alvo
    if tipo == "mensal":
        dia_mes = turma.get("dia_mes") or (data_inicio.day if data_inicio else None)
        return dia_mes == data_alvo.day
    if tipo == "semanal":
        dias = turma.get("dias_semana")
        if dias:
            return data_alvo.weekday() in dias
        if data_inicio:
            return data_inicio.weekday() == data_alvo.weekday()
        return False
    return False


def turmas_conflitam_recorrencia(nova, existente):
    ini_a = nova["data_inicio"]
    fim_a = nova.get("data_fim") or date(9999, 12, 31)
    ini_b = normalizar_data(existente.get("data_inicio"), obrigatorio=False) or date(1970, 1, 1)
    fim_b = normalizar_data(existente.get("data_fim"), obrigatorio=False) or date(9999, 12, 31)

    if ini_a > fim_b or ini_b > fim_a:
        return False

    tipo_a = nova["tipo_recorrencia"]
    tipo_b = (existente.get("tipo_recorrencia") or "semanal").lower()

    if tipo_a == "pontual":
        return turma_ocorre_na_data(existente, ini_a)
    if tipo_b == "pontual":
        return turma_ocorre_na_data(nova, ini_b)
    if tipo_a == "diaria" or tipo_b == "diaria":
        return True
    if tipo_a == "semanal" and tipo_b == "semanal":
        dias_a = set(nova.get("dias_semana") or [ini_a.weekday()])
        dias_b = set(existente.get("dias_semana") or [ini_b.weekday()])
        return bool(dias_a.intersection(dias_b))
    if tipo_a == "mensal" and tipo_b == "mensal":
        dia_a = nova.get("dia_mes") or ini_a.day
        dia_b = existente.get("dia_mes") or ini_b.day
        return dia_a == dia_b
    return True


def _serializar_turma(row):
    if not row:
        return None
    dias = list(row.get("dias_semana")) if row.get("dias_semana") is not None else None
    nomes_dias = [NOMES_DIAS_SEMANA[d] for d in dias if 0 <= d <= 6] if dias else []
    cap_raw = row.get("capacidade_maxima")
    capacidade = min(int(cap_raw or CAPACIDADE_MAXIMA_TURMA), CAPACIDADE_MAXIMA_TURMA)
    return {
        "id": row["id"],
        "nome": row["nome"],
        "usuario_id": row["usuario_id"],
        "horario_inicio": str(row["horario_inicio"])[:5] if row.get("horario_inicio") is not None else None,
        "horario_fim": str(row["horario_fim"])[:5] if row.get("horario_fim") is not None else None,
        "tipo_recorrencia": row["tipo_recorrencia"],
        "dias_semana": dias,
        "dias_semana_nomes": nomes_dias,
        "dia_mes": row.get("dia_mes"),
        "data_inicio": str(row["data_inicio"]) if row.get("data_inicio") else None,
        "data_fim": str(row["data_fim"]) if row.get("data_fim") else None,
        "capacidade_maxima": capacidade,
        "ativo": bool(row.get("ativo", True)),
        "created_by": row.get("created_by"),
        "updated_by": row.get("updated_by"),
        "created_at": str(row["created_at"]) if row.get("created_at") else None,
        "updated_at": str(row["updated_at"]) if row.get("updated_at") else None,
    }


class ConflitoHorarioTurmaError(Exception):
    pass


class TurmasModel:

    @staticmethod
    def _verificar_conflito_cursor(cursor, dados_turma, ignorar_turma_id=None):
        query = """
            SELECT id, nome, usuario_id, horario_inicio, horario_fim,
                   tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim, ativo
            FROM public.turmas
            WHERE ativo = TRUE
              AND horario_inicio < %s
              AND horario_fim > %s
        """
        params = [dados_turma["horario_fim"], dados_turma["horario_inicio"]]
        if ignorar_turma_id is not None:
            query += " AND id != %s"
            params.append(ignorar_turma_id)

        cursor.execute(query, tuple(params))
        candidatas = cursor.fetchall() or []
        for existente in candidatas:
            if turmas_conflitam_recorrencia(dados_turma, existente):
                ini_str = str(existente["horario_inicio"])[:5]
                fim_str = str(existente["horario_fim"])[:5]
                raise ConflitoHorarioTurmaError(
                    f"Conflito de horário com a turma '{existente['nome']}' ({ini_str} - {fim_str})"
                )

    @staticmethod
    def criar_turma(
        nome,
        usuario_id,
        horario_inicio,
        horario_fim=None,
        tipo_recorrencia="semanal",
        dias_semana=None,
        dia_mes=None,
        data_inicio=None,
        data_fim=None,
        capacidade_maxima=CAPACIDADE_MAXIMA_TURMA,
        ativo=True,
        usuario_logado_id=None,
    ):
        capacidade_maxima = min(int(capacidade_maxima or CAPACIDADE_MAXIMA_TURMA), CAPACIDADE_MAXIMA_TURMA)
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                dados_turma = {
                    "nome": nome,
                    "usuario_id": usuario_id,
                    "horario_inicio": horario_inicio,
                    "horario_fim": horario_fim,
                    "tipo_recorrencia": tipo_recorrencia,
                    "dias_semana": dias_semana,
                    "dia_mes": dia_mes,
                    "data_inicio": data_inicio,
                    "data_fim": data_fim,
                    "capacidade_maxima": capacidade_maxima,
                    "ativo": ativo,
                }
                if ativo:
                    TurmasModel._verificar_conflito_cursor(cursor, dados_turma)

                cursor.execute(
                    """
                    INSERT INTO public.turmas (
                        nome, usuario_id, horario_inicio, horario_fim,
                        tipo_recorrencia, dias_semana, dia_mes,
                        data_inicio, data_fim, capacidade_maxima, ativo, created_by
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, nome, usuario_id, horario_inicio, horario_fim,
                              tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim,
                              capacidade_maxima, ativo, created_by, updated_by, created_at, updated_at
                    """,
                    (
                        nome,
                        usuario_id,
                        horario_inicio,
                        horario_fim,
                        tipo_recorrencia,
                        dias_semana,
                        dia_mes,
                        data_inicio,
                        data_fim,
                        capacidade_maxima,
                        ativo,
                        usuario_logado_id,
                    ),
                )
                nova_turma = cursor.fetchone()
                connection.commit()
                return _serializar_turma(nova_turma)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def listar_turmas(apenas_ativas=False):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                sql = """
                    SELECT id, nome, usuario_id, horario_inicio, horario_fim,
                           tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim,
                           capacidade_maxima, ativo, created_by, updated_by, created_at, updated_at
                    FROM public.turmas
                """
                if apenas_ativas:
                    sql += " WHERE ativo = TRUE"
                sql += " ORDER BY horario_inicio, nome"
                cursor.execute(sql)
                return [_serializar_turma(r) for r in (cursor.fetchall() or [])]
        finally:
            connection.close()

    @staticmethod
    def buscar_turma_por_id(turma_id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, nome, usuario_id, horario_inicio, horario_fim,
                           tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim,
                           capacidade_maxima, ativo, created_by, updated_by, created_at, updated_at
                    FROM public.turmas
                    WHERE id = %s
                    """,
                    (turma_id,),
                )
                return _serializar_turma(cursor.fetchone())
        finally:
            connection.close()

    @staticmethod
    def atualizar_turma(
        turma_id,
        nome,
        usuario_id,
        horario_inicio,
        horario_fim,
        tipo_recorrencia,
        dias_semana,
        dia_mes,
        data_inicio,
        data_fim,
        capacidade_maxima,
        ativo=True,
        usuario_logado_id=None,
    ):
        capacidade_maxima = min(int(capacidade_maxima or CAPACIDADE_MAXIMA_TURMA), CAPACIDADE_MAXIMA_TURMA)
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                dados_turma = {
                    "nome": nome,
                    "usuario_id": usuario_id,
                    "horario_inicio": horario_inicio,
                    "horario_fim": horario_fim,
                    "tipo_recorrencia": tipo_recorrencia,
                    "dias_semana": dias_semana,
                    "dia_mes": dia_mes,
                    "data_inicio": data_inicio,
                    "data_fim": data_fim,
                    "capacidade_maxima": capacidade_maxima,
                    "ativo": ativo,
                }
                if ativo:
                    TurmasModel._verificar_conflito_cursor(cursor, dados_turma, ignorar_turma_id=turma_id)

                cursor.execute(
                    """
                    UPDATE public.turmas
                    SET nome = %s,
                        usuario_id = %s,
                        horario_inicio = %s,
                        horario_fim = %s,
                        tipo_recorrencia = %s,
                        dias_semana = %s,
                        dia_mes = %s,
                        data_inicio = %s,
                        data_fim = %s,
                        capacidade_maxima = %s,
                        ativo = %s,
                        updated_by = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s
                    RETURNING id, nome, usuario_id, horario_inicio, horario_fim,
                              tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim,
                              capacidade_maxima, ativo, created_by, updated_by, created_at, updated_at
                    """,
                    (
                        nome,
                        usuario_id,
                        horario_inicio,
                        horario_fim,
                        tipo_recorrencia,
                        dias_semana,
                        dia_mes,
                        data_inicio,
                        data_fim,
                        capacidade_maxima,
                        ativo,
                        usuario_logado_id,
                        turma_id,
                    ),
                )
                atualizada = cursor.fetchone()
                if not atualizada:
                    return None
                connection.commit()
                return _serializar_turma(atualizada)
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def deletar_turma(turma_id, usuario_logado_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id, nome, horario_inicio, horario_fim FROM public.turmas WHERE id = %s FOR UPDATE",
                    (turma_id,),
                )
                turma = cursor.fetchone()
                if not turma:
                    return 0

                inicio = str(turma.get("horario_inicio") or "")[:5]
                fim = str(turma.get("horario_fim") or "")[:5]
                subtitulo = f"{inicio} - {fim}" if inicio and fim else ""

                AuditoriaModel.registrar_no_cursor(
                    cursor=cursor,
                    entidade="turma",
                    acao="exclusao",
                    entidade_id=turma_id,
                    titulo=turma["nome"],
                    subtitulo=subtitulo,
                    usuario_id=usuario_logado_id,
                )

                cursor.execute("DELETE FROM public.turmas WHERE id = %s", (turma_id,))
                connection.commit()
                return cursor.rowcount
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
