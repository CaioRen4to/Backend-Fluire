from models.frequencias_model import (
    buscar_todas_frequencias,
    buscar_frequencias_por_turma,
    buscar_frequencias_por_id,
    verificar_frequencia_existente,
    inserir_frequencia,
    atualizar_frequencia,
    deletar_frequencia,
)
from datetime import date


def todas_listar_frequencias_service():
    return buscar_todas_frequencias()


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
