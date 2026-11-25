from uuid import UUID

from flask import current_app, jsonify, request

from models.reagendamento_envio_model import ReagendamentoEnvioModel
from services.token_reagendamento_service import TokenReagendamentoService


def _entrada(com_reserva=False):
    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        raise ValueError("Envie um objeto JSON.")
    execution_id = dados.get("execution_id")
    if not isinstance(execution_id, str) or not 1 <= len(execution_id.strip()) <= 128:
        raise ValueError("execution_id inválido.")
    if com_reserva:
        try:
            dados["reserva_id"] = str(UUID(dados["reserva_id"]))
        except (KeyError, TypeError, ValueError, AttributeError) as erro:
            raise ValueError("reserva_id inválido.") from erro
    return dados, execution_id.strip()


def _falha_interna():
    current_app.logger.exception("Falha ao processar a notificação de reagendamento.")
    return jsonify({"erro": "Não foi possível processar a notificação."}), 500


def reservar_envio_reagendamento_controller():
    try:
        dados, execution_id = _entrada()
        token = dados.get("token")
        if not isinstance(token, str) or not token.strip():
            raise ValueError("token obrigatório.")
        payload = TokenReagendamentoService.validar_token(token)
        if not payload:
            return jsonify({"reservado": False})
        reserva_id = ReagendamentoEnvioModel.reservar(payload, execution_id)
        if not reserva_id:
            return jsonify({"reservado": False})
        return jsonify({"reservado": True, "reserva_id": reserva_id})
    except ValueError as erro:
        return jsonify({"erro": str(erro)}), 400
    except Exception:
        return _falha_interna()


def autorizar_envio_reagendamento_controller():
    try:
        dados, execution_id = _entrada(com_reserva=True)
        envio = ReagendamentoEnvioModel.autorizar(dados["reserva_id"], execution_id)
        if envio is None:
            return jsonify({"autorizado": False})
        return jsonify({"autorizado": True, **envio})
    except ValueError as erro:
        return jsonify({"erro": str(erro)}), 400
    except Exception:
        return _falha_interna()


def resultado_envio_reagendamento_controller():
    try:
        dados, execution_id = _entrada(com_reserva=True)
        status = dados.get("status")
        message_id = dados.get("message_id")
        if status not in ("enviado", "incerto"):
            raise ValueError("status inválido.")
        if status == "enviado":
            if not isinstance(message_id, str) or not 1 <= len(message_id.strip()) <= 255:
                raise ValueError("message_id inválido.")
            message_id = message_id.strip()
        elif message_id is not None:
            raise ValueError("message_id só se aplica a um envio confirmado.")
        registrado = ReagendamentoEnvioModel.registrar_resultado(
            dados["reserva_id"], execution_id, status, message_id
        )
        if not registrado:
            return jsonify({"registrado": False}), 409
        return jsonify({"registrado": True})
    except ValueError as erro:
        return jsonify({"erro": str(erro)}), 400
    except Exception:
        return _falha_interna()
