
from flask import request, jsonify
from datetime import date
from models.aulas_model import *
from flask_jwt_extended import jwt_required, get_jwt_identity


def campos_data_aula(dados):
    valor = dados.get("data_aula") or dados.get("data")
    try:
        data = date.fromisoformat(valor)
        if data.isoformat() != valor:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError("Data da aula obrigatória no formato AAAA-MM-DD")
    dias = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
    return valor, dias[data.weekday()]

@jwt_required()
def criar_aula_controller():
    dados = request.json

    nome = dados.get("nome")
    usuario_id = dados.get("usuario_id")
    horario_inicio = dados.get("horario_inicio")
    horario_fim = dados.get("horario_fim")
    frequencias = dados.get("frequencias") or dados.get("frequencia")
    try:
        data_aula, dia_semana = campos_data_aula(dados)
    except ValueError as erro:
        return jsonify({"erro": str(erro)}), 400
    usuario_logado_id = int(get_jwt_identity())

    if not nome:
        return jsonify({
            "erro": "Nome obrigatório"
        }), 400

    if not usuario_id:
        return jsonify({
            "erro": "ID do usuário obrigatório"
        }), 400

    if not horario_inicio:
        return jsonify({
            "erro": "Horário de início obrigatório"
        }), 400

    if not horario_fim:
        return jsonify({
            "erro": "Horário de fim obrigatório"
        }), 400

    if not frequencias:
        return jsonify({
            "erro": "Frequência obrigatória"
        }), 400

    if not dia_semana:
        return jsonify({
            "erro": "Dia da semana obrigatório"
        }), 400

    try:
        aula_id = AulasModel.criar_aula(nome, usuario_id, horario_inicio, horario_fim, frequencias, data_aula, dia_semana, usuario_logado_id)
        return jsonify({
            "id": aula_id
        }), 201
    except Exception as e:
        return jsonify({
            "erro": f"Erro ao criar aula: {str(e)}"
        }), 500


def buscar_todas_aulas_controller():
    try:
        aulas = AulasModel.buscar_todas_aulas()

        return jsonify(aulas), 200

    except Exception as e:
        return jsonify({
            "erro": str(e)
        }), 500
        
def buscar_aula_por_id_controller(id):
    try:
        aula = AulasModel.buscar_aula_por_id(id)

        if not aula:
            return jsonify({
                "erro": "Aula não encontrada"
            }), 404

        return jsonify(aula), 200

    except Exception as e:
        return jsonify({
            "erro": str(e)
        }), 500

@jwt_required()
def atualizar_aula_controller(id):
    dados = request.json

    nome = dados.get("nome")
    usuario_id = dados.get("usuario_id")
    horario_inicio = dados.get("horario_inicio")
    horario_fim = dados.get("horario_fim")
    frequencias = dados.get("frequencias") or dados.get("frequencia")
    try:
        data_aula, dia_semana = campos_data_aula(dados)
    except ValueError as erro:
        return jsonify({"erro": str(erro)}), 400
    usuario_logado_id = get_jwt_identity()

    aula_existente = AulasModel.buscar_aula_por_id(id)

    if not aula_existente:
        return jsonify({
            "erro": "Aula não encontrada"
        }), 404

    AulasModel.atualizar_aula(id, nome, usuario_id, horario_inicio, horario_fim, frequencias, data_aula, dia_semana, usuario_logado_id)

    return jsonify({
        "mensagem": "Aula atualizada com sucesso"
    }), 200
    
    
@jwt_required()
def deletar_aula_controller(id):
    try:
        usuario_logado_id = get_jwt_identity()
        if usuario_logado_id and str(usuario_logado_id).isdigit():
            usuario_logado_id = int(usuario_logado_id)
        else:
            usuario_logado_id = None
        AulasModel.deletar_aula(id, usuario_logado_id)
        return jsonify({
            "mensagem": "Aula deletada com sucesso"
        }), 200
    except Exception as e:
        return jsonify({
            "erro": str(e)
        }), 500
