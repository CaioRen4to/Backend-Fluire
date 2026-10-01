from flask import Blueprint
from flask_jwt_extended import jwt_required
from controllers.financeiro_controller import *
from extensions.n8n_auth import n8n_api_key_required

financeiros_bp = Blueprint("financeiros", __name__)


@financeiros_bp.route("/financeiro/planos", methods=["GET"])
@jwt_required()
def listar_planos():
    return listar_planos_controller()


@financeiros_bp.route("/financeiro/planos", methods=["POST"])
@jwt_required()
def criar_plano():
    return criar_plano_controller()

@financeiros_bp.route("/financeiro/alunos/<int:aluno_id>/plano", methods=["POST"],)
@jwt_required()
def contratar_aluno(aluno_id):
    return contratar_aluno_controller(aluno_id)

@financeiros_bp.route("/financeiro/mensalidades", methods=["GET"])
@jwt_required()
def listar_mensalidades():
    return listar_mensalidades_controller()

@financeiros_bp.route("/financeiro/alunos/<int:aluno_id>/pagamentos", methods=["POST"])
@jwt_required()
def registrar_pagamento(aluno_id):
    return registrar_pagamento_controller(aluno_id)

@financeiros_bp.route("/financeiro/lancamentos", methods=["POST"])
@jwt_required()
def criar_lancamento():
    return criar_lancamento_controller()

@financeiros_bp.route("/financeiro/lancamentos", methods=["GET"])
@jwt_required()
def listar_lancamentos():
    return listar_lancamentos_controller()

@financeiros_bp.route("/financeiro/lancamentos/<int:lancamento_id>/realizar", methods=["PATCH"])
@jwt_required()
def realizar_lancamento(lancamento_id):
    return realizar_lancamento_controller(lancamento_id)

@financeiros_bp.route("/financeiro/resumo", methods=["GET"])
@jwt_required()
def resumo_financeiro():
    return resumo_financeiro_controller()

@financeiros_bp.route("/automacoes/mensalidades/cobrancas", methods=["GET"])
@n8n_api_key_required
def listar_cobrancas_automacao():
    return listar_cobrancas_automacao_controller()

from controllers.cobranca_envio_controller import reservar_cobranca_controller, registrar_aceite_cobranca_controller

@financeiros_bp.route('/automacoes/mensalidades/cobrancas/reservas', methods=['POST'])
@n8n_api_key_required
def reservar_cobranca():
    return reservar_cobranca_controller()

@financeiros_bp.route('/automacoes/mensalidades/cobrancas/envios/<uuid:reserva_id>/aceite', methods=['PATCH'])
@n8n_api_key_required
def registrar_aceite_cobranca(reserva_id):
    return registrar_aceite_cobranca_controller(reserva_id)

