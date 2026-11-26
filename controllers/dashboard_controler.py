
from flask import jsonify
from flask_jwt_extended import get_jwt_identity
from extensions.perfis import PERFIL_ADMIN, PERFIL_DEV, PERFIL_PROFESSOR, perfil_usuario_logado
from flask import jsonify, current_app
from services.dashboard_service import DashboardService

PERFIS_VALIDOS_DASHBOARD = (PERFIL_ADMIN, PERFIL_PROFESSOR, PERFIL_DEV)


def get_dashboard_controller():
    try:
        identidade = get_jwt_identity()
        if identidade is None or not str(identidade).isdigit():
            return jsonify({"erro": "Identidade inválida no token"}), 401

        perfil = perfil_usuario_logado()
        if perfil not in PERFIS_VALIDOS_DASHBOARD:
            return jsonify({"erro": "Usuário inativo ou sem perfil válido"}), 403

        dashboard_data = DashboardService.get_dashboard(perfil=perfil)
        return jsonify(dashboard_data), 200
    except Exception:
        current_app.logger.exception("Erro ao carregar dashboard")
        return jsonify({"erro": "Não foi possível carregar o dashboard."}), 500
