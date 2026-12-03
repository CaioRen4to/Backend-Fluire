from datetime import date
# pyrefly: ignore[missing-import]
from flask import request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from models.turmas_model import normalizar_data, normalizar_dias_semana
from models.turmas_aluno_model import (
    TurmasAlunoModel,
    TIPOS_RECORRENCIA_ALUNO,
    CapacidadeTurmaExcedidaError,
    MatriculaDuplicadaTurmaError,
)


def _obter_usuario_logado_id():
    identidade = get_jwt_identity()
    if identidade is not None and str(identidade).isdigit():
        return int(identidade)
    return None


def _validar_payload_vinculo(dados, exigir_ids=True, base_existente=None):
    if not isinstance(dados, dict):
        raise ValueError("Corpo da requisição JSON inválido")

    turma_id = dados.get("turma_id", base_existente.get("turma_id") if base_existente else None)
    aluno_id = dados.get("aluno_id", base_existente.get("aluno_id") if base_existente else None)

    if exigir_ids:
        if isinstance(turma_id, bool) or not turma_id:
            raise ValueError("Turma obrigatória")
        if isinstance(aluno_id, bool) or not aluno_id:
            raise ValueError("Aluno obrigatório")
        try:
            turma_id = int(turma_id)
            aluno_id = int(aluno_id)
        except (TypeError, ValueError):
            raise ValueError("turma_id e aluno_id devem ser números inteiros")

    tipo_recorrencia = (
        dados.get("tipo_recorrencia")
        or dados.get("frequencia")
        or (base_existente.get("tipo_recorrencia") if base_existente else "semanal")
    )
    tipo_recorrencia = str(tipo_recorrencia).strip().lower()
    if tipo_recorrencia not in TIPOS_RECORRENCIA_ALUNO:
        raise ValueError(
            f"tipo_recorrencia inválido. Valores permitidos: {', '.join(TIPOS_RECORRENCIA_ALUNO)}"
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
    else:
        dia_mes = None

    ativo = dados.get("ativo", base_existente.get("ativo", True) if base_existente else True)
    if not isinstance(ativo, bool):
        raise ValueError("O campo ativo deve ser booleano")

    return {
        "turma_id": turma_id,
        "aluno_id": aluno_id,
        "tipo_recorrencia": tipo_recorrencia,
        "dias_semana": dias_semana,
        "dia_mes": dia_mes,
        "data_inicio": data_inicio,
        "data_fim": data_fim,
        "ativo": ativo,
    }


@jwt_required()
def associar_aluno_a_turma_controller():
    dados = request.get_json(silent=True)
    try:
        validados = _validar_payload_vinculo(dados, exigir_ids=True)
    except ValueError as e:
        return jsonify({"erro": str(e)}), 400

    usuario_logado_id = _obter_usuario_logado_id()
    try:
        vinculo = TurmasAlunoModel.associar_aluno_a_turma(
            **validados,
            usuario_logado_id=usuario_logado_id,
        )
        return jsonify({
            "mensagem": "Aluno associado à turma com sucesso",
            "id": vinculo["id"],
            "dados": vinculo,
        }), 201
    except LookupError as e:
        return jsonify({"erro": str(e)}), 404
    except (CapacidadeTurmaExcedidaError, MatriculaDuplicadaTurmaError) as e:
        return jsonify({"erro": str(e)}), 409
    except Exception:
        return jsonify({"erro": "Erro interno ao associar aluno à turma"}), 500


@jwt_required()
def atualizar_turma_aluno_controller(id):
    dados = request.get_json(silent=True)
    try:
        existente = TurmasAlunoModel.buscar_turma_aluno_por_id(id)
        if not existente:
            return jsonify({"erro": "Associação não encontrada"}), 404

        validados = _validar_payload_vinculo(dados, exigir_ids=False, base_existente=existente)
    except ValueError as e:
        return jsonify({"erro": str(e)}), 400

    usuario_logado_id = _obter_usuario_logado_id()
    try:
        atualizado = TurmasAlunoModel.atualizar_vinculo_turma_aluno(
            vinculo_id=id,
            tipo_recorrencia=validados["tipo_recorrencia"],
            dias_semana=validados["dias_semana"],
            dia_mes=validados["dia_mes"],
            data_inicio=validados["data_inicio"],
            data_fim=validados["data_fim"],
            ativo=validados["ativo"],
            usuario_logado_id=usuario_logado_id,
        )
        return jsonify({
            "mensagem": "Associação atualizada com sucesso",
            "dados": atualizado,
        }), 200
    except (CapacidadeTurmaExcedidaError, MatriculaDuplicadaTurmaError) as e:
        return jsonify({"erro": str(e)}), 409
    except Exception:
        return jsonify({"erro": "Erro interno ao atualizar associação"}), 500


@jwt_required()
def remover_aluno_da_turma_controller(id=None):
    try:
        if id is not None:
            linhas = TurmasAlunoModel.remover_aluno_da_turma(vinculo_id=id)
        else:
            dados = request.get_json(silent=True) or {}
            turma_id = dados.get("turma_id")
            aluno_id = dados.get("aluno_id")
            if not turma_id:
                return jsonify({"erro": "Turma obrigatória"}), 400
            if not aluno_id:
                return jsonify({"erro": "Aluno obrigatório"}), 400
            linhas = TurmasAlunoModel.remover_aluno_da_turma(turma_id=turma_id, aluno_id=aluno_id)

        if linhas == 0:
            return jsonify({"erro": "Relacionamento não encontrado"}), 404

        return jsonify({"mensagem": "Aluno removido da turma com sucesso"}), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao remover aluno da turma"}), 500


@jwt_required()
def listar_turmas_aluno_controller():
    opcoes = {"true": True, "false": False, "todos": None}
    ativo = request.args.get("ativo", "true").strip().lower()
    if request.args.get("todos", "").strip().lower() == "true":
        ativo = "todos"
    if ativo not in opcoes:
        return jsonify({"erro": "'ativo' deve ser true, false ou todos."}), 400
    try:
        vinculos = TurmasAlunoModel.listar_turmas_aluno(ativo=opcoes[ativo])
        return jsonify({
            "mensagem": "Associações listadas com sucesso" if vinculos else "Nenhuma associação encontrada",
            "total": len(vinculos),
            "dados": vinculos,
        }), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao listar associações"}), 500


@jwt_required()
def buscar_turma_aluno_por_id_controller(id):
    try:
        vinculo = TurmasAlunoModel.buscar_turma_aluno_por_id(id)
        if not vinculo:
            return jsonify({"erro": "Associação não encontrada"}), 404
        return jsonify({
            "mensagem": "Associação encontrada com sucesso",
            "dados": vinculo,
        }), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao buscar associação"}), 500


@jwt_required()
def obter_alunos_por_turma_controller(turma_id):
    try:
        alunos = TurmasAlunoModel.obter_alunos_por_turma(turma_id)
        return jsonify({
            "mensagem": "Alunos da turma listados com sucesso" if alunos else "Nenhum aluno associado a esta turma",
            "total": len(alunos),
            "dados": alunos,
        }), 200
    except LookupError as e:
        return jsonify({"erro": str(e)}), 404
    except Exception:
        return jsonify({"erro": "Erro interno ao listar alunos da turma"}), 500


@jwt_required()
def obter_turmas_por_aluno_controller(aluno_id):
    try:
        turmas = TurmasAlunoModel.obter_turmas_por_aluno(aluno_id)
        return jsonify({
            "mensagem": "Turmas do aluno listadas com sucesso" if turmas else "Este aluno não está associado a nenhuma turma",
            "total": len(turmas),
            "dados": turmas,
        }), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao listar turmas do aluno"}), 500
