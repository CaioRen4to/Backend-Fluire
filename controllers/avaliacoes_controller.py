from datetime import date, datetime
# pyrefly: ignore[missing-import]
from flask import request, jsonify
from flask_jwt_extended import get_jwt_identity
from models.alunos_model import AlunosModel
from models.avaliacoes_model import AvaliacoesModel, normalizar_historico_clinico
from services.appscript_drive_service import AppsScriptDriveService, AppsScriptDriveError


def _obter_usuario_logado_id() -> int | None:
    identidade = get_jwt_identity()
    if identidade is not None and str(identidade).isdigit():
        return int(identidade)
    return None


def _validar_data_iso(valor, nome_campo: str, obrigatorio: bool = False) -> str | None:
    if valor is None or str(valor).strip() == "":
        if obrigatorio:
            raise ValueError(f"{nome_campo} é obrigatório")
        return None
    texto = str(valor).strip()[:10]
    try:
        datetime.strptime(texto, "%Y-%m-%d")
        return texto
    except ValueError:
        raise ValueError(f"{nome_campo} deve estar no formato YYYY-MM-DD")


def _validar_inteiro_faixa(
    valor, nome_campo: str, minimo: int, maximo: int
) -> int | None:
    if valor is None or str(valor).strip() == "":
        return None
    if isinstance(valor, bool):
        raise ValueError(f"{nome_campo} inválido")
    try:
        inteiro = int(valor)
    except (TypeError, ValueError):
        raise ValueError(f"{nome_campo} deve ser um número inteiro")
    if not (minimo <= inteiro <= maximo):
        raise ValueError(f"{nome_campo} deve estar entre {minimo} e {maximo}")
    return inteiro


def _normalizar_payload_avaliacao(
    dados: dict, aluno: dict, base_existente: dict | None = None
) -> dict:
    if not isinstance(dados, dict):
        raise ValueError("Corpo da requisição JSON inválido")

    base = base_existente or {}

    def _obter_texto(chave: str, limite: int | None = None) -> str | None:
        if chave in dados:
            bruto = dados.get(chave)
        else:
            bruto = base.get(chave)
        if bruto is None:
            return None
        limpo = str(bruto).strip()
        if not limpo:
            return None
        if limite and len(limpo) > limite:
            raise ValueError(f"{chave} excede o limite de {limite} caracteres")
        return limpo

    data_avaliacao = _validar_data_iso(
        dados.get("data_avaliacao", base.get("data_avaliacao") or date.today().isoformat()),
        "data_avaliacao",
        obrigatorio=True,
    )

    sexo_raw = _obter_texto("sexo", 10)
    if sexo_raw:
        sexo_upper = sexo_raw.upper()
        if sexo_upper in ("F", "FEMININO"):
            sexo = "F"
        elif sexo_upper in ("M", "MASCULINO"):
            sexo = "M"
        else:
            raise ValueError("sexo deve ser 'F' ou 'M'")
    else:
        sexo = None

    idade = _validar_inteiro_faixa(
        dados.get("idade", base.get("idade")), "idade", 0, 130
    )
    eva = _validar_inteiro_faixa(
        dados.get("eva", base.get("eva")), "eva", 0, 10
    )
    data_nascimento = _validar_data_iso(
        dados.get("data_nascimento", base.get("data_nascimento")),
        "data_nascimento",
        obrigatorio=False,
    )

    historico_familiar = normalizar_historico_clinico(
        dados.get("historico_familiar", base.get("historico_familiar"))
    )
    historico_pessoal = normalizar_historico_clinico(
        dados.get("historico_pessoal", base.get("historico_pessoal"))
    )

    return {
        "aluno_id": int(aluno["id"]),
        "nome_aluno": aluno.get("nome") or f"Aluno #{aluno['id']}",
        "telefone": aluno.get("telefone") or _obter_texto("telefone", 40) or "",
        "data_avaliacao": data_avaliacao,
        "sexo": sexo,
        "idade": idade,
        "data_nascimento": data_nascimento,
        "endereco": _obter_texto("endereco", 255),
        "profissao": _obter_texto("profissao", 120),
        "diagnostico_clinico": _obter_texto("diagnostico_clinico"),
        "qp": _obter_texto("qp"),
        "hda": _obter_texto("hda"),
        "dor": _obter_texto("dor"),
        "eva": eva,
        "periodo_dia": _obter_texto("periodo_dia", 120),
        "melhora_piora_com": _obter_texto("melhora_piora_com"),
        "medicamentos_em_uso": _obter_texto("medicamentos_em_uso"),
        "historico_familiar": historico_familiar,
        "historico_pessoal": historico_pessoal,
        "cirurgia_recente": _obter_texto("cirurgia_recente"),
        "fisioterapia": _obter_texto("fisioterapia"),
        "exame_fisico": _obter_texto("exame_fisico"),
        "svv": _obter_texto("svv"),
        "drive_student_folder_id": base.get("drive_student_folder_id"),
        "drive_folder_id": base.get("drive_folder_id"),
        "drive_folder_url": base.get("drive_folder_url"),
        "pdf_file_id": base.get("pdf_file_id"),
        "pdf_url": base.get("pdf_url"),
        "foto_antes_file_id": base.get("foto_antes_file_id"),
        "foto_antes_url": base.get("foto_antes_url"),
        "data_foto_antes": base.get("data_foto_antes"),
        "foto_depois_file_id": base.get("foto_depois_file_id"),
        "foto_depois_url": base.get("foto_depois_url"),
        "data_foto_depois": base.get("data_foto_depois"),
    }


def _sincronizar_com_drive_se_habilitado(
    avaliacao_norm: dict, dados_req: dict
) -> tuple[dict, str | None]:
    """
    Sincroniza a Ficha de Avaliação + Fotos (Antes / Depois) com a API Google Apps Script.
    Se a integração estiver configurada no .env, exige sucesso ou reporta o aviso.
    """
    foto_antes_b64 = (
        dados_req.get("foto_antes_base64")
        or dados_req.get("fotoAntes")
        or None
    )
    foto_depois_b64 = (
        dados_req.get("foto_depois_base64")
        or dados_req.get("fotoDepois")
        or None
    )

    hoje_str = date.today().isoformat()
    if foto_antes_b64 and not avaliacao_norm.get("data_foto_antes"):
        avaliacao_norm["data_foto_antes"] = avaliacao_norm["data_avaliacao"] or hoje_str
    if foto_depois_b64:
        avaliacao_norm["data_foto_depois"] = (
            _validar_data_iso(dados_req.get("data_foto_depois"), "data_foto_depois")
            or hoje_str
        )

    cfg = AppsScriptDriveService.obter_configuracao()
    if not cfg["configurado"]:
        if foto_antes_b64 or foto_depois_b64:
            raise AppsScriptDriveError(
                "Para salvar fotos de Antes/Depois e gerar o PDF no Google Drive, configure "
                "FLUIRE_APPSCRIPT_WEBHOOK_URL e FLUIRE_APPSCRIPT_SECRET_KEY no .env do Backend."
            )
        return avaliacao_norm, (
            "Avaliação salva no banco de dados (integração Google Drive pendente de configuração no .env)."
        )

    res_drive = AppsScriptDriveService.sincronizar_avaliacao_no_drive(
        avaliacao_dados=avaliacao_norm,
        foto_antes_base64=foto_antes_b64,
        foto_depois_base64=foto_depois_b64,
        drive_folder_id=avaliacao_norm.get("drive_folder_id"),
        pdf_file_id=avaliacao_norm.get("pdf_file_id"),
        foto_antes_id=avaliacao_norm.get("foto_antes_file_id"),
        foto_depois_id=avaliacao_norm.get("foto_depois_file_id"),
        request_id=dados_req.get("request_id") or dados_req.get("requestId"),
    )

    avaliacao_norm["drive_student_folder_id"] = (
        res_drive.get("studentFolderId") or avaliacao_norm.get("drive_student_folder_id")
    )
    avaliacao_norm["drive_folder_id"] = (
        res_drive.get("folderId") or avaliacao_norm.get("drive_folder_id")
    )
    avaliacao_norm["drive_folder_url"] = (
        res_drive.get("folderUrl") or avaliacao_norm.get("drive_folder_url")
    )
    avaliacao_norm["pdf_file_id"] = (
        res_drive.get("pdfFileId") or avaliacao_norm.get("pdf_file_id")
    )
    avaliacao_norm["pdf_url"] = (
        res_drive.get("pdfUrl") or avaliacao_norm.get("pdf_url")
    )
    avaliacao_norm["foto_antes_file_id"] = (
        res_drive.get("fotoAntesId") or avaliacao_norm.get("foto_antes_file_id")
    )
    avaliacao_norm["foto_antes_url"] = (
        res_drive.get("fotoAntesUrl") or avaliacao_norm.get("foto_antes_url")
    )
    avaliacao_norm["foto_depois_file_id"] = (
        res_drive.get("fotoDepoisId") or avaliacao_norm.get("foto_depois_file_id")
    )
    avaliacao_norm["foto_depois_url"] = (
        res_drive.get("fotoDepoisUrl") or avaliacao_norm.get("foto_depois_url")
    )

    return avaliacao_norm, None


def listar_avaliacoes_aluno_controller(aluno_id: int):
    try:
        aluno = AlunosModel.buscar_aluno_por_id(aluno_id)
        if not aluno:
            return jsonify({"erro": "Aluno não encontrado"}), 404
        avaliacoes = AvaliacoesModel.listar_por_aluno(aluno_id)
        return jsonify(avaliacoes), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao listar avaliações do aluno"}), 500


def buscar_avaliacao_por_id_controller(avaliacao_id: int):
    try:
        avaliacao = AvaliacoesModel.buscar_por_id(avaliacao_id)
        if not avaliacao:
            return jsonify({"erro": "Avaliação não encontrada"}), 404
        return jsonify(avaliacao), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao buscar avaliação"}), 500


def criar_avaliacao_controller(aluno_id: int):
    try:
        aluno = AlunosModel.buscar_aluno_por_id(aluno_id)
        if not aluno:
            return jsonify({"erro": "Aluno não encontrado"}), 404

        dados_req = request.get_json(silent=True) or {}
        avaliacao_norm = _normalizar_payload_avaliacao(dados_req, aluno)
        avaliacao_norm, aviso_drive = _sincronizar_com_drive_se_habilitado(
            avaliacao_norm, dados_req
        )

        usuario_id = _obter_usuario_logado_id()
        criada = AvaliacoesModel.criar_avaliacao(avaliacao_norm, usuario_logado_id=usuario_id)

        resposta = {
            "mensagem": "Ficha de avaliação registrada com sucesso",
            "dados": criada,
        }
        if aviso_drive:
            resposta["aviso"] = aviso_drive
        return jsonify(resposta), 201
    except ValueError as err:
        return jsonify({"erro": str(err)}), 400
    except AppsScriptDriveError as err:
        return jsonify({"erro": str(err)}), 502
    except Exception:
        return jsonify({"erro": "Erro interno ao criar avaliação"}), 500


def atualizar_avaliacao_controller(avaliacao_id: int):
    try:
        existente = AvaliacoesModel.buscar_por_id(avaliacao_id)
        if not existente:
            return jsonify({"erro": "Avaliação não encontrada"}), 404

        aluno = AlunosModel.buscar_aluno_por_id(existente["aluno_id"])
        if not aluno:
            return jsonify({"erro": "Aluno vinculado não encontrado"}), 404

        dados_req = request.get_json(silent=True) or {}
        avaliacao_norm = _normalizar_payload_avaliacao(
            dados_req, aluno, base_existente=existente
        )
        avaliacao_norm, aviso_drive = _sincronizar_com_drive_se_habilitado(
            avaliacao_norm, dados_req
        )

        usuario_id = _obter_usuario_logado_id()
        atualizada = AvaliacoesModel.atualizar_avaliacao(
            avaliacao_id, avaliacao_norm, usuario_logado_id=usuario_id
        )

        resposta = {
            "mensagem": "Ficha de avaliação atualizada com sucesso",
            "dados": atualizada,
        }
        if aviso_drive:
            resposta["aviso"] = aviso_drive
        return jsonify(resposta), 200
    except ValueError as err:
        return jsonify({"erro": str(err)}), 400
    except AppsScriptDriveError as err:
        return jsonify({"erro": str(err)}), 502
    except Exception:
        return jsonify({"erro": "Erro interno ao atualizar avaliação"}), 500


def obter_imagem_avaliacao_controller(avaliacao_id: int, tipo: str):
    try:
        tipo_norm = str(tipo or "").strip().lower()
        if tipo_norm not in ("antes", "depois"):
            return jsonify({"erro": "Tipo de imagem inválido. Use 'antes' ou 'depois'."}), 400

        avaliacao = AvaliacoesModel.buscar_por_id(avaliacao_id)
        if not avaliacao:
            return jsonify({"erro": "Avaliação não encontrada"}), 404

        file_id = (
            avaliacao.get("foto_antes_file_id")
            if tipo_norm == "antes"
            else avaliacao.get("foto_depois_file_id")
        )
        if not file_id:
            return jsonify({"erro": f"Foto '{tipo_norm}' ainda não anexada nesta avaliação."}), 404

        imagem_data = AppsScriptDriveService.obter_imagem_base64(file_id)
        return jsonify(imagem_data), 200
    except AppsScriptDriveError as err:
        return jsonify({"erro": str(err)}), 502
    except Exception:
        return jsonify({"erro": "Erro interno ao carregar imagem da avaliação"}), 500


def deletar_avaliacao_controller(avaliacao_id: int):
    try:
        usuario_id = _obter_usuario_logado_id()
        removida = AvaliacoesModel.deletar_avaliacao(avaliacao_id, usuario_logado_id=usuario_id)
        if not removida:
            return jsonify({"erro": "Avaliação não encontrada"}), 404
        return jsonify({"mensagem": "Avaliação removida com sucesso"}), 200
    except Exception:
        return jsonify({"erro": "Erro interno ao remover avaliação"}), 500
