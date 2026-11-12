from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_limiter.util import get_remote_address
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge, UnsupportedMediaType

from extensions.limiter_config import limiter
from services.consultor_errors import ConsultorError
from services.consultor_service import confirmar_proposta, preparar_mensagem, transcrever_audio

consultor_bp = Blueprint('consultor_bp', __name__, url_prefix='/consultor')
MAX_REQUEST_BYTES = 8 * 1024 * 1024


@consultor_bp.before_request
def limitar_corpo():
    request.max_content_length = MAX_REQUEST_BYTES
    if request.content_length is not None and request.content_length > MAX_REQUEST_BYTES:
        raise RequestEntityTooLarge()


def _usuario_limite():
    return 'consultor:' + str(get_jwt_identity())


def _executar(service):
    try:
        dados = request.get_json()
        return jsonify(service(dados, get_jwt_identity())), 200
    except ConsultorError as error:
        return jsonify({'erro': str(error)}), error.status
    except (BadRequest, UnsupportedMediaType):
        return jsonify({'erro': 'Envie um objeto JSON válido.'}), 400
    except RequestEntityTooLarge:
        return jsonify({'erro': 'A solicitação excede o limite de 8 MB.'}), 413
    except Exception:
        # No upstream payloads, SQL details, credentials or personal data in logs/responses.
        return jsonify({'erro': 'Não foi possível concluir a operação. Verifique a configuração do consultor e tente novamente.'}), 503


@consultor_bp.errorhandler(413)
def corpo_grande(_error):
    return jsonify({'erro': 'A solicitação excede o limite de 8 MB.'}), 413


@consultor_bp.post('/mensagens')
@jwt_required()
@limiter.limit('30 per minute', key_func=get_remote_address)
@limiter.limit('10 per minute', key_func=_usuario_limite)
def mensagens():
    return _executar(preparar_mensagem)


@consultor_bp.post('/confirmacoes')
@jwt_required()
@limiter.limit('30 per minute', key_func=get_remote_address)
@limiter.limit('10 per minute', key_func=_usuario_limite)
def confirmacoes():
    return _executar(confirmar_proposta)


@consultor_bp.post('/transcrever')
@jwt_required()
@limiter.limit('30 per minute', key_func=get_remote_address)
@limiter.limit('15 per minute', key_func=_usuario_limite)
def transcrever():
    return _executar(transcrever_audio)
