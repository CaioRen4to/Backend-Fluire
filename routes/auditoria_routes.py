from flask import Blueprint
from flask_jwt_extended import jwt_required
from controllers.auditoria_controller import buscar_auditoria_controller
from extensions.perfis import PERFIS_GESTAO, perfil_requerido

auditoria_bp = Blueprint("auditoria", __name__)


@auditoria_bp.route("/auditoria", methods=["GET"])
@jwt_required()
@perfil_requerido(*PERFIS_GESTAO)
def buscar_auditoria():
    return buscar_auditoria_controller()
