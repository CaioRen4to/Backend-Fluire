from flask import Blueprint
from extensions.limiter_config import limiter
from extensions.n8n_auth import n8n_reagendamento_api_key_required
from controllers.reagendamento_envio_controller import (
    autorizar_envio_reagendamento_controller,
    reservar_envio_reagendamento_controller,
    resultado_envio_reagendamento_controller,
)
from controllers.reagendamento_controller import (
    consultar_reagendamento_controller,
    listar_opcoes_reagendamento_controller,
    confirmar_reagendamento_controller,
    listar_reagendamentos_automacao_controller,
    gerar_link_reagendamento_automacao_controller,
    registrar_envio_reagendamento_automacao_controller,
    registrar_falha_reagendamento_automacao_controller,
)

reagendamento_bp = Blueprint("reagendamento_bp", __name__)


@reagendamento_bp.route("/reagendamentos/<string:token>", methods=["GET"])
@reagendamento_bp.route("/reagendamento/<string:token>", methods=["GET"])
@limiter.limit("30 per minute; 180 per hour")
def consultar_reagendamento(token):
    return consultar_reagendamento_controller(token)


@reagendamento_bp.route("/reagendamentos/<string:token>/opcoes", methods=["GET"])
@reagendamento_bp.route("/reagendamento/<string:token>/opcoes", methods=["GET"])
@limiter.limit("30 per minute; 180 per hour")
def listar_opcoes_reagendamento(token):
    return listar_opcoes_reagendamento_controller(token)


@reagendamento_bp.route("/reagendamentos/<string:token>/confirmar", methods=["POST"])
@reagendamento_bp.route("/reagendamento/<string:token>/confirmar", methods=["POST"])
@limiter.limit("5 per minute; 20 per hour")
def confirmar_reagendamento(token):
    return confirmar_reagendamento_controller(token)


@reagendamento_bp.route("/automacoes/reagendamentos", methods=["GET"])
@reagendamento_bp.route("/automacoes/reagendamentos/pendentes", methods=["GET"])
@n8n_reagendamento_api_key_required
def listar_reagendamentos_automacao():
    return listar_reagendamentos_automacao_controller()


@reagendamento_bp.route("/automacoes/reagendamentos/link", methods=["POST"])
@reagendamento_bp.route("/automacoes/reagendamentos/gerar-link", methods=["POST"])
@n8n_reagendamento_api_key_required
def gerar_link_reagendamento_automacao():
    return gerar_link_reagendamento_automacao_controller()


@reagendamento_bp.route("/automacoes/reagendamentos/enviado", methods=["POST"])
@reagendamento_bp.route("/automacoes/reagendamentos/envios", methods=["POST"])
@reagendamento_bp.route("/automacoes/reagendamentos/notificacoes/sucesso", methods=["POST"])
@n8n_reagendamento_api_key_required
def registrar_envio_reagendamento_automacao():
    return registrar_envio_reagendamento_automacao_controller()


@reagendamento_bp.route("/automacoes/reagendamentos/falha", methods=["POST"])
@reagendamento_bp.route("/automacoes/reagendamentos/falhas", methods=["POST"])
@reagendamento_bp.route("/automacoes/reagendamentos/notificacoes/falha", methods=["POST"])
@n8n_reagendamento_api_key_required
def registrar_falha_reagendamento_automacao():
    return registrar_falha_reagendamento_automacao_controller()



@reagendamento_bp.route("/automacoes/reagendamentos/reservar", methods=["POST"])
@n8n_reagendamento_api_key_required
def reservar_envio_reagendamento():
    return reservar_envio_reagendamento_controller()


@reagendamento_bp.route("/automacoes/reagendamentos/autorizar", methods=["POST"])
@n8n_reagendamento_api_key_required
def autorizar_envio_reagendamento():
    return autorizar_envio_reagendamento_controller()


@reagendamento_bp.route("/automacoes/reagendamentos/resultado", methods=["POST"])
@n8n_reagendamento_api_key_required
def resultado_envio_reagendamento():
    return resultado_envio_reagendamento_controller()
