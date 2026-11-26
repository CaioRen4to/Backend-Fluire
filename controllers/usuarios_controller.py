
from flask import request, jsonify, current_app
from flask_jwt_extended import create_access_token, get_jwt_identity
from models.usuario_model import UsuarioModel
from extensions.perfis import (
    PERFIL_ADMIN, PERFIL_DEV, PERFIL_PROFESSOR, PERFIS_ATRIBUIVEIS, PERFIS_GESTAO, perfil_usuario_logado,
)
import bcrypt
from utils.validacao import ErroValidacao, validar_email
from flask_mail import Message
import secrets


SENHA_MINIMA = 8
MENSAGEM_SENHA_CURTA = f"A senha deve ter pelo menos {SENHA_MINIMA} caracteres"
# Mesma resposta exista ou não o e-mail: não revela quem tem conta.
MENSAGEM_RECUPERACAO = "Se o email estiver cadastrado, o código será enviado"
# Hierarquia (Sprint 2): dev cria e altera admins; admin gerencia professores.
MENSAGEM_SO_DEV_ADMIN = "Somente a equipe de desenvolvimento cria ou altera contas de administrador"


def _ler_json():
    """Corpo JSON como dict; corpo ausente, inválido ou que não é objeto vira {}."""
    dados = request.get_json(silent=True)
    return dados if isinstance(dados, dict) else {}


def _texto(dados, campo):
    """Valor do campo só se for texto; outros tipos contam como ausentes."""
    valor = dados.get(campo)
    return valor if isinstance(valor, str) else None


def usuario_logado_pode_alterar(usuario_id):
    identidade = get_jwt_identity()
    return str(identidade).isdigit() and int(identidade) == usuario_id


def _normalizar_perfil(valor):
    return valor.strip().lower() if isinstance(valor, str) else valor


def _validar_campos_novo_usuario(dados):
    """Valida nome, e-mail e senha de uma conta nova. Retorna (nome, email, senha, resposta_de_erro)."""
    nome = (_texto(dados, "nome") or "").strip()
    email = (_texto(dados, "email") or "").strip()
    senha = _texto(dados, "senha") or ""

    if not nome:
        return None, None, None, (jsonify({"erro": "Nome obrigatório"}), 400)
    if not email:
        return None, None, None, (jsonify({"erro": "Email obrigatório"}), 400)
    if not senha:
        return None, None, None, (jsonify({"erro": "Senha obrigatória"}), 400)
    if len(senha) < SENHA_MINIMA:
        return None, None, None, (jsonify({"erro": MENSAGEM_SENHA_CURTA}), 400)

    try:
        email = validar_email(email)
    except ErroValidacao as e:
        return None, None, None, (jsonify(e.corpo()), 400)
    if not email:
        return None, None, None, (jsonify({"erro": "Email obrigatório", "campo": "email"}), 400)

    return nome, email, senha, None


def criar_professor_controller():
    # Cadastro dedicado de professor: cria exclusivamente perfil = 'professor'.
    dados = _ler_json()
    if "perfil" in dados and _normalizar_perfil(dados.get("perfil")) not in (None, "", PERFIL_PROFESSOR):
        return jsonify({
            "erro": "O formulário de cadastro de professor cria apenas contas com perfil professor"
        }), 400

    nome, email, senha, erro_resp = _validar_campos_novo_usuario(dados)
    if erro_resp:
        return erro_resp

    usuario_existente = UsuarioModel.buscar_usuario_email(email)
    if usuario_existente:
        return jsonify({"erro": "Email já cadastrado"}), 400

    senha_hash = bcrypt.hashpw(senha.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    try:
        usuario_id = UsuarioModel.criar_usuario(nome, email, senha_hash, PERFIL_PROFESSOR)
        return jsonify({
            "mensagem": "Professor cadastrado com sucesso",
            "id": usuario_id,
            "perfil": PERFIL_PROFESSOR,
            "usuario": {
                "id": usuario_id,
                "nome": nome,
                "email": email,
                "perfil": PERFIL_PROFESSOR,
            },
        }), 201
    except Exception:
        current_app.logger.exception("Erro ao cadastrar professor")
        return jsonify({"erro": "Não foi possível cadastrar o professor."}), 500


def criar_usuario_controller():
    # Rota protegida por @perfil_requerido(admin, dev).
    dados = _ler_json()
    perfil = _normalizar_perfil(dados.get("perfil")) or PERFIL_PROFESSOR

    if perfil == PERFIL_DEV:
        return jsonify({
            "erro": "Contas dev não podem ser criadas pela interface do Fluire"
        }), 403

    if perfil not in PERFIS_ATRIBUIVEIS:
        return jsonify({
            "erro": "Perfil inválido. Use admin ou professor"
        }), 400

    if perfil == PERFIL_ADMIN and perfil_usuario_logado() != PERFIL_DEV:
        return jsonify({"erro": MENSAGEM_SO_DEV_ADMIN}), 403

    nome, email, senha, erro_resp = _validar_campos_novo_usuario(dados)
    if erro_resp:
        return erro_resp

    usuario_existente = UsuarioModel.buscar_usuario_email(email)
    if usuario_existente:
        return jsonify({
            "erro": "Email já cadastrado"
        }), 400

    senha_hash = bcrypt.hashpw(senha.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

    try:
        usuario_id = UsuarioModel.criar_usuario(nome, email, senha_hash, perfil)
        return jsonify({
            "mensagem": "Usuário criado com sucesso",
            "id": usuario_id,
            "perfil": perfil
        }), 201

    except Exception:
        current_app.logger.exception("Erro ao criar usuário")
        return jsonify({"erro": "Não foi possível criar o usuário."}), 500


def buscar_usuario_nome_controller(nome):
    try:
        usuario = UsuarioModel.buscar_usuario_nome(nome)

        if not usuario:
            return jsonify({
                "erro": "Usuário não encontrado"
            }), 404

        return jsonify(usuario), 200

    except Exception:
        current_app.logger.exception("Não foi possível buscar o usuário")
        return jsonify({"erro": "Não foi possível buscar o usuário."}), 500


def buscar_todos_usuarios_controller():
    incluir_inativos = request.args.get("incluir_inativos", "0") in ("1", "true", "True")
    incluir_dev_param = request.args.get("incluir_dev", "0") in ("1", "true", "True")
    incluir_dev = incluir_dev_param and (perfil_usuario_logado() in PERFIS_GESTAO)
    usuario = UsuarioModel.buscar_todos_usuarios(incluir_inativos=incluir_inativos, incluir_dev=incluir_dev)
    return jsonify(usuario), 200


def usuario_logado_controller():
    identidade = get_jwt_identity()
    if not str(identidade).isdigit():
        return jsonify({"erro": "Identidade inválida no token"}), 401

    usuario = UsuarioModel.buscar_usuario_id(int(identidade))
    if not usuario or usuario.get("ativo") is False:
        return jsonify({"erro": "Usuário não encontrado ou desativado"}), 401

    return jsonify({
        "id": usuario["id"],
        "nome": usuario["nome"],
        "email": usuario["email"],
        "perfil": usuario["perfil"]
    }), 200


def alterar_perfil_usuario_controller(id):
    # Rota protegida por @perfil_requerido(admin, dev).
    dados = request.get_json(silent=True) or {}
    perfil = _normalizar_perfil(dados.get("perfil"))

    if perfil == PERFIL_DEV:
        return jsonify({"erro": "O perfil dev não pode ser atribuído pela interface do Fluire"}), 403

    if perfil not in PERFIS_ATRIBUIVEIS:
        return jsonify({"erro": "Perfil inválido. Use admin ou professor"}), 400

    if usuario_logado_pode_alterar(id):
        return jsonify({"erro": "Você não pode alterar o seu próprio perfil"}), 403

    alvo = UsuarioModel.buscar_usuario_id(id)
    if not alvo:
        return jsonify({"erro": "Usuário não encontrado"}), 404

    if alvo.get("perfil") == PERFIL_DEV:
        return jsonify({"erro": "Contas dev não podem ter o perfil alterado"}), 403

    if PERFIL_ADMIN in (perfil, alvo.get("perfil")) and perfil_usuario_logado() != PERFIL_DEV:
        return jsonify({"erro": MENSAGEM_SO_DEV_ADMIN}), 403

    try:
        if not UsuarioModel.alterar_perfil(id, perfil):
            return jsonify({"erro": "Usuário não encontrado"}), 404
        return jsonify({
            "mensagem": "Perfil atualizado com sucesso",
            "usuario": {"id": id, "perfil": perfil}
        }), 200
    except Exception:
        current_app.logger.exception("Erro ao alterar perfil do usuário")
        return jsonify({"erro": "Não foi possível alterar o perfil"}), 500


def alterar_ativo_usuario_controller(id):
    # Rota protegida por @perfil_requerido(admin, dev). Admin gerencia professores; dev também gerencia admins.
    ativo = _ler_json().get("ativo")
    if not isinstance(ativo, bool):
        return jsonify({"erro": "Informe ativo como true ou false"}), 400

    if usuario_logado_pode_alterar(id):
        return jsonify({"erro": "Você não pode alterar o acesso da sua própria conta"}), 403

    alvo = UsuarioModel.buscar_usuario_id(id)
    if not alvo:
        return jsonify({"erro": "Usuário não encontrado"}), 404

    if alvo.get("perfil") == PERFIL_DEV:
        return jsonify({"erro": "Contas dev não podem ter o acesso alterado"}), 403

    if alvo.get("perfil") == PERFIL_ADMIN and perfil_usuario_logado() != PERFIL_DEV:
        return jsonify({"erro": MENSAGEM_SO_DEV_ADMIN}), 403

    try:
        if not UsuarioModel.alterar_ativo(id, ativo):
            return jsonify({"erro": "Usuário não encontrado"}), 404
        return jsonify({
            "mensagem": "Acesso do usuário ativado" if ativo else "Acesso do usuário desativado",
            "usuario": {"id": id, "ativo": ativo}
        }), 200
    except Exception:
        current_app.logger.exception("Erro ao alterar o acesso do usuário")
        return jsonify({"erro": "Não foi possível alterar o acesso do usuário"}), 500


def atualizar_usuario_controller(id):
    if not usuario_logado_pode_alterar(id):
        return jsonify({"erro": "Você não pode alterar outro usuário"}), 403

    dados = request.get_json(silent=True) or {}

    # Nenhum usuário pode alterar ou elevar o próprio perfil por uma requisição de atualização comum.
    if "perfil" in dados or "tipo_usuario" in dados:
        return jsonify({"erro": "Não é permitido alterar o próprio perfil em uma requisição de atualização"}), 403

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
        email = validar_email(email)
    except ErroValidacao as e:
        return jsonify(e.corpo()), 400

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
        current_app.logger.exception("Erro ao atualizar usuário")
        return jsonify({"erro": "Não foi possível atualizar o usuário."}), 500


def deletar_usuario_controller(id):
    alvo = UsuarioModel.buscar_usuario_id(id)
    if alvo and alvo.get("perfil") == PERFIL_DEV:
        return jsonify({"erro": "Contas dev não podem ser excluídas pela interface"}), 403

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
    except Exception:
        current_app.logger.exception("Não foi possível desativar o usuário")
        return jsonify({"erro": "Não foi possível desativar o usuário."}), 500


def login_usuario_controller():
    try:
        dados = _ler_json()

        email = _texto(dados, "email")
        senha = _texto(dados, "senha")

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

        # O perfil no token é só informativo: a autorização sempre relê o perfil no banco.
        token = create_access_token(identity=str(usuario["id"]), additional_claims={"perfil": usuario.get("perfil")})

        return jsonify({
            "mensagem": "Login realizado com sucesso",
            "token": token,
            "usuario": {
                "id": usuario["id"],
                "nome": usuario["nome"],
                "email": usuario["email"],
                "perfil": usuario["perfil"]
            }
        }), 200

    except Exception:
        current_app.logger.exception("Não foi possível realizar o login")
        return jsonify({"erro": "Não foi possível realizar o login."}), 500


def recuperar_senha_controller():
    dados = _ler_json()
    email = _texto(dados, "email")

    if not email:
        return jsonify({
            "erro": "Email é obrigatório"
        }), 400

    try:
        usuario = UsuarioModel.buscar_usuario_email(email)
    except Exception:
        # Falha antes de saber se o e-mail existe: não revela nada sobre a conta.
        current_app.logger.exception("Erro ao buscar usuário na recuperação de senha")
        return jsonify({
            "erro": "Não foi possível enviar o código"
        }), 500

    if usuario and usuario.get("ativo") is not False:
        try:
            codigo_recuperacao = str(secrets.randbelow(900000) + 100000)

            if not UsuarioModel.salvar_codigo_recuperacao(email, codigo_recuperacao):
                raise RuntimeError("código de recuperação não foi gravado")

            msg = Message("Código de Recuperação de Senha", recipients=[email])

            msg.body = f"Olá {usuario['nome']},\n\nSeu código de recuperação de senha é: {codigo_recuperacao}\n\nEste código expira em 5 minutos.\n\nSe você não solicitou a recuperação de senha, ignore este email."

            current_app.extensions['mail'].send(msg)
        except Exception:
            # A falha fica só no log: responder diferente revelaria que a conta existe.
            current_app.logger.exception("Erro ao enviar código de recuperação de senha")

    return jsonify({
        "mensagem": MENSAGEM_RECUPERACAO
    }), 200


def validar_codigo_alterar_senha_controller():
    try:
        dados = _ler_json()
        email = _texto(dados, "email")
        codigo = dados.get("codigo")
        nova_senha = _texto(dados, "nova_senha")

        if not email or not codigo or not nova_senha:
            return jsonify({
                "erro": "Email, código e nova senha são obrigatórios"
            }), 400

        if len(nova_senha) < SENHA_MINIMA:
            return jsonify({"erro": MENSAGEM_SENHA_CURTA}), 400

        usuario = UsuarioModel.validar_codigo_recuperacao(email, str(codigo))

        if not usuario:
            return jsonify({
                "erro": "Código inválido ou expirado"
            }), 400

        if UsuarioModel.senha_igual_atual(usuario["id"], nova_senha):
            return jsonify({
                "erro": "A nova senha não pode ser igual à senha atual"
            }), 400

        senha_hash = bcrypt.hashpw(nova_senha.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

        sucesso = UsuarioModel.alterar_senha(
            usuario["id"],
            senha_hash,
            usuario["recuperacao_id"]
        )

        if sucesso:
            return jsonify({
                "mensagem": "Senha alterada com sucesso"
            }), 200
        else:
            return jsonify({
                "erro": "Código inválido ou expirado"
            }), 400

    except Exception:
        current_app.logger.exception("Erro ao alterar senha")
        return jsonify({
            "erro": "Não foi possível alterar a senha"
        }), 500
