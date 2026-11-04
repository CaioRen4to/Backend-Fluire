# pyrefly: ignore[missing-import]
from flask import Blueprint
from flask_jwt_extended import jwt_required
from controllers.avaliacoes_controller import (
    listar_avaliacoes_aluno_controller,
    buscar_avaliacao_por_id_controller,
    criar_avaliacao_controller,
    atualizar_avaliacao_controller,
    obter_imagem_avaliacao_controller,
    deletar_avaliacao_controller,
)

avaliacoes_bp = Blueprint("avaliacoes_bp", __name__)


@avaliacoes_bp.route("/alunos/<int:aluno_id>/avaliacoes", methods=["GET"])
@jwt_required()
def listar_avaliacoes_aluno(aluno_id: int):
    return listar_avaliacoes_aluno_controller(aluno_id)


@avaliacoes_bp.route("/alunos/<int:aluno_id>/avaliacoes", methods=["POST"])
@jwt_required()
def criar_avaliacao_aluno(aluno_id: int):
    return criar_avaliacao_controller(aluno_id)


@avaliacoes_bp.route("/avaliacoes/<int:avaliacao_id>", methods=["GET"])
@jwt_required()
def buscar_avaliacao_por_id(avaliacao_id: int):
    return buscar_avaliacao_por_id_controller(avaliacao_id)


@avaliacoes_bp.route("/avaliacoes/<int:avaliacao_id>", methods=["PUT"])
@jwt_required()
def atualizar_avaliacao(avaliacao_id: int):
    return atualizar_avaliacao_controller(avaliacao_id)


@avaliacoes_bp.route("/avaliacoes/<int:avaliacao_id>/imagem/<string:tipo>", methods=["GET"])
@jwt_required()
def obter_imagem_avaliacao(avaliacao_id: int, tipo: str):
    return obter_imagem_avaliacao_controller(avaliacao_id, tipo)


@avaliacoes_bp.route("/avaliacoes/<int:avaliacao_id>", methods=["DELETE"])
@jwt_required()
def deletar_avaliacao(avaliacao_id: int):
    return deletar_avaliacao_controller(avaliacao_id)
