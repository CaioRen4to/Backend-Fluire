from models.frequencias_model import *
from datetime import date

def todas_listar_frequencias_service():
    return buscar_todas_frequencias()

def buscar_frequencias_aula_service(aula_id):
    return buscar_frequencias_por_aula(aula_id)

def buscar_frequencias_id_service(id):
    return buscar_frequencias_por_id(id)

def validar_presente_service(presente):
    if presente not in [0, 1]:
        raise Exception(
            "Valor de 'presente' deve ser 0 (ausente) ou 1 (presente)."
        )

def registrar_frequencias_service(aula_id, aluno_id, presente, data_presenca=None):
    validar_presente_service(presente)
    if not data_presenca:
        data_presenca = date.today().isoformat()
        
    frequencias_existente = verificar_frequencia_existente(aula_id, aluno_id)
    if frequencias_existente:
        raise Exception("Frequência já registrada para este aluno nesta aula.")
    
    ret = inserir_frequencia(aula_id, aluno_id, presente, data_presenca)
    return {
        "mensagem": "Frequência registrada com sucesso",
        "id": ret["id"] if ret else None,
        "aula_id": ret["aula_id"] if ret else aula_id,
        "aluno_id": ret["aluno_id"] if ret else aluno_id,
        "presente": ret["presente"] if ret else bool(presente),
        "data_presenca": str(ret["data_presenca"]) if ret else str(data_presenca),
    }

def atualizar_frequencias_service(id, aula_id, aluno_id, presente):
    validar_presente_service(presente)
    frequencias_existente = verificar_frequencia_existente(aula_id, aluno_id)
    if not frequencias_existente:
        raise Exception("Frequência não encontrada para este aluno nesta aula.")
    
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
