from datetime import date
# pyrefly: ignore[missing-import]
from flask import request, jsonify, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from models.turmas_model import (
    TurmasModel,
    CAPACIDADE_PADRAO_TURMA,
    ConflitoHorarioTurmaError,
    TIPOS_RECORRENCIA_TURMA,
    normalizar_horario,
    calcular_horario_fim_padrao,
    normalizar_data,
    normalizar_dias_semana,
)
from models.turmas_aluno_model import TurmasAlunoModel
from models.usuario_model import UsuarioModel

MENSAGEM_PROFESSOR_INVALIDO = "Selecione um professor ativo válido"


def _obter_usuario_logado_id():
    identidade = get_jwt_identity()
    if identidade is not None and str(identidade).isdigit():
        return int(identidade)
    return None


def _validar_payload_turma(dados, base_existente=None):
    if not isinstance(dados, dict):
        raise ValueError("Corpo da requisição JSON inválido")

    nome = dados.get("nome", base_existente.get("nome") if base_existente else None)
    if not isinstance(nome, str) or not nome.strip():
        raise ValueError("Nome da turma é obrigatório")
    nome = nome.strip()

    usuario_id = dados.get("usuario_id", base_existente.get("usuario_id") if base_existente else None)
    if isinstance(usuario_id, bool) or usuario_id is None:
        raise ValueError("ID do usuário (professor) é obrigatório")
    try:
        usuario_id = int(usuario_id)
    except (TypeError, ValueError):
        raise ValueError("ID do usuário deve ser um número inteiro")

    horario_inicio_raw = dados.get(
        "horario_inicio", base_existente.get("horario_inicio") if base_existente else None
    )
    if not horario_inicio_raw:
        raise ValueError("Horário de início é obrigatório")
    horario_inicio = normalizar_horario(horario_inicio_raw, "horario_inicio")

    if "horario_fim" in dados:
        horario_fim_raw = dados.get("horario_fim")
    elif base_existente and "horario_inicio" not in dados:
        horario_fim_raw = base_existente.get("horario_fim")
    else:
        horario_fim_raw = None

    horario_fim = calcular_horario_fim_padrao(horario_inicio, horario_fim_raw)

    tipo_recorrencia = (
        dados.get("tipo_recorrencia")
        or dados.get("frequencia")
        or (base_existente.get("tipo_recorrencia") if base_existente else "semanal")
    )
    tipo_recorrencia = str(tipo_recorrencia).strip().lower()
    if tipo_recorrencia not in TIPOS_RECORRENCIA_TURMA:
        raise ValueError(
            f"tipo_recorrencia inválido. Valores permitidos: {', '.join(TIPOS_RECORRENCIA_TURMA)}"
        )

    data_inicio_raw = (
        dados.get("data_inicio")
        or dados.get("data_aula")
        or dados.get("data")
        or (base_existente.get("data_inicio") if base_existente else date.today().isoformat())
    )
    data_inicio = normalizar_data(data_inicio_raw, "data_inicio", obrigatorio=True)

    if "data_fim" in dados:
        data_fim = normalizar_data(dados.get("data_fim"), "data_fim", obrigatorio=False)
    elif base_existente:
        data_fim = normalizar_data(base_existente.get("data_fim"), "data_fim", obrigatorio=False)
    else:
        data_fim = None

    if data_fim and data_fim < data_inicio:
        raise ValueError("data_fim deve ser maior ou igual a data_inicio")

    if "dias_semana" in dados or "dia_semana" in dados:
        dias_raw = dados.get("dias_semana") if "dias_semana" in dados else dados.get("dia_semana")
        dias_semana = normalizar_dias_semana(dias_raw)
    elif base_existente:
        dias_semana = base_existente.get("dias_semana")
    else:
        dias_semana = None

    if tipo_recorrencia == "semanal" and not dias_semana:
        dias_semana = [data_inicio.weekday()]

    if "dia_mes" in dados:
        dia_mes_raw = dados.get("dia_mes")
    elif base_existente:
        dia_mes_raw = base_existente.get("dia_mes")
    else:
        dia_mes_raw = None

    if dia_mes_raw is not None and dia_mes_raw != "":
        if isinstance(dia_mes_raw, bool):
            raise ValueError("dia_mes inválido")
        try:
            dia_mes = int(dia_mes_raw)
        except (TypeError, ValueError):
            raise ValueError("dia_mes deve ser um inteiro entre 1 e 31")
        if not (1 <= dia_mes <= 31):
            raise ValueError("dia_mes deve estar entre 1 e 31")
    elif tipo_recorrencia == "mensal":
        dia_mes = data_inicio.day
    else:
        dia_mes = None

    capacidade_maxima = CAPACIDADE_PADRAO_TURMA

    ativo = dados.get("ativo", base_existente.get("ativo", True) if base_existente else True)
    if not isinstance(ativo, bool):
        raise ValueError("O campo ativo deve ser booleano")

    return {
        "nome": nome,
        "usuario_id": usuario_id,
        "horario_inicio": horario_inicio.strftime("%H:%M"),
        "horario_fim": horario_fim.strftime("%H:%M"),
        "tipo_recorrencia": tipo_recorrencia,
        "dias_semana": dias_semana,
        "dia_mes": dia_mes,
        "data_inicio": data_inicio,
        "data_fim": data_fim,
        "capacidade_maxima": capacidade_maxima,
        "ativo": ativo,
    }


@jwt_required()
def criar_turma_controller():
    dados = request.get_json(silent=True)
    try:
        validados = _validar_payload_turma(dados)
    except ValueError as e:
        return jsonify({"erro": str(e)}), 400

    # Contas dev (ou inativas) não podem ser professoras de turma.
    if not UsuarioModel.usuario_pode_ser_professor(validados["usuario_id"]):
        return jsonify({"erro": MENSAGEM_PROFESSOR_INVALIDO}), 400

    usuario_logado_id = _obter_usuario_logado_id()
    try:
        turma = TurmasModel.criar_turma(
            **validados,
            usuario_logado_id=usuario_logado_id,
        )
        return jsonify(turma), 201
    except ConflitoHorarioTurmaError as e:
        return jsonify({"erro": str(e)}), 409
    except Exception:
        current_app.logger.exception("Erro interno ao criar turma")
        return jsonify({"erro": "Erro interno ao criar turma"}), 500


@jwt_required()
def listar_turmas_controller():
    apenas_ativas = request.args.get("ativo", "").lower() in ("true", "1")
    try:
        turmas = TurmasModel.listar_turmas(apenas_ativas=apenas_ativas)
        return jsonify(turmas), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao listar turmas"}), 500


@jwt_required()
def buscar_turma_por_id_controller(id):
    try:
        turma = TurmasModel.buscar_turma_por_id(id)
        if not turma:
            return jsonify({"erro": "Turma não encontrada"}), 404
        return jsonify(turma), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao buscar turma"}), 500


@jwt_required()
def atualizar_turma_controller(id):
    dados = request.get_json(silent=True)
    try:
        turma_existente = TurmasModel.buscar_turma_por_id(id)
        if not turma_existente:
            return jsonify({"erro": "Turma não encontrada"}), 404

        validados = _validar_payload_turma(dados, base_existente=turma_existente)
    except ValueError as e:
        return jsonify({"erro": str(e)}), 400

    # Só valida quando o professor muda, para não travar turmas já existentes.
    if (
        str(validados["usuario_id"]) != str(turma_existente.get("usuario_id"))
        and not UsuarioModel.usuario_pode_ser_professor(validados["usuario_id"])
    ):
        return jsonify({"erro": MENSAGEM_PROFESSOR_INVALIDO}), 400

    usuario_logado_id = _obter_usuario_logado_id()
    try:
        atualizada = TurmasModel.atualizar_turma(
            turma_id=id,
            **validados,
            usuario_logado_id=usuario_logado_id,
        )
        return jsonify({"mensagem": "Turma atualizada com sucesso", "dados": atualizada}), 200
    except ConflitoHorarioTurmaError as e:
        return jsonify({"erro": str(e)}), 409
    except Exception:
        return jsonify({"erro": "Erro interno ao atualizar turma"}), 500


@jwt_required()
def deletar_turma_controller(id):
    usuario_logado_id = _obter_usuario_logado_id()
    try:
        removidas = TurmasModel.deletar_turma(id, usuario_logado_id=usuario_logado_id)
        if not removidas:
            return jsonify({"erro": "Turma não encontrada"}), 404
        return jsonify({"mensagem": "Turma deletada com sucesso"}), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao deletar turma"}), 500


@jwt_required()
def consultar_agenda_turmas_controller():
    data_param = request.args.get("data") or date.today().isoformat()
    try:
        data_alvo = normalizar_data(data_param, "data", obrigatorio=True)
    except ValueError as e:
        return jsonify({"erro": str(e)}), 400

    try:
        agenda = TurmasAlunoModel.resolver_agenda_por_data(data_alvo)
        return jsonify({
            "data": data_alvo.isoformat(),
            "total_turmas": len(agenda),
            "turmas": agenda,
        }), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao consultar agenda de turmas"}), 500

