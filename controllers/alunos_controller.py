from flask import request, jsonify, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from models.alunos_model import *
from models.financeiro_model import ContratoSobreposto, RecursoNaoEncontrado
from services.financeiro_service import FinanceiroService, ajustar_inicio_ciclo
from extensions.perfis import PERFIS_GESTAO, perfil_usuario_logado
from utils.validacao import ErroValidacao, validar_email, validar_nome, validar_telefone


def _validar_dados_aluno(dados):
    return (
        validar_nome(dados.get("nome")),
        validar_telefone(dados.get("telefone")),
        validar_email(dados.get("email")),
    )

@jwt_required()
def criar_aluno_controller():
    dados = request.get_json(silent=True)
    dados = dados if isinstance(dados, dict) else {}
    usuario_logado_id = get_jwt_identity()

    try:
        nome, telefone, email = _validar_dados_aluno(dados)
    except ErroValidacao as e:
        return jsonify(e.corpo()), 400

    # Sprint 3: bloco opcional "plano" cria aluno + vínculo + mensalidades numa só transação.
    if dados.get("plano") is not None:
        return _criar_aluno_com_plano(nome, telefone, email, usuario_logado_id, dados["plano"])

    try:
        aluno_id = AlunosModel.criar_aluno(nome, telefone, email, usuario_logado_id)
        return jsonify({"mensagem": "Aluno criado com sucesso", "id": aluno_id}), 201
    except Exception:
        current_app.logger.exception("Erro ao criar aluno")
        return jsonify({"erro": "Não foi possível criar o aluno."}), 500


def _criar_aluno_com_plano(nome, telefone, email, usuario_logado_id, plano):
    if perfil_usuario_logado() not in PERFIS_GESTAO:
        return jsonify({"erro": "Somente administradores vinculam plano ao aluno"}), 403

    try:
        plano_id, inicio_em, dia_vencimento = FinanceiroService.validar_contrato(plano)
    except ValueError as e:
        return jsonify({"erro": str(e), "campo": "plano"}), 400

    inicio_em, inicio_ajustado = ajustar_inicio_ciclo(inicio_em, dia_vencimento)

    try:
        aluno_id, contrato = AlunosModel.criar_aluno_com_plano(
            nome, telefone, email, usuario_logado_id, plano_id, inicio_em, dia_vencimento
        )
    except RecursoNaoEncontrado as e:
        return jsonify({"erro": str(e)}), 404
    except ContratoSobreposto as e:
        return jsonify({"erro": str(e)}), 409
    except Exception:
        current_app.logger.exception("Erro ao criar aluno com plano")
        return jsonify({"erro": "Não foi possível criar o aluno com o plano. Nada foi gravado."}), 500

    contrato = {**contrato, "inicio_em": inicio_em.isoformat(), "inicio_ajustado": inicio_ajustado}
    return jsonify({"mensagem": "Aluno criado com plano", "id": aluno_id, "plano": contrato}), 201


def buscar_todos_alunos_controller():
    alunos = AlunosModel.buscar_todos_alunos()
    return jsonify(alunos), 200


def buscar_aluno_por_id_controller(id):
    aluno = AlunosModel.buscar_aluno_por_id(id)
    if not aluno:
        return jsonify({"erro": "Aluno não encontrado"}), 404
    return jsonify(aluno), 200


@jwt_required()
def atualizar_aluno_controller(id):
    dados = request.json or {}
    usuario_logado_id = get_jwt_identity()

    try:
        nome, telefone, email = _validar_dados_aluno(dados)
    except ErroValidacao as e:
        return jsonify(e.corpo()), 400
    aluno_existente = AlunosModel.buscar_aluno_por_id(id)
    if not aluno_existente:
        return jsonify({"erro": "Aluno não encontrado"}), 404

    try:
        sucesso = AlunosModel.atualizar_aluno(id, nome, telefone, email, usuario_logado_id)
        if sucesso:
            return jsonify({"mensagem": "Aluno atualizado com sucesso"}), 200
        return jsonify({"erro": "Aluno não encontrado"}), 404
    except Exception:
        current_app.logger.exception("Erro ao atualizar aluno")
        return jsonify({"erro": "Não foi possível atualizar o aluno."}), 500


@jwt_required()
def deletar_aluno_controller(id):
    usuario_logado_id = get_jwt_identity()
    if usuario_logado_id and str(usuario_logado_id).isdigit():
        usuario_logado_id = int(usuario_logado_id)
    else:
        usuario_logado_id = None

    aluno_existente = AlunosModel.buscar_aluno_por_id(id)
    if not aluno_existente:
        return jsonify({"erro": "Aluno não encontrado"}), 404

    try:
        sucesso = AlunosModel.deletar_aluno(id, usuario_logado_id)
        if sucesso:
            return jsonify({"mensagem": "Aluno deletado com sucesso"}), 200
        return jsonify({"erro": "Aluno não encontrado"}), 404
    except Exception:
        current_app.logger.exception("Erro ao excluir aluno")
        return jsonify({"erro": "Não foi possível excluir o aluno."}), 500


def buscar_aluno_por_nome_controller(nome):
    alunos = AlunosModel.buscar_alunos_por_nome(nome)
    if not alunos:
        return jsonify({"erro": "Nenhum aluno encontrado com esse nome"}), 404
    return jsonify(alunos), 200
