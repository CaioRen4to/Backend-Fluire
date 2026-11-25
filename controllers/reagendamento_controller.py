import os
import re
from datetime import timedelta
from flask import request, jsonify, current_app
import requests

from models.turmas_model import normalizar_data, normalizar_horario, turma_ocorre_na_data
from models.turmas_aluno_model import (
    TurmasAlunoModel,
    CapacidadeTurmaExcedidaError,
    MatriculaDuplicadaTurmaError,
    ReagendamentoError,
    aluno_programado_na_data,
    _formatar_resumo_aula,
)
from models.reagendamento_envio_model import ReagendamentoEnvioModel
from services.token_reagendamento_service import (
    TokenReagendamentoService,
    agora_sao_paulo,
    normalizar_datetime_sao_paulo,
)

PADRAO_AULA_ID_COMPOSTO = re.compile(r"^(\d+)-(\d{4}-\d{2}-\d{2})$")


def _normalizar_telefone_whatsapp(telefone_raw):
    telefone = "".join(c for c in str(telefone_raw or "") if c.isdigit())
    if len(telefone) in (10, 11):
        telefone = "55" + telefone
    return telefone


def _notificar_confirmacao_n8n(resultado):
    """
    envia notificação de confirmação de reagendamento ao aluno via webhook do n8n,
    seguindo o padrão de payload do projeto, sem interromper o fluxo caso o webhook
    não esteja configurado ou indisponível.
    """
    url = os.getenv("N8N_WEBHOOK_URL")
    if not url or not url.strip():
        return False

    try:
        timeout = int(os.getenv("N8N_TIMEOUT", 10))
    except (TypeError, ValueError):
        timeout = 10

    aluno = resultado.get("aluno") or {}
    nova_aula = resultado.get("nova_aula") or {}
    aula_anterior = resultado.get("aula_anterior") or {}

    payload = {
        "turma_aluno_id": nova_aula.get("turma_aluno_id"),
        "aluno_id": aluno.get("id"),
        "aluno_nome": aluno.get("nome"),
        "telefone": _normalizar_telefone_whatsapp(aluno.get("telefone")),
        "turma_id": nova_aula.get("turma_id"),
        "turma_nome": nova_aula.get("nome"),
        "professor_nome": nova_aula.get("professor_nome"),
        "data": nova_aula.get("data"),
        "horario_inicio": nova_aula.get("horario_inicio"),
        "horario_fim": nova_aula.get("horario_fim"),
        "aula_anterior": {
            "turma_id": aula_anterior.get("turma_id"),
            "turma_nome": aula_anterior.get("nome"),
            "professor_nome": aula_anterior.get("professor_nome"),
            "data": aula_anterior.get("data"),
            "horario_inicio": aula_anterior.get("horario_inicio"),
            "horario_fim": aula_anterior.get("horario_fim"),
        },
        "tipo_aviso": "confirmacao_reagendamento",
    }

    body = {
        "evento": "reagendamento_confirmado",
        "payload": payload,
        "origem": "backend-fluire",
    }

    try:
        resp = requests.post(
            url.strip(),
            json=body,
            timeout=timeout,
            headers={"Content-Type": "application/json"},
        )
        resp.raise_for_status()
        return True
    except Exception:
        current_app.logger.warning(
            "Não foi possível enviar notificação de reagendamento confirmado para o n8n."
        )
        return False


def _extrair_destino_payload(dados):
    """
    Extrai e valida (nova_turma_id, nova_data) do corpo JSON.
    Suporta tanto {"turma_id": 2, "data": "2026-11-07"} quanto {"aula_id": "2-2026-11-07"}.
    """
    if not isinstance(dados, dict):
        raise ValueError("Corpo da requisição JSON inválido.")

    turma_id_raw = (
        dados.get("turma_id")
        if "turma_id" in dados
        else dados.get("nova_turma_id", dados.get("turmaId"))
    )
    data_raw = (
        dados.get("data")
        if "data" in dados
        else dados.get("nova_data", dados.get("data_inicio", dados.get("dataAula")))
    )
    aula_id_composto = dados.get("aula_id") or dados.get("aulaId")

    if (turma_id_raw is None or data_raw is None) and isinstance(aula_id_composto, str):
        match = PADRAO_AULA_ID_COMPOSTO.match(aula_id_composto.strip())
        if match:
            if turma_id_raw is None:
                turma_id_raw = int(match.group(1))
            if data_raw is None:
                data_raw = match.group(2)

    if isinstance(turma_id_raw, bool) or turma_id_raw is None:
        raise ValueError("turma_id de destino é obrigatório.")

    try:
        nova_turma_id = int(turma_id_raw)
    except (TypeError, ValueError):
        raise ValueError("turma_id deve ser um número inteiro positivo.")

    if nova_turma_id <= 0:
        raise ValueError("turma_id deve ser um número inteiro positivo.")

    nova_data = normalizar_data(data_raw, "data", obrigatorio=True)
    return nova_turma_id, nova_data


def _resolver_token(identificador):
    """
    Converte o código curto no token assinado; tokens longos (links antigos) passam direto.
    A assinatura e a expiração continuam sendo conferidas por validar_token.
    """
    if TokenReagendamentoService.eh_codigo_curto(identificador):
        return ReagendamentoEnvioModel.buscar_token_por_codigo_curto(identificador)
    return identificador


def consultar_reagendamento_controller(token):
    try:
        payload = TokenReagendamentoService.validar_token(_resolver_token(token))
        if not payload:
            return jsonify({
                "erro": "Link de reagendamento inválido ou expirado."
            }), 410

        contexto = TurmasAlunoModel.buscar_contexto_reagendamento(payload["turma_aluno_id"])
        data_original, _, _, expira_em_banco = TurmasAlunoModel.validar_contexto_reagendamento(
            contexto,
            payload,
        )

        opcoes = TurmasAlunoModel.listar_opcoes_reagendamento(
            aluno_id=payload["aluno_id"],
            turma_id_original=contexto["turma_id"],
            data_original=data_original,
        )

        aula_atual = _formatar_resumo_aula(
            turma_id=contexto["turma_id"],
            turma_nome=contexto["turma_nome"],
            data_aula=data_original,
            horario_inicio=contexto["horario_inicio"],
            horario_fim=contexto["horario_fim"],
            professor_nome=contexto.get("professor_nome"),
            usuario_id=contexto.get("usuario_id"),
            vinculo_id=contexto["id"],
        )

        return jsonify({
            "valido": True,
            "expira_em": expira_em_banco.isoformat(),
            "aluno": {
                "id": contexto["aluno_id"],
                "nome": contexto["aluno_nome"],
            },
            "aulaAtual": aula_atual,
            "aula_atual": aula_atual,
            "datas": opcoes["datas"],
            "aulas": opcoes["aulas"],
            "turmas_disponiveis": opcoes["aulas"],
        }), 200

    except ReagendamentoError as e:
        return jsonify({"erro": str(e)}), e.status_code
    except RuntimeError:
        current_app.logger.error("Configuração de segurança do reagendamento ausente.")
        return jsonify({"erro": "Serviço de reagendamento temporariamente indisponível."}), 503
    except Exception:
        current_app.logger.exception("Erro ao consultar link de reagendamento.")
        return jsonify({"erro": "Erro interno ao consultar o reagendamento."}), 500


def listar_opcoes_reagendamento_controller(token):
    try:
        payload = TokenReagendamentoService.validar_token(_resolver_token(token))
        if not payload:
            return jsonify({
                "erro": "Link de reagendamento inválido ou expirado."
            }), 410

        contexto = TurmasAlunoModel.buscar_contexto_reagendamento(payload["turma_aluno_id"])
        data_original, _, _, expira_em_banco = TurmasAlunoModel.validar_contexto_reagendamento(
            contexto,
            payload,
        )

        data_filtro = request.args.get("data")
        opcoes = TurmasAlunoModel.listar_opcoes_reagendamento(
            aluno_id=payload["aluno_id"],
            turma_id_original=contexto["turma_id"],
            data_original=data_original,
            data_filtro=data_filtro if data_filtro else None,
        )

        return jsonify({
            "expira_em": expira_em_banco.isoformat(),
            "datas": opcoes["datas"],
            "aulas": opcoes["aulas"],
            "turmas_disponiveis": opcoes["aulas"],
        }), 200

    except ValueError as e:
        return jsonify({"erro": str(e)}), 400
    except ReagendamentoError as e:
        return jsonify({"erro": str(e)}), e.status_code
    except RuntimeError:
        current_app.logger.error("Configuração de segurança do reagendamento ausente.")
        return jsonify({"erro": "Serviço de reagendamento temporariamente indisponível."}), 503
    except Exception:
        current_app.logger.exception("Erro ao listar opções de reagendamento.")
        return jsonify({"erro": "Erro interno ao listar turmas disponíveis."}), 500


def confirmar_reagendamento_controller(token):
    try:
        payload = TokenReagendamentoService.validar_token(_resolver_token(token))
        if not payload:
            return jsonify({
                "erro": "Link de reagendamento inválido ou expirado."
            }), 410

        dados = request.get_json(silent=True)
        if not isinstance(dados, dict):
            return jsonify({"erro": "Corpo da requisição JSON inválido."}), 400

        if "aluno_id" in dados and dados["aluno_id"] is not None:
            if type(dados["aluno_id"]) is not int or dados["aluno_id"] != payload["aluno_id"]:
                return jsonify({"erro": "Este link não pertence ao aluno informado."}), 403

        if "turma_aluno_id" in dados and dados["turma_aluno_id"] is not None:
            if type(dados["turma_aluno_id"]) is not int or dados["turma_aluno_id"] != payload["turma_aluno_id"]:
                return jsonify({"erro": "Agendamento incompatível com o token informado."}), 403

        nova_turma_id, nova_data = _extrair_destino_payload(dados)

        resultado = TurmasAlunoModel.confirmar_reagendamento_atomico(
            vinculo_id=payload["turma_aluno_id"],
            aluno_id=payload["aluno_id"],
            payload_token=payload,
            nova_turma_id=nova_turma_id,
            nova_data=nova_data,
        )

        notificacao_enviada = _notificar_confirmacao_n8n(resultado)

        return jsonify({
            "mensagem": "Reagendamento confirmado com sucesso.",
            "aluno": {
                "id": resultado["aluno"]["id"],
                "nome": resultado["aluno"]["nome"],
            },
            "aula_anterior": resultado["aula_anterior"],
            "aulaAnterior": resultado["aula_anterior"],
            "nova_aula": resultado["nova_aula"],
            "novaAula": resultado["nova_aula"],
            "dados": resultado["vinculo"],
            "notificacao_enviada": notificacao_enviada,
        }), 200

    except ValueError as e:
        return jsonify({"erro": str(e)}), 400
    except LookupError as e:
        return jsonify({"erro": str(e)}), 404
    except (CapacidadeTurmaExcedidaError, MatriculaDuplicadaTurmaError) as e:
        return jsonify({"erro": str(e)}), 409
    except ReagendamentoError as e:
        return jsonify({"erro": str(e)}), e.status_code
    except RuntimeError:
        current_app.logger.error("Configuração de segurança do reagendamento ausente.")
        return jsonify({"erro": "Serviço de reagendamento temporariamente indisponível."}), 503
    except Exception:
        current_app.logger.exception("Erro ao confirmar reagendamento.")
        return jsonify({"erro": "Erro interno ao confirmar o reagendamento."}), 500


def listar_reagendamentos_automacao_controller():
    try:
        janela_raw = request.args.get("janela_minutos", "5")
        try:
            janela_minutos = int(janela_raw)
        except (TypeError, ValueError):
            return jsonify({"erro": "janela_minutos deve ser um número inteiro."}), 400

        if janela_minutos < 1 or janela_minutos > 60:
            return jsonify({"erro": "janela_minutos deve estar entre 1 e 60."}), 400

        data_hora_param = request.args.get("data_hora")
        if data_hora_param is not None:
            if not data_hora_param.strip():
                return jsonify({"erro": "data_hora inválida."}), 400
            try:
                agora_ref = normalizar_datetime_sao_paulo(data_hora_param)
            except (TypeError, ValueError):
                return jsonify({"erro": "data_hora inválida."}), 400
        else:
            agora_ref = agora_sao_paulo()

        resultado = TurmasAlunoModel.listar_elegiveis_reagendamento_n8n(
            agora_sp=agora_ref,
            janela_minutos=janela_minutos,
            retomar_vespera=request.args.get("retomar_vespera") == "1",
        )
        return jsonify(resultado), 200

    except RuntimeError:
        current_app.logger.error("REAGENDAMENTO_SECRET_KEY não configurada no servidor.")
        return jsonify({"erro": "Configuração de reagendamento ausente no servidor."}), 503
    except Exception:
        current_app.logger.exception("Erro ao consultar reagendamentos para o n8n.")
        return jsonify({"erro": "Não foi possível consultar os agendamentos para reagendamento."}), 500


def gerar_link_reagendamento_automacao_controller():
    try:
        dados = request.get_json(silent=True)
        if not isinstance(dados, dict):
            return jsonify({"erro": "Envie um objeto JSON."}), 400

        turma_aluno_id = dados.get("turma_aluno_id")
        if type(turma_aluno_id) is not int or turma_aluno_id <= 0:
            return jsonify({"erro": "turma_aluno_id inválido."}), 400

        contexto = TurmasAlunoModel.buscar_contexto_reagendamento(turma_aluno_id)
        if not contexto:
            return jsonify({"erro": "Agendamento não encontrado."}), 404

        if not contexto.get("ativo", True) or not contexto.get("turma_ativa", True) or not contexto.get("aluno_ativo", True):
            return jsonify({"erro": "Agendamento, turma ou aluno inativo."}), 409

        agora_ref = agora_sao_paulo()

        data_raw = dados.get("data")
        if data_raw is not None:
            data_aula = normalizar_data(data_raw, "data", obrigatorio=True)
        else:
            tipo_v = (contexto.get("tipo_recorrencia") or "semanal").lower()
            if tipo_v in ("pontual", "reposicao", "avulsa"):
                data_aula = normalizar_data(contexto["data_inicio"], "data_inicio")
            else:
                hoje = agora_ref.date()
                amanha = hoje + timedelta(days=1)
                data_aula = None
                for candidata in (hoje, amanha):
                    if aluno_programado_na_data(contexto, candidata):
                        data_aula = candidata
                        break
                if data_aula is None:
                    data_aula = normalizar_data(contexto["data_inicio"], "data_inicio")

        turma_info = {
            "ativo": contexto.get("turma_ativa", True),
            "tipo_recorrencia": contexto.get("turma_tipo_recorrencia") or "semanal",
            "dias_semana": contexto.get("turma_dias_semana"),
            "dia_mes": contexto.get("turma_dia_mes"),
            "data_inicio": contexto.get("turma_data_inicio"),
            "data_fim": contexto.get("turma_data_fim"),
        }

        if not aluno_programado_na_data(contexto, data_aula) or not turma_ocorre_na_data(turma_info, data_aula):
            return jsonify({"erro": "O aluno não possui aula programada nesta turma para a data informada."}), 409

        datas_reagendadas = {
            normalizar_data(d, obrigatorio=False)
            for d in (contexto.get("datas_reagendadas") or [])
            if d is not None
        }
        if (contexto.get("tipo_recorrencia") or "semanal").lower() in ("diaria", "semanal", "mensal") and data_aula in datas_reagendadas:
            return jsonify({"erro": "Esta ocorrência já foi reagendada."}), 409

        h_ini = normalizar_horario(contexto["horario_inicio"])
        h_fim = normalizar_horario(contexto["horario_fim"])
        expira_em = TokenReagendamentoService.calcular_expiracao(data_aula, h_ini)

        if agora_ref >= expira_em:
            return jsonify({
                "erro": "O prazo para reagendar esta aula encerrou (limite de 2 horas antes do início)."
            }), 409

        token = TokenReagendamentoService.gerar_token(
            aluno_id=int(contexto["aluno_id"]),
            turma_aluno_id=int(contexto["id"]),
            expira_em=expira_em,
        )
        link = TokenReagendamentoService.montar_link_reagendamento(token)

        return jsonify({
            "turma_aluno_id": int(contexto["id"]),
            "aluno_id": int(contexto["aluno_id"]),
            "aluno_nome": contexto["aluno_nome"],
            "telefone": _normalizar_telefone_whatsapp(contexto.get("telefone")),
            "turma_id": int(contexto["turma_id"]),
            "turma_nome": contexto["turma_nome"],
            "professor_nome": contexto.get("professor_nome") or f"Professor #{contexto.get('usuario_id')}",
            "data": data_aula.isoformat(),
            "horario_inicio": h_ini.strftime("%H:%M"),
            "horario_fim": h_fim.strftime("%H:%M"),
            "expira_em": expira_em.isoformat(),
            "token": token,
            "link": link,
            "tipo_aviso": "reagendamento_aula",
        }), 200

    except ValueError as e:
        return jsonify({"erro": str(e)}), 400
    except RuntimeError:
        current_app.logger.error("REAGENDAMENTO_SECRET_KEY não configurada no servidor.")
        return jsonify({"erro": "Configuração de reagendamento ausente no servidor."}), 503
    except Exception:
        current_app.logger.exception("Erro ao gerar link de reagendamento para o n8n.")
        return jsonify({"erro": "Não foi possível gerar o link de reagendamento."}), 500


def _registrar_resultado_notificacao_automacao(status_padrao):
    try:
        dados = request.get_json(silent=True)
        if not isinstance(dados, dict):
            return jsonify({"erro": "Envie um objeto JSON."}), 400

        turma_aluno_id = dados.get("turma_aluno_id")
        data_raw = dados.get("data") if dados.get("data") is not None else dados.get("data_aula")
        aluno_id = dados.get("aluno_id")
        token_raw = dados.get("token")

        if token_raw is not None:
            if not isinstance(token_raw, str) or not token_raw.strip():
                return jsonify({"erro": "token inválido."}), 400
            payload_tok = TokenReagendamentoService.validar_token(token_raw.strip())
            if not payload_tok:
                return jsonify({"erro": "Token inválido ou expirado."}), 400
            data_tok, _, _ = TokenReagendamentoService.extrair_referencia_original(payload_tok)
            if turma_aluno_id is None:
                turma_aluno_id = payload_tok["turma_aluno_id"]
            elif type(turma_aluno_id) is not int or turma_aluno_id != payload_tok["turma_aluno_id"]:
                return jsonify({"erro": "turma_aluno_id incompatível com o token informado."}), 400

            if aluno_id is None:
                aluno_id = payload_tok["aluno_id"]
            elif type(aluno_id) is not int or aluno_id != payload_tok["aluno_id"]:
                return jsonify({"erro": "aluno_id incompatível com o token informado."}), 400

            if data_raw is None:
                data_raw = data_tok.isoformat()
            elif normalizar_data(data_raw, "data", obrigatorio=True) != data_tok:
                return jsonify({"erro": "data incompatível com o token informado."}), 400

        if type(turma_aluno_id) is not int or turma_aluno_id <= 0:
            return jsonify({"erro": "turma_aluno_id inválido."}), 400

        data_aula = normalizar_data(data_raw, "data", obrigatorio=True)

        if aluno_id is not None and (type(aluno_id) is not int or aluno_id <= 0):
            return jsonify({"erro": "aluno_id inválido."}), 400

        message_id = dados.get("message_id")
        if message_id is not None:
            if not isinstance(message_id, str) or not message_id.strip() or len(message_id.strip()) > 255:
                return jsonify({"erro": "message_id inválido."}), 400

        execution_id = dados.get("execution_id")
        if execution_id is not None:
            if not isinstance(execution_id, str) or not execution_id.strip() or len(execution_id.strip()) > 255:
                return jsonify({"erro": "execution_id inválido."}), 400

        erro_msg = None
        if status_padrao == "falha":
            erro_msg = (
                dados.get("erro")
                if dados.get("erro") is not None
                else (dados.get("motivo") if dados.get("motivo") is not None else dados.get("detalhe"))
            )
            if erro_msg is not None and (not isinstance(erro_msg, str) or not erro_msg.strip()):
                return jsonify({"erro": "erro inválido."}), 400

        resultado = TurmasAlunoModel.registrar_resultado_notificacao_reagendamento(
            turma_aluno_id=turma_aluno_id,
            data_aula=data_aula,
            status=status_padrao,
            aluno_id=aluno_id,
            message_id=message_id,
            execution_id=execution_id,
            erro=erro_msg,
        )
        return jsonify(resultado), 201

    except ValueError as e:
        return jsonify({"erro": str(e)}), 400
    except ReagendamentoError as e:
        return jsonify({"erro": str(e)}), e.status_code
    except Exception:
        current_app.logger.exception("Erro ao registrar resultado de notificação de reagendamento.")
        return jsonify({"erro": "Não foi possível registrar o resultado da notificação."}), 500


def registrar_envio_reagendamento_automacao_controller():
    return _registrar_resultado_notificacao_automacao("enviado")


def registrar_falha_reagendamento_automacao_controller():
    return _registrar_resultado_notificacao_automacao("falha")

