from flask import jsonify, request, current_app
from flask_jwt_extended import jwt_required
from models.auditoria_model import AuditoriaModel


@jwt_required()
def buscar_auditoria_controller():
    try:
        limite = request.args.get("limite", default=50, type=int)
        registros = AuditoriaModel.listar(limite=limite)
        return jsonify(registros), 200
    except Exception:
        current_app.logger.exception("Erro ao consultar auditoria")
        return jsonify({"erro": "Não foi possível consultar a auditoria."}), 500
