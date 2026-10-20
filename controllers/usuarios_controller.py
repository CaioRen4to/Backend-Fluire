from flask import request, jsonify, current_app
from flask_jwt_extended import create_access_token, get_jwt_identity
from models.usuario_model import UsuarioModel
import bcrypt
from flask_mail import Message
import secrets


def usuario_logado_pode_alterar(usuario_id):
    identidade = get_jwt_identity()
    return str(identidade).isdigit() and int(identidade) == usuario_id

# Validado no postman
def criar_usuario_controller():
    dados = request.json
    nome = dados.get("nome")
    email = dados.get("email")
    senha = dados.get("senha")

    # validações
    if not nome:
        return jsonify({
            "erro": "Nome obrigatório"
        }), 400

    if not email:
        return jsonify({
            "erro": "Email obrigatório"
        }), 400

    if not senha:
        return jsonify({
            "erro": "Senha obrigatória"
        }), 400

    # Verificar se email já existe
    usuario_existente = UsuarioModel.buscar_usuario_email(email)
    if usuario_existente:
        return jsonify({
            "erro": "Email já cadastrado"
        }), 400

    senha_hash = bcrypt.hashpw(senha.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

    try:
        usuario_id = UsuarioModel.criar_usuario(nome, email, senha_hash)
        return jsonify({
            "mensagem": "Usuário criado com sucesso",
            "id": usuario_id
        }), 201

    except Exception as e:
        return jsonify({
            "erro": f"Erro ao criar usuário: {str(e)}"
        }), 500

# Validado no postman
def buscar_usuario_nome_controller(nome):
    try:
        usuario = UsuarioModel.buscar_usuario_nome(nome)

        if not usuario:
            return jsonify({
                "erro": "Usuário não encontrado"
            }), 404

        return jsonify(usuario), 200

    except Exception as e:
        return jsonify({
            "erro": str(e)
        }), 500

# Validado no postman
def buscar_todos_usuarios_controller():
    incluir_inativos = request.args.get("incluir_inativos", "0") in ("1", "true", "True")
    usuario = UsuarioModel.buscar_todos_usuarios(incluir_inativos=incluir_inativos)
    return jsonify(usuario), 200


# Validado no postman
def atualizar_usuario_controller(id):
    if not usuario_logado_pode_alterar(id):
        return jsonify({"erro": "Você não pode alterar outro usuário"}), 403

    dados = request.get_json(silent=True) or {}

    nome = (dados.get("nome") or "").strip() if isinstance(dados.get("nome"), str) else dados.get("nome")
    email = (dados.get("email") or "").strip() if isinstance(dados.get("email"), str) else dados.get("email")

    if not nome:
        return jsonify({
            "erro": "Nome obrigatório"
        }), 400

    if not email:
        return jsonify({
            "erro": "Email obrigatório"
        }), 400

    try:
        sucesso = UsuarioModel.atualizar_usuario(id, nome, email, None)
        if sucesso:
            return jsonify({
                "mensagem": "Usuário atualizado com sucesso",
                "usuario": {
                    "id": id,
                    "nome": nome,
                    "email": email
                }
            }), 200
        else:
            return jsonify({
                "erro": "Usuário não encontrado"
            }), 404
    except Exception as e:
        erro_str = str(e)
        if any(termo in erro_str.lower() for termo in ("duplicate key", "unique constraint", "usuarios_email", "already exists")):
            return jsonify({
                "erro": "Email já cadastrado"
            }), 409
        return jsonify({
            "erro": erro_str
        }), 400

# Validado no postman
def deletar_usuario_controller(id):
    if not usuario_logado_pode_alterar(id):
        return jsonify({"erro": "Você não pode excluir outro usuário"}), 403

    try:
        sucesso = UsuarioModel.deletar_usuario(id)
        if sucesso:
            return jsonify({
                "mensagem": "Usuário desativado com sucesso"
            }), 200
        else:
            return jsonify({
                "erro": "Usuário não encontrado"
            }), 404
    except Exception as e:
        return jsonify({
            "erro": str(e)
        }), 400
        
# Validado no postman
def login_usuario_controller():
    try:
        dados = request.json

        email = dados.get("email")
        senha = dados.get("senha")

        if not email:
            return jsonify({
                "erro": "Email é obrigatório"
            }), 400

        if not senha:
            return jsonify({
                "erro": "Senha é obrigatória"
            }), 400

        usuario = UsuarioModel.login_usuario(email, senha)

        if not usuario:
            return jsonify({
                "erro": "Email ou senha inválidos"
            }), 401

        if usuario.get("inativo"):
            return jsonify({
                "erro": "Este usuário foi desativado. Entre em contato com a administração."
            }), 403

        token = create_access_token(identity=str(usuario["id"])) 

        return jsonify({
            "mensagem": "Login realizado com sucesso",
            "token": token,
            "usuario": {
                "id": usuario["id"],
                "nome": usuario["nome"],
                "email": usuario["email"]
            }
        }), 200

    except Exception as e:
        return jsonify({
            "erro": str(e)
        }), 500


#recuperar senha
def recuperar_senha_controller():
    try:
        dados = request.json
        email = dados.get("email")

        if not email:
            return jsonify({
                "erro": "Email é obrigatório"
            }), 400

        usuario = UsuarioModel.buscar_usuario_email(email)

        if not usuario or usuario.get("ativo") is False:
            return jsonify({
                "mensagem": "Se o email estiver cadastrado, o código será enviado"
            }), 200

        codigo_recuperacao = str(secrets.randbelow(900000) + 100000)
        
        # Salvar codigo no banco de dados
        UsuarioModel.salvar_codigo_recuperacao(email, codigo_recuperacao)
        
        # Enviar email com codigo de recuperação
        msg = Message("Código de Recuperação de Senha", recipients=[email])
           
        msg.body = f"Olá {usuario['nome']},\n\nSeu código de recuperação de senha é: {codigo_recuperacao}\n\nEste código expira em 15 minutos.\n\nSe você não solicitou a recuperação de senha, ignore este email."
        
        current_app.extensions['mail'].send(msg)
        
        return jsonify({
            "mensagem": "Código de recuperação enviado para o email"
        }), 200
        
    except Exception:
        current_app.logger.exception("Erro ao recuperar senha")
        return jsonify({"erro": "Não foi possível enviar o código"}), 500

def validar_codigo_alterar_senha_controller():
    try:
        dados = request.json
        email = dados.get("email")
        codigo = dados.get("codigo")
        nova_senha = dados.get("nova_senha")

        if not email or not codigo or not nova_senha:
            return jsonify({
                "erro": "Email, código e nova senha são obrigatórios"
            }), 400

        usuario = UsuarioModel.validar_codigo_recuperacao(email, codigo)

        if not usuario:
            return jsonify({
                "erro": "Código inválido ou expirado"
            }), 400

        senha_hash = bcrypt.hashpw(nova_senha.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        sucesso = UsuarioModel.alterar_senha(usuario["id"], senha_hash)

        if sucesso:
            return jsonify({
                "mensagem": "Senha alterada com sucesso"
            }), 200
        else:
            return jsonify({
                "erro": "Erro ao alterar senha"
            }), 500

    except Exception:
        current_app.logger.exception("Erro ao alterar senha")
        return jsonify({"erro": "Não foi possível alterar a senha"}), 500
