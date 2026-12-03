from flask import current_app, jsonify, request
from psycopg2.errors import UniqueViolation

from controllers.financeiro_controller import usuario_financeiro_logado
from models.financeiro_model import ErroFinanceiro, PagamentoRepetido, RecursoNaoEncontrado
from services.financeiro_planos_service import FinanceiroPlanosService


def buscar_plano_controller(plano_id):
    try:
        return jsonify(FinanceiroPlanosService.buscar_plano(plano_id)), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro ao consultar plano")
        return jsonify({"erro": "Não foi possível consultar o plano"}), 500


def atualizar_plano_controller(plano_id):
    try:
        plano = FinanceiroPlanosService.atualizar_plano(
            plano_id, request.get_json(silent=True)
        )
        return jsonify(plano), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except UniqueViolation:
        return jsonify({"erro": "Já existe um plano com esse nome e duração"}), 409
    except Exception:
        current_app.logger.exception("Erro ao atualizar plano")
        return jsonify({"erro": "Não foi possível atualizar o plano"}), 500


def desativar_plano_controller(plano_id):
    try:
        plano = FinanceiroPlanosService.desativar_plano(plano_id)
        return jsonify({"mensagem": "Plano desativado", "plano": plano}), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro ao desativar plano")
        return jsonify({"erro": "Não foi possível desativar o plano"}), 500


def listar_vinculos_controller(aluno_id):
    try:
        vinculos = FinanceiroPlanosService.listar_vinculos(aluno_id)
        return jsonify({"total": len(vinculos), "planos": vinculos}), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro ao listar planos do aluno")
        return jsonify({"erro": "Não foi possível listar os planos do aluno"}), 500


def trocar_plano_controller(aluno_id, vinculo_id):
    try:
        resultado = FinanceiroPlanosService.trocar_plano(
            aluno_id, vinculo_id, request.get_json(silent=True)
        )
        return jsonify(resultado), 200
    except ErroFinanceiro as erro:
        return jsonify(erro.corpo()), erro.status
    except Exception:
        current_app.logger.exception("Erro ao trocar plano do aluno")
        return jsonify({"erro": "Não foi possível trocar o plano do aluno"}), 500


def cancelar_vinculo_controller(aluno_id, vinculo_id):
    try:
        resultado = FinanceiroPlanosService.cancelar_vinculo(
            aluno_id, vinculo_id, request.args.get("a_partir")
        )
        return jsonify(resultado), 200
    except ErroFinanceiro as erro:
        return jsonify({"erro": str(erro)}), erro.status
    except Exception:
        current_app.logger.exception("Erro ao cancelar plano do aluno")
        return jsonify({"erro": "Não foi possível cancelar o plano do aluno"}), 500


def listar_alertas_planos_controller():
    try:
        return jsonify(FinanceiroPlanosService.listar_alertas(request.args.get("dias"))), 200
    except ErroFinanceiro as erro:
        return jsonify(erro.corpo()), erro.status
    except Exception:
        current_app.logger.exception("Erro ao listar alertas de planos")
        return jsonify({"erro": "Não foi possível consultar os alertas de planos"}), 500


def renovar_vinculo_controller(aluno_id, vinculo_id):
    try:
        # Corpo opcional: ausente usa o plano e o dia de vencimento do vínculo.
        dados = request.get_json(silent=True) if request.get_data() else {}
        com_pagamento = isinstance(dados, dict) and dados.get("pagamento") is not None
        resultado = FinanceiroPlanosService.renovar_vinculo(
            aluno_id, vinculo_id, dados,
            usuario_id=usuario_financeiro_logado() if com_pagamento else None,
            chave_idempotencia=request.headers.get("Idempotency-Key"),
        )
        if isinstance(resultado, PagamentoRepetido):
            return jsonify(resultado), 200, {"Idempotent-Replayed": "true"}
        return jsonify(resultado), 201
    except ErroFinanceiro as erro:
        return jsonify(erro.corpo()), erro.status
    except RecursoNaoEncontrado as erro:
        return jsonify({"erro": str(erro)}), 404
    except Exception:
        current_app.logger.exception("Erro ao renovar plano do aluno")
        return jsonify({"erro": "Não foi possível renovar o plano do aluno"}), 500
