from models.frequencias_model import (
    buscar_todas_frequencias,
    buscar_frequencias_por_turma,
    buscar_frequencias_por_id,
    verificar_frequencia_existente,
    inserir_frequencia,
    atualizar_frequencia,
    deletar_frequencia,
)
from datetime import date, timedelta
from services.token_reagendamento_service import agora_sao_paulo


DIAS_JANELA_PADRAO = 60
LIMITE_MAXIMO_FREQUENCIAS = 5000


def _inteiro_positivo(valor, nome):
    texto = str(valor).strip()
    # Até 9 dígitos: cabe no INTEGER do PostgreSQL e não estoura o int().
    if not (texto.isascii() and texto.isdigit() and len(texto) <= 9 and int(texto) > 0):
        raise Exception(f"'{nome}' deve ser um número inteiro positivo.")
    return int(texto)


def _data_iso(valor, nome):
    try:
        if len(valor) != 10:
            raise ValueError
        return date.fromisoformat(valor)
    except ValueError:
        raise Exception(f"'{nome}' deve ser uma data no formato YYYY-MM-DD.") from None


def montar_filtros_frequencias(parametros, hoje=None):
    """Sem `todas=true`, aluno e período: últimos 60 dias. Fora de `todas`, há sempre limite."""
    todas = str(parametros.get("todas", "")).strip().lower() == "true"
    aluno_id = parametros.get("aluno_id")
    desde = parametros.get("desde")
    ate = parametros.get("ate")
    limite = parametros.get("limite")

    filtros = {
        "aluno_id": None if aluno_id is None else _inteiro_positivo(aluno_id, "aluno_id"),
        "desde": None if desde is None else _data_iso(desde, "desde"),
        "ate": None if ate is None else _data_iso(ate, "ate"),
        "limite": None if limite is None else min(_inteiro_positivo(limite, "limite"), LIMITE_MAXIMO_FREQUENCIAS),
    }
    if filtros["desde"] and filtros["ate"] and filtros["desde"] > filtros["ate"]:
        raise Exception("'desde' não pode ser posterior a 'ate'.")
    if not todas:
        if filtros["aluno_id"] is None and filtros["desde"] is None and filtros["ate"] is None:
            filtros["desde"] = (hoje or agora_sao_paulo().date()) - timedelta(days=DIAS_JANELA_PADRAO)
        filtros["limite"] = filtros["limite"] or LIMITE_MAXIMO_FREQUENCIAS
    return filtros


def todas_listar_frequencias_service(filtros=None):
    return buscar_todas_frequencias(**(filtros or {}))


def buscar_frequencias_turma_service(turma_id, data_presenca=None):
    return buscar_frequencias_por_turma(turma_id, data_presenca=data_presenca)


def buscar_frequencias_id_service(id):
    return buscar_frequencias_por_id(id)


def validar_presente_service(presente):
    if presente not in [0, 1, True, False]:
        raise Exception(
            "Valor de 'presente' deve ser 0 (ausente) ou 1 (presente)."
        )


def registrar_frequencias_service(turma_id, aluno_id, presente, data_presenca=None):
    validar_presente_service(presente)
    if not data_presenca:
        data_presenca = date.today().isoformat()

    frequencias_existente = verificar_frequencia_existente(
        turma_id, aluno_id, data_presenca=data_presenca
    )
    if frequencias_existente:
        raise Exception("Frequência já registrada para este aluno nesta turma e data.")

    ret = inserir_frequencia(turma_id, aluno_id, presente, data_presenca)
    return {
        "mensagem": "Frequência registrada com sucesso",
        "id": ret["id"] if ret else None,
        "turma_id": ret["turma_id"] if ret else turma_id,
        "aluno_id": ret["aluno_id"] if ret else aluno_id,
        "presente": ret["presente"] if ret else bool(presente),
        "data_presenca": str(ret["data_presenca"]) if ret else str(data_presenca),
    }


def atualizar_frequencias_service(id, turma_id, aluno_id, presente, data_presenca=None):
    validar_presente_service(presente)
    if turma_id is not None and aluno_id is not None:
        frequencias_existente = verificar_frequencia_existente(
            turma_id, aluno_id, data_presenca=data_presenca
        )
        if not frequencias_existente:
            frequencias_existente = buscar_frequencias_por_id(id)
        if not frequencias_existente:
            raise Exception("Frequência não encontrada para este aluno nesta turma.")
    else:
        frequencias_existente = buscar_frequencias_por_id(id)
        if not frequencias_existente:
            raise Exception("Frequência não encontrada.")

    atualizar_frequencia(id, presente)
    return {
        "mensagem": "Frequência atualizada com sucesso"
    }


def deletar_frequencias_service(id):
    frequencias = buscar_frequencias_por_id(id)

    if not frequencias:
        raise Exception("Frequência não encontrada.")

    deletar_frequencia(id)

    return {
        "mensagem": "Frequência deletada com sucesso"
    }
