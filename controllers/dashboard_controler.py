from flask import jsonify, current_app
from services.dashboard_service import DashboardService


def get_dashboard_controller():
    try:
        dashboard_data = DashboardService.get_dashboard()
        return jsonify(dashboard_data), 200
    except Exception:
        current_app.logger.exception("Erro ao carregar dashboard")
        return jsonify({"erro": "Não foi possível carregar o dashboard."}), 500
