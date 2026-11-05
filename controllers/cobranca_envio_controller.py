import re
from flask import request, jsonify, current_app
from models.cobranca_envio_model import CobrancaEnvioModel
from services.financeiro_service import FinanceiroService


def _dados():
    dados = request.get_json(silent=True)
    if not isinstance(dados, dict):
        raise ValueError('Envie um objeto JSON.')
    execution_id = dados.get('execution_id')
    if not isinstance(execution_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', execution_id):
        raise ValueError('execution_id inválido.')
    return dados, execution_id


def reservar_cobranca_controller():
    try:
        dados, execution_id = _dados()
        mensalidade_id = dados.get('mensalidade_id')
        if type(mensalidade_id) is not int or not 0 < mensalidade_id < 2**63:
            raise ValueError('mensalidade_id inválido.')
        # Sempre reconsulta a elegibilidade de hoje; dados do cliente não são usados para cobrar.
        resultado = FinanceiroService.listar_cobrancas_automacao_service()
        cobranca = next((c for c in resultado['cobrancas'] if c['mensalidade_id'] == mensalidade_id), None)
        if cobranca is None:
            return jsonify(reservado=False, motivo='nao_elegivel'), 200
        reserva_id = CobrancaEnvioModel.reservar(mensalidade_id, resultado['data_referencia'], execution_id)
        if reserva_id is None:
            return jsonify(reservado=False, motivo='ja_reservada'), 200
        return jsonify(reservado=True, reserva_id=reserva_id, execution_id=execution_id,
                       data_referencia=resultado['data_referencia'], cobranca=cobranca), 200
    except ValueError as error:
        return jsonify(erro=str(error)), 400
    except Exception:
        current_app.logger.error('Falha ao reservar aviso de mensalidade.')
        return jsonify(erro='Não foi possível reservar o aviso.'), 503


def revalidar_cobranca_controller(reserva_id):
    try:
        _, execution_id = _dados()
        autorizado = CobrancaEnvioModel.revalidar(reserva_id, execution_id)
        # True é autorização consumível uma única vez; respostas posteriores são false.
        return jsonify(autorizado=autorizado), 200
    except ValueError as error:
        return jsonify(erro=str(error)), 400
    except Exception:
        current_app.logger.error('Falha ao revalidar aviso de mensalidade.')
        return jsonify(erro='Não foi possível revalidar o aviso.'), 503


def registrar_falha_cobranca_controller(reserva_id):
    try:
        dados, execution_id = _dados()
        motivo = dados.get('motivo')
        if motivo not in ('timeout', 'erro_api', 'resposta_ambigua', 'falha_fluxo'):
            raise ValueError('motivo inválido.')
        if not CobrancaEnvioModel.registrar_falha(reserva_id, execution_id, motivo):
            return jsonify(erro='Reserva incompatível ou finalizada.'), 409
        return jsonify(status='falha_ambigua'), 200
    except ValueError as error:
        return jsonify(erro=str(error)), 400
    except Exception:
        current_app.logger.error('Falha ao registrar falha do aviso.')
        return jsonify(erro='Não foi possível registrar a falha.'), 503


def registrar_aceite_cobranca_controller(reserva_id):
    try:
        dados, execution_id = _dados()
        message_id = dados.get('message_id')
        if not isinstance(message_id, str) or not message_id.strip() or len(message_id) > 255:
            raise ValueError('message_id inválido.')
        if not CobrancaEnvioModel.registrar_aceite(reserva_id, execution_id, message_id):
            return jsonify(erro='Reserva incompatível com esta execução ou aceite.'), 409
        return jsonify(status='aceito_pela_api'), 200
    except ValueError as error:
        return jsonify(erro=str(error)), 400
    except Exception:
        current_app.logger.error('Falha ao registrar aceite do aviso de mensalidade.')
        return jsonify(erro='Não foi possível registrar o aceite.'), 503
