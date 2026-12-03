from flask import Blueprint
from flask_jwt_extended import jwt_required
from controllers.financeiro_controller import *
from controllers.financeiro_planos_controller import (
    buscar_plano_controller, atualizar_plano_controller,
    desativar_plano_controller, listar_vinculos_controller,
    trocar_plano_controller, cancelar_vinculo_controller,
    listar_alertas_planos_controller, renovar_vinculo_controller,
)
from extensions.n8n_auth import n8n_api_key_required
from extensions.perfis import perfil_requerido, PERFIS_GESTAO

financeiros_bp = Blueprint("financeiros", __name__)


@financeiros_bp.route("/financeiro/planos", methods=["GET"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def listar_planos():
    return listar_planos_controller()


@financeiros_bp.route("/financeiro/planos", methods=["POST"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def criar_plano():
    return criar_plano_controller()

@financeiros_bp.route("/financeiro/planos/alertas", methods=["GET"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def listar_alertas_planos():
    return listar_alertas_planos_controller()

@financeiros_bp.route(
    "/financeiro/alunos/<int:aluno_id>/planos/<int:vinculo_id>/renovar",
    methods=["POST"],
)
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def renovar_plano_aluno(aluno_id, vinculo_id):
    return renovar_vinculo_controller(aluno_id, vinculo_id)

@financeiros_bp.route("/financeiro/planos/<int:plano_id>", methods=["GET"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def buscar_plano(plano_id):
    return buscar_plano_controller(plano_id)

@financeiros_bp.route("/financeiro/planos/<int:plano_id>", methods=["PUT"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def atualizar_plano(plano_id):
    return atualizar_plano_controller(plano_id)

@financeiros_bp.route("/financeiro/planos/<int:plano_id>", methods=["DELETE"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def desativar_plano(plano_id):
    return desativar_plano_controller(plano_id)

@financeiros_bp.route("/financeiro/alunos/<int:aluno_id>/plano", methods=["POST"],)
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def contratar_aluno(aluno_id):
    return contratar_aluno_controller(aluno_id)

@financeiros_bp.route("/financeiro/alunos/<int:aluno_id>/planos", methods=["GET"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def listar_planos_aluno(aluno_id):
    return listar_vinculos_controller(aluno_id)

@financeiros_bp.route(
    "/financeiro/alunos/<int:aluno_id>/planos/<int:vinculo_id>",
    methods=["PUT"],
)
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def trocar_plano_aluno(aluno_id, vinculo_id):
    return trocar_plano_controller(aluno_id, vinculo_id)

@financeiros_bp.route(
    "/financeiro/alunos/<int:aluno_id>/planos/<int:vinculo_id>",
    methods=["DELETE"],
)
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def cancelar_plano_aluno(aluno_id, vinculo_id):
    return cancelar_vinculo_controller(aluno_id, vinculo_id)

@financeiros_bp.route("/financeiro/mensalidades", methods=["GET"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def listar_mensalidades():
    return listar_mensalidades_controller()

@financeiros_bp.route("/financeiro/alunos/<int:aluno_id>/mensalidades/abertas", methods=["GET"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def listar_mensalidades_abertas(aluno_id):
    return listar_mensalidades_abertas_controller(aluno_id)

@financeiros_bp.route("/financeiro/alunos/<int:aluno_id>/pagamentos", methods=["POST"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def registrar_pagamento(aluno_id):
    return registrar_pagamento_controller(aluno_id)

@financeiros_bp.route("/financeiro/lancamentos", methods=["POST"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def criar_lancamento():
    return criar_lancamento_controller()

@financeiros_bp.route("/financeiro/lancamentos", methods=["GET"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def listar_lancamentos():
    return listar_lancamentos_controller()

@financeiros_bp.route("/financeiro/lancamentos/<int:lancamento_id>/realizar", methods=["PATCH"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def realizar_lancamento(lancamento_id):
    return realizar_lancamento_controller(lancamento_id)

@financeiros_bp.route("/financeiro/lancamentos/<int:lancamento_id>", methods=["PUT"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def atualizar_lancamento(lancamento_id):
    return atualizar_lancamento_controller(lancamento_id)


@financeiros_bp.route("/financeiro/lancamentos/<int:lancamento_id>", methods=["DELETE"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def excluir_lancamento(lancamento_id):
    return excluir_lancamento_controller(lancamento_id)


@financeiros_bp.route("/financeiro/mensalidades/<int:mensalidade_id>", methods=["DELETE"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def excluir_mensalidade(mensalidade_id):
    return excluir_mensalidade_controller(mensalidade_id)

@financeiros_bp.route("/financeiro/resumo", methods=["GET"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def resumo_financeiro():
    return resumo_financeiro_controller()

@financeiros_bp.route("/automacoes/mensalidades/cobrancas", methods=["GET"])
@n8n_api_key_required
def listar_cobrancas_automacao():
    return listar_cobrancas_automacao_controller()

from controllers.cobranca_envio_controller import (reservar_cobranca_controller, registrar_aceite_cobranca_controller,
                                                      revalidar_cobranca_controller, registrar_falha_cobranca_controller)

@financeiros_bp.route('/automacoes/mensalidades/cobrancas/envios/<uuid:reserva_id>/revalidacao', methods=['POST'])
@n8n_api_key_required
def revalidar_cobranca(reserva_id):
    return revalidar_cobranca_controller(reserva_id)

@financeiros_bp.route('/automacoes/mensalidades/cobrancas/envios/<uuid:reserva_id>/falha', methods=['PATCH'])
@n8n_api_key_required
def registrar_falha_cobranca(reserva_id):
    return registrar_falha_cobranca_controller(reserva_id)

@financeiros_bp.route('/automacoes/mensalidades/cobrancas/reservas', methods=['POST'])
@n8n_api_key_required
def reservar_cobranca():
    return reservar_cobranca_controller()

@financeiros_bp.route('/automacoes/mensalidades/cobrancas/envios/<uuid:reserva_id>/aceite', methods=['PATCH'])
@n8n_api_key_required
def registrar_aceite_cobranca(reserva_id):
    return registrar_aceite_cobranca_controller(reserva_id)
