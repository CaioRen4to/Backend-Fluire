from flask import Blueprint
from flask_jwt_extended import jwt_required

from controllers.frequencias_controller import (
    listar_frequencias_controller,
    buscar_frequencias_turma_controller,
    registrar_frequencias_controller,
    atualizar_frequencias_controller,
    deletar_frequencias_controller,
)

frequencias_bp = Blueprint('frequencias', __name__)


@frequencias_bp.route('/frequencias', methods=['GET'])
@jwt_required()
def listar_frequencias():
    return listar_frequencias_controller()


@frequencias_bp.route('/frequencias/turmas/<int:turma_id>', methods=['GET'])
@jwt_required()
def buscar_frequencias_turma(turma_id):
    return buscar_frequencias_turma_controller(turma_id)


@frequencias_bp.route('/frequencias', methods=['POST'])
@jwt_required()
def registrar_frequencias():
    return registrar_frequencias_controller()


@frequencias_bp.route('/frequencias/<int:id>', methods=['PUT'])
@jwt_required()
def atualizar_frequencias(id):
    return atualizar_frequencias_controller(id)


@frequencias_bp.route('/frequencias/<int:id>', methods=['DELETE'])
@jwt_required()
def deletar_frequencias(id):
    return deletar_frequencias_controller(id)
