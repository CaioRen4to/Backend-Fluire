from flask import request, jsonify, current_app
from flask_jwt_extended import jwt_required
from services.frequencias_service import (
    todas_listar_frequencias_service,
    montar_filtros_frequencias,
    buscar_frequencias_turma_service,
    registrar_frequencias_service,
    atualizar_frequencias_service,
    deletar_frequencias_service,
)


def _responder_erro(erro, mensagem):
    # O service sinaliza regra de negócio com Exception pura; subclasses
    # (banco, tipos etc.) são falhas internas e não vão para a resposta.
    if type(erro) is Exception:
        return jsonify({"erro": str(erro)}), 400
    current_app.logger.error(mensagem, exc_info=erro)
    return jsonify({"erro": mensagem}), 500


def listar_frequencias_controller():
    try:
        filtros = montar_filtros_frequencias(request.args)
        frequencias = todas_listar_frequencias_service(filtros)
        return jsonify(frequencias), 200
    except Exception as e:
        return _responder_erro(e, "Não foi possível listar as frequências.")


def buscar_frequencias_turma_controller(turma_id):
    try:
        data_presenca = request.args.get("data") or request.args.get("data_presenca")
        frequencias = buscar_frequencias_turma_service(turma_id, data_presenca=data_presenca)
        return jsonify(frequencias), 200
    except Exception as e:
        return _responder_erro(e, "Não foi possível consultar as frequências da turma.")


def validar_presente(presente):
    if presente not in [0, 1, True, False]:
        raise Exception("Valor de 'presente' deve ser 0 (ausente) ou 1 (presente).")


@jwt_required()
def registrar_frequencias_controller():
    dados = request.get_json(silent=True) or {}

    turma_id = dados.get("turma_id")
    aluno_id = dados.get("aluno_id")
    presente = dados.get("presente")
    data_presenca = dados.get("data_presenca") or dados.get("data")

    if not turma_id:
        return jsonify({
            "erro": "Turma ID obrigatório"
        }), 400

    if not aluno_id:
        return jsonify({
            "erro": "Aluno ID obrigatório"
        }), 400

    if presente is None:
        return jsonify({
            "erro": "Presente obrigatório"
        }), 400

    try:
        validar_presente(presente)
        resultado = registrar_frequencias_service(
            turma_id, aluno_id, presente, data_presenca
        )
        return jsonify(resultado), 201
    except Exception as e:
        return _responder_erro(e, "Não foi possível registrar a frequência.")


@jwt_required()
def atualizar_frequencias_controller(id):
    dados = request.get_json(silent=True) or {}

    turma_id = dados.get("turma_id")
    aluno_id = dados.get("aluno_id")
    presente = dados.get("presente")
    data_presenca = dados.get("data_presenca") or dados.get("data")

    try:
        validar_presente(presente)
        resultado = atualizar_frequencias_service(
            id, turma_id, aluno_id, presente, data_presenca=data_presenca
        )
        return jsonify(resultado), 200
    except Exception as e:
        return _responder_erro(e, "Não foi possível atualizar a frequência.")


@jwt_required()
def deletar_frequencias_controller(id):
    try:
        resultado = deletar_frequencias_service(id)
        return jsonify(resultado), 200
    except Exception as e:
        return _responder_erro(e, "Não foi possível excluir a frequência.")
