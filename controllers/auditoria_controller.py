from flask import jsonify, request, current_app
from flask_jwt_extended import jwt_required
from models.auditoria_model import AuditoriaModel


@jwt_required()
def buscar_auditoria_controller():
    try:
        # Ausente ou inválido vira 50; fora de 1..200 é ajustado para o extremo.
        limite = max(1, min(request.args.get("limite", default=50, type=int), 200))
        registros = AuditoriaModel.listar(limite=limite)
        return jsonify(registros), 200
    except Exception:
        current_app.logger.exception("Erro ao consultar auditoria")
        return jsonify({"erro": "Não foi possível consultar a auditoria."}), 500
