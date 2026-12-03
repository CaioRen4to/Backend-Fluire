"""Proposal persistence and atomic confirmation, for a single studio."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

from psycopg2.extras import Json

from config.database import get_connection
from models.alunos_model import AlunosModel
from models.auditoria_model import AuditoriaModel
from models.turmas_model import (
    CAPACIDADE_PADRAO_TURMA,
    TurmasModel,
    ConflitoHorarioTurmaError,
    normalizar_horario,
    calcular_horario_fim_padrao,
    normalizar_data,
    normalizar_dias_semana,
    NOMES_DIAS_SEMANA,
    _serializar_turma,
)
from models.turmas_aluno_model import (
    CapacidadeTurmaExcedidaError,
    MatriculaDuplicadaTurmaError,
    TurmasAlunoModel,
    _serializar_vinculo,
)
from models.financeiro_model import (
    FinanceiroModel,
    ErroFinanceiro,
    ContratoSobreposto,
    RecursoNaoEncontrado,
    resumo_financeiro,
    primeiro_dia_outro_mes,
)
from services.financeiro_service import FinanceiroService
from services.consultor_errors import ConsultorError


def _serializar_json_seguro(obj):
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _serializar_json_seguro(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_serializar_json_seguro(v) for v in obj]
    return obj


def _formatar_moeda(valor):
    try:
        num = float(valor)
        inteiro, centavos = f"{num:,.2f}".split(".")
        inteiro = inteiro.replace(",", ".")
        return f"R$ {inteiro},{centavos}"
    except Exception:
        return f"R$ {valor}"


def _formatar_data_br(valor):
    if not valor:
        return ""
    texto = str(valor)[:10]
    partes = texto.split("-")
    if len(partes) == 3:
        return f"{partes[2]}/{partes[1]}/{partes[0]}"
    return texto


def _extrair_kpis_financeiros(res_fin, mensalidades=None):
    if isinstance(res_fin, dict) and "kpis" in res_fin:
        k = res_fin.get("kpis") or {}
        return {
            "receita_prevista": float(k.get("receita_prevista") or 0),
            "receita_realizada": float(k.get("receita_realizada") or 0),
            "a_receber": float(k.get("a_receber") or 0),
            "inadimplencia": float(k.get("inadimplencia") or 0),
            "despesa_realizada": float(k.get("despesa_realizada") or 0),
        }
    linha = res_fin[0] if isinstance(res_fin, list) and res_fin else (res_fin if isinstance(res_fin, dict) else {})
    recebidos = float(linha.get("pagamentos_recebidos") or 0) + float(linha.get("outras_entradas_realizadas") or 0)
    a_receber = float(linha.get("mensalidades_em_aberto") or 0) + float(linha.get("outras_entradas_previstas") or 0)
    prevista = recebidos + a_receber
    saidas = float(linha.get("saidas_realizadas") or 0)
    inadimplencia = 0.0
    if isinstance(mensalidades, list):
        inadimplencia = sum(
            float(m.get("saldo") or m.get("valor") or 0)
            for m in mensalidades
            if m.get("status_pagamento") == "vencido"
        )
    return {
        "receita_prevista": prevista,
        "receita_realizada": recebidos,
        "a_receber": a_receber,
        "inadimplencia": inadimplencia,
        "despesa_realizada": saidas,
    }


def _normalizar_aula_consulta(aula, alunos_lista=None, data_fallback=None):
    hoje_iso = data_fallback or datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()
    data_ini = aula.get("data_inicio") or aula.get("data") or hoje_iso
    if isinstance(data_ini, (date, datetime)):
        data_ini = data_ini.isoformat()[:10]
    else:
        data_ini = str(data_ini)[:10] if data_ini else hoje_iso
    data_fim = aula.get("data_fim")
    if isinstance(data_fim, (date, datetime)):
        data_fim = data_fim.isoformat()[:10]
    elif data_fim:
        data_fim = str(data_fim)[:10]
    else:
        data_fim = None

    alunos_brutos = alunos_lista if alunos_lista is not None else (aula.get("alunos") or [])
    alunos_norm = []
    for al in alunos_brutos:
        if not isinstance(al, dict):
            continue
        aid = al.get("aluno_id") if al.get("aluno_id") is not None else al.get("id")
        mid = al.get("matricula_id")
        if mid is None and al.get("aluno_id") is not None and al.get("id") != al.get("aluno_id"):
            mid = al.get("id")
        alunos_norm.append({
            "id": aid,
            "aluno_id": aid,
            "matricula_id": mid,
            "nome": al.get("aluno_nome") or al.get("nome") or (f"Aluno #{aid}" if aid else "Aluno"),
        })

    return {
        "id": aula.get("id"),
        "nome": aula.get("nome") or "",
        "horario_inicio": str(aula.get("horario_inicio") or "")[:5],
        "horario_fim": str(aula.get("horario_fim") or "")[:5],
        "tipo_recorrencia": (aula.get("tipo_recorrencia") or "semanal").lower(),
        "dias_semana": list(aula.get("dias_semana") or []),
        "dias_semana_nomes": list(aula.get("dias_semana_nomes") or []),
        "dia_mes": aula.get("dia_mes"),
        "data_inicio": data_ini,
        "data_fim": data_fim,
        "usuario_id": aula.get("usuario_id"),
        "capacidade_maxima": aula.get("capacidade_maxima") or CAPACIDADE_PADRAO_TURMA,
        "alunos": alunos_norm,
    }


def _normalizar_mensalidade_consulta(m):
    valor = float(m.get("valor") or 0)
    saldo = float(m.get("saldo") if m.get("saldo") is not None else valor)
    valor_pago = float(m.get("valor_pago") or 0)
    # Parcela legada paga em parte: o que se exibe (e se quita) é o saldo restante.
    valor_exibido = saldo if valor_pago > 0 and saldo > 0 else valor
    venc = m.get("vencimento")
    venc_iso = venc.isoformat()[:10] if isinstance(venc, (date, datetime)) else (str(venc)[:10] if venc else "")
    return {
        "id": m.get("id"),
        "aluno_id": m.get("aluno_id"),
        "aluno_nome": m.get("aluno_nome") or "Aluno",
        "plano_nome": m.get("plano_nome") or "Plano",
        "vencimento": venc_iso,
        "vencimento_br": _formatar_data_br(venc_iso),
        "valor": valor,
        "saldo": saldo,
        "valor_pago": valor_pago,
        "valor_formatado": _formatar_moeda(valor_exibido),
        "status_pagamento": m.get("status_pagamento") or "pendente",
    }


class ConsultorModel:
    @staticmethod
    def usuario_ativo(usuario_id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM public.usuarios WHERE id = %s AND ativo = true", (usuario_id,))
                return cursor.fetchone() is not None
        finally:
            connection.close()

    @staticmethod
    def criar_proposta(usuario_id, alunos_ou_dados, tipo_acao="cadastrar_alunos", explicacao_humana=None):
        if isinstance(alunos_ou_dados, list):
            alunos = _serializar_json_seguro(alunos_ou_dados)
            dados_proposta = {"alunos": alunos}
        elif isinstance(alunos_ou_dados, dict):
            dados_proposta = _serializar_json_seguro(alunos_ou_dados)
            alunos = dados_proposta.get("alunos", [])
        else:
            alunos = []
            dados_proposta = {}

        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                proposta_id = str(uuid4())
                cursor.execute("""
                    INSERT INTO public.consultor_propostas (id, usuario_id, tipo_acao, alunos, dados_proposta, explicacao_humana)
                    VALUES (%s, %s, %s, %s, %s, %s) RETURNING expira_em
                """, (proposta_id, usuario_id, tipo_acao, Json(alunos), Json(dados_proposta), explicacao_humana))
                expira_em = cursor.fetchone()["expira_em"]
                connection.commit()
                return {
                    "id": proposta_id,
                    "tipo_acao": tipo_acao,
                    "alunos": alunos,
                    "dados": dados_proposta,
                    "explicacao": explicacao_humana,
                    "expira_em": expira_em.isoformat() if hasattr(expira_em, "isoformat") else str(expira_em)
                }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def executar_consulta_estruturada(tipo_acao, dados, cursor=None):
        dados = dados or {}
        hoje_sp = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
        hoje_iso = hoje_sp.isoformat()

        if tipo_acao == "consultar_alunos":
            termo = (dados.get("termo") or dados.get("nome") or "").strip()
            if cursor is not None:
                cursor.execute(
                    "SELECT id, nome, COALESCE(email, '') AS email, COALESCE(telefone, '') AS telefone "
                    "FROM public.alunos WHERE nome ILIKE %s ORDER BY nome LIMIT 50",
                    (f"%{termo}%",),
                )
                encontrados = [dict(r) for r in (cursor.fetchall() or [])]
            else:
                connection = get_connection()
                try:
                    with connection.cursor() as cur_local:
                        cur_local.execute(
                            "SELECT id, nome, COALESCE(email, '') AS email, COALESCE(telefone, '') AS telefone "
                            "FROM public.alunos WHERE nome ILIKE %s ORDER BY nome LIMIT 50",
                            (f"%{termo}%",),
                        )
                        encontrados = [dict(r) for r in (cur_local.fetchall() or [])]
                finally:
                    connection.close()
            if not encontrados:
                msg = f"Nenhum aluno encontrado para '{termo}'." if termo else "Nenhum aluno cadastrado no momento."
            else:
                linhas = [
                    f"• {a['nome']} — Tel: {a.get('telefone') or 'não informado'} | E-mail: {a.get('email') or 'não informado'}"
                    for a in encontrados[:20]
                ]
                msg = f"Consulta realizada ({len(encontrados)} aluno(s) localizado(s)):\n" + "\n".join(linhas)
            encontrados_ser = _serializar_json_seguro(encontrados)
            return {
                "mensagem": msg,
                "alunos": encontrados_ser,
                "total": len(encontrados_ser),
                "consulta": {
                    "tipo": "alunos",
                    "titulo": f"Alunos ({termo})" if termo else "Alunos Cadastrados",
                    "termo": termo,
                    "alunos": encontrados_ser,
                },
            }

        data_raw = str(dados.get("data") or "").strip()
        pediu_todos = (
            tipo_acao == "consultar_turmas"
            or bool(dados.get("todos_os_dias"))
            or data_raw.lower() in ("todos", "todas", "geral", "*", "semana")
        )
        termo = (dados.get("termo") or "").strip().lower()
        horario_filtro = (dados.get("horario") or "").strip()[:5]

        if tipo_acao in ("consultar_turmas", "consultar_agenda"):
            if pediu_todos:
                turmas = TurmasModel.listar_turmas(apenas_ativas=True)
                try:
                    vinculos = TurmasAlunoModel.listar_turmas_aluno() or []
                except Exception:
                    vinculos = []
                por_turma = {}
                for v in vinculos:
                    if not isinstance(v, dict) or not v.get("ativo", True):
                        continue
                    tid = v.get("turma_id")
                    aid = v.get("aluno_id")
                    if tid is None or aid is None:
                        continue
                    por_turma.setdefault(tid, []).append({
                        "id": aid,
                        "aluno_id": aid,
                        "matricula_id": v.get("id") or v.get("matricula_id"),
                        "nome": v.get("aluno_nome") or v.get("nome") or f"Aluno #{aid}",
                    })

                aulas_filtradas = []
                for t in turmas:
                    alunos_da_turma = por_turma.get(t.get("id"), [])
                    aula_norm = _normalizar_aula_consulta(t, alunos_da_turma, data_fallback=hoje_iso)
                    if horario_filtro and not aula_norm["horario_inicio"].startswith(horario_filtro):
                        continue
                    if termo:
                        em_nome = termo in aula_norm["nome"].lower()
                        em_hora = termo in aula_norm["horario_inicio"]
                        em_aluno = any(termo in (al.get("nome") or "").lower() for al in alunos_da_turma)
                        if not (em_nome or em_hora or em_aluno):
                            continue
                    aulas_filtradas.append(aula_norm)

                if not aulas_filtradas:
                    msg = (
                        "Não encontrei nenhuma aula/turma ativa com esse filtro no estúdio."
                        if (termo or horario_filtro)
                        else "Não há aulas ou turmas ativas cadastradas no momento."
                    )
                else:
                    linhas = []
                    for a in aulas_filtradas[:20]:
                        dias = ", ".join(a.get("dias_semana_nomes") or []) or a.get("tipo_recorrencia") or "semanal"
                        alunos_txt = ", ".join(al["nome"] for al in a["alunos"]) or "nenhum aluno matriculado"
                        linhas.append(f"• {a['nome']} ({a['horario_inicio']} às {a['horario_fim']} · {dias}) — {alunos_txt}")
                    msg = f"Encontrei {len(aulas_filtradas)} aula(s)/turma(s) ativa(s) no estúdio:\n" + "\n".join(linhas)

                aulas_ser = _serializar_json_seguro(aulas_filtradas[:50])
                titulo = "Todas as Aulas e Turmas"
                if horario_filtro:
                    titulo = f"Aulas às {horario_filtro}"
                elif termo:
                    titulo = f"Aulas ({dados.get('termo')})"

                consulta_obj = {
                    "tipo": "aulas",
                    "subtipo": "turmas" if tipo_acao == "consultar_turmas" else "agenda",
                    "titulo": titulo,
                    "data": None if tipo_acao == "consultar_turmas" else "todos",
                    "aulas": aulas_ser,
                }
                if tipo_acao == "consultar_turmas":
                    return {
                        "mensagem": msg,
                        "turmas": aulas_ser,
                        "total": len(aulas_filtradas),
                        "consulta": consulta_obj,
                    }
                return {
                    "mensagem": msg,
                    "agenda": aulas_ser,
                    "data": "todos",
                    "total": len(aulas_filtradas),
                    "consulta": consulta_obj,
                }

            data_str = data_raw or hoje_iso
            try:
                agenda = TurmasAlunoModel.resolver_agenda_por_data(data_str)
            except ValueError as err:
                raise ConsultorError(str(err), 400) from None
            aulas_norm = []
            for item in agenda:
                aula_norm = _normalizar_aula_consulta(item, data_fallback=data_str)
                if horario_filtro and not aula_norm["horario_inicio"].startswith(horario_filtro):
                    continue
                if termo:
                    em_nome = termo in aula_norm["nome"].lower()
                    em_hora = termo in aula_norm["horario_inicio"]
                    em_aluno = any(termo in (al.get("nome") or "").lower() for al in aula_norm["alunos"])
                    if not (em_nome or em_hora or em_aluno):
                        continue
                aulas_norm.append(aula_norm)

            data_br = _formatar_data_br(data_str)
            if not aulas_norm:
                msg = f"Não há turmas ou aulas programadas para {data_br}{f' às {horario_filtro}' if horario_filtro else ''}."
            else:
                linhas = []
                for a in aulas_norm:
                    nomes_alunos = [al["nome"] for al in (a.get("alunos") or [])]
                    lista_str = ", ".join(nomes_alunos) if nomes_alunos else "nenhum aluno matriculado"
                    linhas.append(f"• {a['horario_inicio']} às {a['horario_fim']} — {a['nome']}: {lista_str}")
                msg = f"Agenda do estúdio para {data_br} ({len(aulas_norm)} aula(s)):\n" + "\n".join(linhas)

            aulas_ser = _serializar_json_seguro(aulas_norm)
            return {
                "mensagem": msg,
                "agenda": aulas_ser,
                "data": data_str,
                "total": len(aulas_ser),
                "consulta": {
                    "tipo": "aulas",
                    "subtipo": "agenda",
                    "titulo": f"Agenda de {data_br}{f' ({horario_filtro})' if horario_filtro else ''}",
                    "data": data_str,
                    "aulas": aulas_ser,
                },
            }

        if tipo_acao == "consultar_financeiro":
            subtipo = dados.get("tipo_consulta") or "mensalidades"
            inicio_mes = date(hoje_sp.year, hoje_sp.month, 1)

            if subtipo == "planos":
                planos_brutos = [p for p in FinanceiroModel.listar_planos() if p.get("ativo", True)]
                planos_norm = [
                    {
                        "id": p.get("id"),
                        "nome": p.get("nome") or "",
                        "descricao": p.get("descricao") or "",
                        "duracao_meses": int(p.get("duracao_meses") or 1),
                        "valor_ciclo": f"{float(p.get('valor_ciclo') or 0):.2f}",
                        "valor_formatado": _formatar_moeda(p.get("valor_ciclo") or 0),
                        "ativo": bool(p.get("ativo", True)),
                    }
                    for p in planos_brutos
                ]
                if not planos_norm:
                    msg = "Não há planos ativos cadastrados no momento."
                else:
                    linhas = [
                        f"• {p['nome']} ({p['duracao_meses']} mês/meses): {p['valor_formatado']}"
                        for p in planos_norm
                    ]
                    msg = f"Planos ativos do estúdio ({len(planos_norm)}):\n" + "\n".join(linhas)
                planos_ser = _serializar_json_seguro(planos_norm)
                return {
                    "mensagem": msg,
                    "planos": planos_ser,
                    "total": len(planos_ser),
                    "consulta": {
                        "tipo": "financeiro_planos",
                        "titulo": "Planos Ativos do Estúdio",
                        "planos": planos_ser,
                    },
                }

            if subtipo == "resumo":
                res = resumo_financeiro(inicio_mes)
                mens_mes = FinanceiroModel.listar_mensalidades(inicio_mes, primeiro_dia_outro_mes(inicio_mes, 1), None, None)
                kpis = _extrair_kpis_financeiros(res, mens_mes)
                mens_norm = [_normalizar_mensalidade_consulta(m) for m in (mens_mes or [])[:30]]
                msg = (
                    f"Resumo financeiro do mês ({inicio_mes.strftime('%m/%Y')}):\n"
                    f"• Receita prevista: {_formatar_moeda(kpis.get('receita_prevista', 0))}\n"
                    f"• Receita recebida: {_formatar_moeda(kpis.get('receita_realizada', 0))}\n"
                    f"• Em aberto / a receber: {_formatar_moeda(kpis.get('a_receber', 0))}\n"
                    f"• Em atraso (inadimplência): {_formatar_moeda(kpis.get('inadimplencia', 0))}\n"
                    f"• Saídas / despesas realizadas: {_formatar_moeda(kpis.get('despesa_realizada', 0))}"
                )
                return {
                    "mensagem": msg,
                    "resumo": _serializar_json_seguro(kpis),
                    "consulta": {
                        "tipo": "financeiro_mensalidades",
                        "titulo": f"Mensalidades do Mês ({inicio_mes.strftime('%m/%Y')})",
                        "resumo": _serializar_json_seguro(kpis),
                        "mensalidades": _serializar_json_seguro(mens_norm),
                    },
                }

            aluno_id = dados.get("aluno_id")
            status = dados.get("status") or None
            if status not in (None, "pendente", "parcial", "pago", "vencido"):
                status = None
            inicio_janela = primeiro_dia_outro_mes(inicio_mes, -2)
            fim_janela = primeiro_dia_outro_mes(inicio_mes, 4)
            mensalidades = FinanceiroModel.listar_mensalidades(
                inicio_janela, fim_janela, aluno_id, status, incluir_atrasados=True
            )
            mens_norm = [_normalizar_mensalidade_consulta(m) for m in (mensalidades or [])[:30]]
            if not mens_norm:
                msg = "Nenhuma mensalidade encontrada para os critérios informados."
            else:
                linhas = [
                    f"• {m['aluno_nome']} — {m['plano_nome']} (venc. {m['vencimento_br']}): {m['valor_formatado']} [{m['status_pagamento']}]"
                    for m in mens_norm[:15]
                ]
                msg = f"Encontrei {len(mensalidades)} mensalidade(s):\n" + "\n".join(linhas)
            mens_ser = _serializar_json_seguro(mens_norm)
            return {
                "mensagem": msg,
                "mensalidades": mens_ser[:15],
                "total": len(mensalidades),
                "consulta": {
                    "tipo": "financeiro_mensalidades",
                    "titulo": f"Mensalidades ({dados.get('aluno_nome')})" if dados.get("aluno_nome") else "Mensalidades",
                    "mensalidades": mens_ser,
                },
            }

        raise ConsultorError("Tipo de consulta não reconhecido pela FluirIA.", 400)

    @staticmethod
    def _executar_acao_externa(tipo_acao, dados, usuario_id):
        if tipo_acao in ("consultar_alunos", "consultar_turmas", "consultar_agenda", "consultar_financeiro"):
            return ConsultorModel.executar_consulta_estruturada(tipo_acao, dados)

        if tipo_acao == "criar_turma":
            try:
                h_ini = normalizar_horario(dados.get("horario_inicio"), "horário de início")
                h_fim = calcular_horario_fim_padrao(h_ini, dados.get("horario_fim"))
                d_ini = normalizar_data(dados.get("data_inicio"), "data de início", obrigatorio=True)
                d_fim = normalizar_data(dados.get("data_fim"), "data de fim", obrigatorio=False)
                dias = normalizar_dias_semana(dados.get("dias_semana"))
                nova = TurmasModel.criar_turma(
                    nome=dados["nome"],
                    usuario_id=usuario_id,
                    horario_inicio=h_ini,
                    horario_fim=h_fim,
                    tipo_recorrencia=dados.get("tipo_recorrencia") or "semanal",
                    dias_semana=dias,
                    dia_mes=dados.get("dia_mes"),
                    data_inicio=d_ini,
                    data_fim=d_fim,
                    ativo=True,
                    usuario_logado_id=usuario_id,
                )
            except ConflitoHorarioTurmaError as err:
                raise ConsultorError(str(err), 409) from None
            except ValueError as err:
                raise ConsultorError(str(err), 400) from None
            return {
                "mensagem": f"A turma '{nova['nome']}' ({nova['horario_inicio']} às {nova['horario_fim']}) foi criada com sucesso no estúdio.",
                "turma": _serializar_json_seguro(nova),
            }

        if tipo_acao == "atualizar_turma":
            turma_id = dados.get("turma_id")
            atual = TurmasModel.buscar_turma_por_id(turma_id)
            if not atual:
                raise ConsultorError("A turma solicitada não foi encontrada para alteração.", 404)
            try:
                nome_final = dados.get("novo_nome") or atual["nome"]
                h_ini = normalizar_horario(dados.get("horario_inicio") or atual["horario_inicio"], "horário de início")
                if dados.get("horario_fim"):
                    h_fim = normalizar_horario(dados.get("horario_fim"), "horário de fim")
                elif dados.get("horario_inicio"):
                    h_fim = calcular_horario_fim_padrao(h_ini, None)
                else:
                    h_fim = normalizar_horario(atual["horario_fim"], "horário de fim")
                dias = normalizar_dias_semana(dados["dias_semana"]) if dados.get("dias_semana") is not None else atual.get("dias_semana")
                d_ini = normalizar_data(atual.get("data_inicio"), "data de início", obrigatorio=True)
                d_fim = normalizar_data(atual.get("data_fim"), "data de fim", obrigatorio=False)
                atualizada = TurmasModel.atualizar_turma(
                    turma_id=turma_id,
                    nome=nome_final,
                    usuario_id=atual.get("usuario_id") or usuario_id,
                    horario_inicio=h_ini,
                    horario_fim=h_fim,
                    tipo_recorrencia=atual.get("tipo_recorrencia") or "semanal",
                    dias_semana=dias,
                    dia_mes=atual.get("dia_mes"),
                    data_inicio=d_ini,
                    data_fim=d_fim,
                    capacidade_maxima=atual.get("capacidade_maxima") or 5,
                    ativo=True,
                    usuario_logado_id=usuario_id,
                )
            except ConflitoHorarioTurmaError as err:
                raise ConsultorError(str(err), 409) from None
            except ValueError as err:
                raise ConsultorError(str(err), 400) from None
            return {
                "mensagem": f"A turma '{atualizada['nome']}' ({atualizada['horario_inicio']} às {atualizada['horario_fim']}) foi atualizada com sucesso.",
                "turma": _serializar_json_seguro(atualizada),
            }

        if tipo_acao == "remover_turma":
            turma_id = dados.get("turma_id")
            nome_turma = dados.get("turma_nome") or "Turma"
            removidas = TurmasModel.deletar_turma(turma_id, usuario_logado_id=usuario_id)
            if not removidas:
                raise ConsultorError("A turma solicitada não foi encontrada para remoção.", 404)
            return {
                "mensagem": f"A turma '{nome_turma}' foi removida com sucesso do estúdio.",
                "removido": True,
            }

        if tipo_acao == "vincular_plano":
            aluno_id = dados.get("aluno_id")
            aluno_nome = dados.get("aluno_nome") or "Aluno"
            plano_id = dados.get("plano_id")
            plano_nome = dados.get("plano_nome") or "Plano"
            dia_vencimento = int(dados.get("dia_vencimento") or 10)
            inicio_em = dados.get("inicio_em")
            try:
                contrato = FinanceiroService.contratar_aluno(
                    aluno_id,
                    {
                        "plano_id": plano_id,
                        "dia_vencimento": dia_vencimento,
                        "inicio_em": inicio_em,
                    },
                )
            except RecursoNaoEncontrado as err:
                raise ConsultorError(str(err), 404) from None
            except ContratoSobreposto as err:
                raise ConsultorError(str(err), 409) from None
            except ValueError as err:
                raise ConsultorError(str(err), 400) from None
            mensagem = f"O plano '{plano_nome}' foi vinculado com sucesso para {aluno_nome} (vencimento todo dia {dia_vencimento})."
            if contrato.get("inicio_ajustado"):
                mensagem += (
                    f" Como o dia de vencimento deste mês já passou, a 1ª parcela foi agendada "
                    f"para o ciclo que começa em {_formatar_data_br(contrato['inicio_em'])}."
                )
            return {
                "mensagem": mensagem,
                "contrato": _serializar_json_seguro(contrato),
            }

        if tipo_acao == "registrar_pagamento":
            aluno_id = dados.get("aluno_id")
            aluno_nome = dados.get("aluno_nome") or "Aluno"
            mensalidade_id = int(dados.get("mensalidade_id"))
            valor = str(dados.get("valor"))
            meio = dados.get("meio") or "pix"
            observacao = dados.get("observacao") or "Registrado via FluirIA"
            try:
                recibo = FinanceiroService.registrar_pagamento_service(
                    aluno_id,
                    {
                        "meio": meio,
                        "valor_informado": valor,
                        "mensalidades": [{"mensalidade_id": mensalidade_id, "valor_alocado": valor}],
                        "observacao": observacao,
                    },
                    usuario_id,
                )
            except ErroFinanceiro as err:
                raise ConsultorError(str(err), err.status) from None
            return {
                "mensagem": f"Pagamento de {_formatar_moeda(valor)} ({meio.upper()}) registrado com sucesso para {aluno_nome}.",
                "pagamento": _serializar_json_seguro(recibo),
            }

        if tipo_acao == "gerar_relatorio":
            return ConsultorModel._gerar_relatorio_estudio(dados)

        raise ConsultorError("Ação não reconhecida pela FluirIA.", 400)

    @staticmethod
    def _gerar_relatorio_estudio(dados):
        escopo = (dados.get("tipo_relatorio") or "geral").strip().lower()
        if escopo not in ("geral", "alunos", "turmas", "frequencia", "financeiro"):
            escopo = "geral"
        periodo = (dados.get("periodo") or "mes_atual").strip().lower()
        agora_sp = datetime.now(ZoneInfo("America/Sao_Paulo"))
        hoje_sp = agora_sp.date()
        inicio_mes = date(hoje_sp.year, hoje_sp.month, 1)

        if periodo == "ultimos_30_dias":
            data_corte = hoje_sp - timedelta(days=30)
            periodo_label = "Últimos 30 dias"
        elif periodo == "geral":
            data_corte = None
            periodo_label = "Histórico completo do estúdio"
        else:
            data_corte = inicio_mes
            periodo_label = f"Mês de referência: {inicio_mes.strftime('%m/%Y')}"

        titulos = {
            "geral": "Relatório Geral 360º do Estúdio (FluirIA)",
            "alunos": "Relatório de Alunos, Planos e Matrículas",
            "turmas": "Relatório de Turmas e Ocupação de Vagas",
            "frequencia": "Relatório de Frequência, Presenças e Faltas",
            "financeiro": "Relatório Financeiro Detalhado do Estúdio",
        }

        alunos_rows = []
        mapa_ocupacao = {}
        freq_rows = []

        conn = get_connection()
        try:
            with conn.cursor() as cur:
                if escopo in ("geral", "alunos"):
                    cur.execute("""
                        SELECT a.id, a.nome,
                               COALESCE(NULLIF(btrim(a.email), ''), '') AS email,
                               COALESCE(NULLIF(btrim(a.telefone), ''), 'Não informado') AS telefone,
                               COALESCE(
                                   (SELECT p.nome FROM public.aluno_planos ap
                                    JOIN public.planos p ON p.id = ap.plano_id
                                    WHERE ap.aluno_id = a.id AND ap.situacao = 'ativo'
                                    ORDER BY ap.id DESC LIMIT 1),
                                   'Sem plano ativo'
                               ) AS plano_atual,
                               (SELECT COUNT(*) FROM public.turmas_aluno ta
                                WHERE ta.aluno_id = a.id AND COALESCE(ta.ativo, TRUE) = TRUE) AS qtd_turmas
                        FROM public.alunos a
                        ORDER BY a.nome
                    """)
                    alunos_rows = [dict(r) for r in (cur.fetchall() or [])]

                if escopo in ("geral", "turmas"):
                    cur.execute("""
                        SELECT turma_id, COUNT(DISTINCT aluno_id) AS matriculados
                        FROM public.turmas_aluno
                        WHERE COALESCE(ativo, TRUE) = TRUE
                        GROUP BY turma_id
                    """)
                    mapa_ocupacao = {r["turma_id"]: int(r["matriculados"] or 0) for r in (cur.fetchall() or [])}

                if escopo in ("geral", "frequencia"):
                    cur.execute("""
                        SELECT a.nome AS aluno_nome,
                               COALESCE(SUM(CASE WHEN f.presente = TRUE THEN 1 ELSE 0 END), 0) AS presencas,
                               COALESCE(SUM(CASE WHEN f.presente = FALSE THEN 1 ELSE 0 END), 0) AS faltas,
                               COUNT(*) AS total_registros
                        FROM public.frequencias f
                        JOIN public.alunos a ON a.id = f.aluno_id
                        WHERE (%s IS NULL OR f.data_presenca >= %s)
                        GROUP BY a.id, a.nome
                        ORDER BY SUM(CASE WHEN f.presente = FALSE THEN 1 ELSE 0 END) DESC, a.nome ASC
                    """, (data_corte, data_corte))
                    freq_rows = [dict(r) for r in (cur.fetchall() or [])]
        finally:
            conn.close()

        turmas_ativas = TurmasModel.listar_turmas(apenas_ativas=True) if escopo in ("geral", "turmas") else []
        if escopo in ("geral", "financeiro"):
            res_fin = resumo_financeiro(inicio_mes)
            mensalidades = FinanceiroModel.listar_mensalidades(
                primeiro_dia_outro_mes(inicio_mes, -2),
                primeiro_dia_outro_mes(inicio_mes, 2),
                None,
                None,
            )
            kpis_fin = _extrair_kpis_financeiros(res_fin, mensalidades)
        else:
            mensalidades = []
            kpis_fin = {}

        total_alunos = len(alunos_rows)
        alunos_com_plano = sum(1 for r in alunos_rows if r["plano_atual"] != "Sem plano ativo")
        alunos_sem_plano = total_alunos - alunos_com_plano

        total_turmas = len(turmas_ativas)
        total_matriculas_ativas = sum(mapa_ocupacao.values())

        total_presencas = sum(int(r["presencas"] or 0) for r in freq_rows)
        total_faltas = sum(int(r["faltas"] or 0) for r in freq_rows)
        total_chamadas = total_presencas + total_faltas
        taxa_presenca = round((total_presencas / total_chamadas) * 100) if total_chamadas > 0 else 0

        receita_prevista = float(kpis_fin.get("receita_prevista") or 0)
        receita_realizada = float(kpis_fin.get("receita_realizada") or 0)
        a_receber = float(kpis_fin.get("a_receber") or 0)
        inadimplencia = float(kpis_fin.get("inadimplencia") or 0)

        indicadores = []
        if escopo in ("geral", "alunos"):
            indicadores.append({
                "rotulo": "Total de Alunos",
                "valor": str(total_alunos),
                "detalhe": f"{alunos_com_plano} com plano · {alunos_sem_plano} sem plano",
                "destaque": "positivo" if total_alunos > 0 else "neutro",
            })
        if escopo in ("geral", "turmas"):
            indicadores.append({
                "rotulo": "Turmas Ativas",
                "valor": str(total_turmas),
                "detalhe": f"{total_matriculas_ativas} matrícula(s) ativa(s)",
                "destaque": "neutro",
            })
        if escopo in ("geral", "frequencia"):
            indicadores.append({
                "rotulo": "Taxa de Presença",
                "valor": f"{taxa_presenca}%",
                "detalhe": f"{total_presencas} presença(s) · {total_faltas} falta(s)",
                "destaque": "positivo" if taxa_presenca >= 75 else ("alerta" if total_chamadas > 0 else "neutro"),
            })
        if escopo in ("geral", "financeiro"):
            indicadores.append({
                "rotulo": "Receita Recebida (Mês)",
                "valor": _formatar_moeda(receita_realizada),
                "detalhe": f"Previsto: {_formatar_moeda(receita_prevista)}",
                "destaque": "positivo",
            })
            indicadores.append({
                "rotulo": "Em Aberto / Atraso",
                "valor": _formatar_moeda(a_receber),
                "detalhe": f"Vencido: {_formatar_moeda(inadimplencia)}",
                "destaque": "alerta" if inadimplencia > 0 else "neutro",
            })

        secoes = []
        if escopo in ("geral", "alunos"):
            secoes.append({
                "titulo": "Alunos Cadastrados e Situação de Planos",
                "colunas": ["Aluno", "Telefone", "Plano Atual", "Turmas"],
                "linhas": [
                    [
                        r["nome"],
                        r["telefone"],
                        r["plano_atual"],
                        f"{int(r['qtd_turmas'] or 0)} turma(s)",
                    ]
                    for r in alunos_rows[:20]
                ],
                "vazio": "Nenhum aluno cadastrado no estúdio até o momento.",
            })

        if escopo in ("geral", "turmas"):
            secoes.append({
                "titulo": "Turmas Ativas e Ocupação",
                "colunas": ["Turma", "Horário", "Dias / Recorrência", "Ocupação"],
                "linhas": [
                    [
                        t["nome"],
                        f"{t['horario_inicio']} às {t['horario_fim']}",
                        ", ".join(t.get("dias_semana_nomes") or []) or (t.get("tipo_recorrencia") or "Semanal").capitalize(),
                        f"{mapa_ocupacao.get(t['id'], 0)}/{t.get('capacidade_maxima') or 5} vagas",
                    ]
                    for t in turmas_ativas[:20]
                ],
                "vazio": "Nenhuma turma ativa cadastrada no momento.",
            })

        if escopo in ("geral", "frequencia"):
            secoes.append({
                "titulo": f"Frequência e Assiduidade ({periodo_label})",
                "colunas": ["Aluno", "Presenças", "Faltas", "Aproveitamento"],
                "linhas": [
                    [
                        r["aluno_nome"],
                        str(r["presencas"]),
                        str(r["faltas"]),
                        f"{round((int(r['presencas']) / max(1, int(r['total_registros']))) * 100)}%",
                    ]
                    for r in freq_rows[:20]
                ],
                "vazio": "Nenhuma chamada registrada neste período.",
            })

        mensalidades_foco_rel = []
        if escopo in ("geral", "financeiro"):
            mensalidades_foco = [
                m for m in mensalidades
                if m.get("status_pagamento") in ("vencido", "pendente", "parcial")
            ] or mensalidades[:15]
            mensalidades_foco_rel = mensalidades_foco
            traducao_status = {
                "pago": "Pago",
                "pendente": "Em aberto",
                "vencido": "Em atraso",
                "parcial": "Pago parcial",
            }
            secoes.append({
                "titulo": "Mensalidades em Destaque (Abertas / Recentes)",
                "colunas": ["Aluno", "Plano", "Vencimento", "Valor", "Situação"],
                "linhas": [
                    [
                        m.get("aluno_nome") or "Aluno",
                        m.get("plano_nome") or "Plano",
                        _formatar_data_br(m.get("vencimento")),
                        _formatar_moeda(m.get("valor")),
                        traducao_status.get(m.get("status_pagamento"), m.get("status_pagamento") or "Em aberto"),
                    ]
                    for m in mensalidades_foco[:20]
                ],
                "vazio": "Nenhuma mensalidade encontrada para o período.",
            })

        dados_interativos = {}
        if escopo in ("geral", "alunos") and alunos_rows:
            dados_interativos["alunos"] = [
                {
                    "id": r.get("id"),
                    "nome": r.get("nome") or "",
                    "email": r.get("email") or "",
                    "telefone": "" if r.get("telefone") == "Não informado" else (r.get("telefone") or ""),
                }
                for r in alunos_rows[:50]
                if r.get("id") is not None
            ]
        if escopo in ("geral", "turmas") and turmas_ativas:
            dados_interativos["aulas"] = [
                _normalizar_aula_consulta(t, data_fallback=hoje_sp.isoformat())
                for t in turmas_ativas[:50]
                if t.get("id") is not None
            ]
        if escopo in ("geral", "financeiro") and mensalidades_foco_rel:
            mens_rel = [_normalizar_mensalidade_consulta(m) for m in mensalidades_foco_rel[:30] if m.get("id") is not None]
            if mens_rel:
                dados_interativos["mensalidades"] = mens_rel

        relatorio = {
            "titulo": titulos[escopo],
            "escopo": escopo,
            "periodo_label": periodo_label,
            "gerado_em": agora_sp.strftime("%d/%m/%Y às %H:%M"),
            "indicadores": indicadores,
            "secoes": secoes,
            **({"dados_interativos": dados_interativos} if dados_interativos else {}),
        }

        resumo_texto = (
            f"Aqui está o {titulos[escopo]} ({periodo_label}). "
            f"Você pode conferir os indicadores e tabelas no painel abaixo ou clicar em 'Imprimir / Salvar em PDF'."
        )
        return {
            "mensagem": resumo_texto,
            "relatorio": _serializar_json_seguro(relatorio),
        }

    @staticmethod
    def _executar_com_savepoint(cursor, nome_sp, fn):
        cursor.execute(f"SAVEPOINT {nome_sp}")
        try:
            res = fn()
            cursor.execute(f"RELEASE SAVEPOINT {nome_sp}")
            return True, res, None
        except Exception as err:
            cursor.execute(f"ROLLBACK TO SAVEPOINT {nome_sp}")
            cursor.execute(f"RELEASE SAVEPOINT {nome_sp}")
            return False, None, str(err)

    @staticmethod
    def _criar_turma_no_cursor(cursor, dados, usuario_id):
        h_ini = normalizar_horario(dados.get("horario_inicio"), "horário de início")
        h_fim = calcular_horario_fim_padrao(h_ini, dados.get("horario_fim"))
        hoje_sp = datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()
        d_ini = normalizar_data(dados.get("data_inicio") or hoje_sp, "data de início", obrigatorio=True)
        d_fim = normalizar_data(dados.get("data_fim"), "data de fim", obrigatorio=False)
        dias = normalizar_dias_semana(dados.get("dias_semana")) if dados.get("dias_semana") else None
        tipo_rec = (dados.get("tipo_recorrencia") or "semanal").lower()
        if tipo_rec not in ("semanal", "diaria", "mensal", "pontual"):
            tipo_rec = "semanal"
        if tipo_rec == "semanal" and not dias:
            dias = [d_ini.weekday()]
        dados_turma = {
            "nome": (dados.get("nome") or f"Turma {h_ini.strftime('%H:%M')}").strip(),
            "usuario_id": usuario_id,
            "horario_inicio": h_ini,
            "horario_fim": h_fim,
            "tipo_recorrencia": tipo_rec,
            "dias_semana": dias,
            "dia_mes": dados.get("dia_mes"),
            "data_inicio": d_ini,
            "data_fim": d_fim,
            "capacidade_maxima": CAPACIDADE_PADRAO_TURMA,
            "ativo": True,
        }
        TurmasModel._verificar_conflito_cursor(cursor, dados_turma)
        cursor.execute(
            """
            INSERT INTO public.turmas (
                nome, usuario_id, horario_inicio, horario_fim,
                tipo_recorrencia, dias_semana, dia_mes,
                data_inicio, data_fim, capacidade_maxima, ativo, created_by
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id, nome, usuario_id, horario_inicio, horario_fim,
                      tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim,
                      capacidade_maxima, ativo, created_by, updated_by, created_at, updated_at
            """,
            (
                dados_turma["nome"],
                usuario_id,
                h_ini,
                h_fim,
                tipo_rec,
                dias,
                dados_turma["dia_mes"],
                d_ini,
                d_fim,
                CAPACIDADE_PADRAO_TURMA,
                True,
                usuario_id,
            ),
        )
        return _serializar_turma(cursor.fetchone())

    @staticmethod
    def _remover_aluno_no_cursor(cursor, aluno_id, usuario_id):
        cursor.execute("SELECT id, nome, email, telefone FROM public.alunos WHERE id = %s FOR UPDATE", (aluno_id,))
        aluno = cursor.fetchone()
        if not aluno:
            raise ConsultorError("O aluno solicitado não foi encontrado para remoção.", 404)
        AuditoriaModel.registrar_no_cursor(
            cursor=cursor,
            entidade="aluno",
            acao="exclusao",
            entidade_id=aluno_id,
            titulo=aluno.get("nome") or f"Aluno #{aluno_id}",
            subtitulo=aluno.get("email") or aluno.get("telefone") or "",
            usuario_id=usuario_id,
        )
        cursor.execute(
            "DELETE FROM automacoes.cobranca_envios WHERE mensalidade_id IN (SELECT id FROM public.mensalidades WHERE aluno_id = %s)",
            (aluno_id,),
        )
        cursor.execute("DELETE FROM public.pagamento_mensalidades WHERE aluno_id = %s", (aluno_id,))
        cursor.execute("DELETE FROM public.pagamentos WHERE aluno_id = %s", (aluno_id,))
        cursor.execute("DELETE FROM public.mensalidades WHERE aluno_id = %s", (aluno_id,))
        cursor.execute("DELETE FROM public.aluno_planos WHERE aluno_id = %s", (aluno_id,))
        cursor.execute("DELETE FROM public.avaliacoes_alunos WHERE aluno_id = %s", (aluno_id,))
        cursor.execute("DELETE FROM public.turmas_aluno WHERE aluno_id = %s", (aluno_id,))
        cursor.execute("DELETE FROM public.frequencias WHERE aluno_id = %s", (aluno_id,))
        cursor.execute("DELETE FROM public.alunos WHERE id = %s", (aluno_id,))
        return aluno["nome"]

    @staticmethod
    def _confirmar_lote(connection, cursor, proposta_id, usuario_id, dados_lote, dados_confirmacao_limpos):
        resumo = {
            "alunos_cadastrados": [],
            "alunos_atualizados": [],
            "alunos_removidos": [],
            "turmas_criadas": [],
            "turmas_atualizadas": [],
            "turmas_removidas": [],
            "matriculas_realizadas": [],
            "planos_vinculados": [],
            "pagamentos_registrados": [],
            "conflitos": [],
        }
        mapa_alunos = {}
        mapa_turmas_nome = {}
        mapa_turmas_hora = {}
        sp_seq = 0

        def next_sp():
            nonlocal sp_seq
            sp_seq += 1
            return f"sp_lote_{sp_seq}"

        # 1. Cadastrar alunos em lote
        for aluno in dados_lote.get("alunos_cadastrar") or []:
            email_val = (aluno.get("email") or "").strip().lower()
            tel_val = (aluno.get("telefone") or "").strip()
            nome_val = (aluno.get("nome") or "").strip()
            if not nome_val:
                continue

            def _op_cad(a_nome=nome_val, a_tel=tel_val, a_email=email_val):
                if a_email or a_tel:
                    cursor.execute("""
                        SELECT id, nome FROM public.alunos
                        WHERE (%s <> '' AND lower(btrim(email)) = %s)
                           OR (%s <> '' AND regexp_replace(COALESCE(telefone, ''), '[^0-9]', '', 'g') = %s)
                        LIMIT 1
                    """, (a_email, a_email, a_tel, a_tel))
                    existente = cursor.fetchone()
                    if existente is not None:
                        raise ConsultorError(f"Aluno '{a_nome}' já possui e-mail ou telefone cadastrado.")
                aid = AlunosModel.criar_aluno_no_cursor(
                    cursor, a_nome, a_tel or None, a_email or None, usuario_id
                )
                return {"id": aid, "nome": a_nome, "email": a_email, "telefone": a_tel}

            ok, criado, err_msg = ConsultorModel._executar_com_savepoint(cursor, next_sp(), _op_cad)
            if ok:
                resumo["alunos_cadastrados"].append(criado)
                mapa_alunos[nome_val.lower()] = criado
            else:
                resumo["conflitos"].append(err_msg)

        # 2. Atualizar alunos em lote
        for item in dados_lote.get("alunos_atualizar") or []:
            nome_atual = (item.get("nome_atual") or "").strip()

            def _op_upd_aluno(it=item, n_atual=nome_atual):
                aid = it.get("aluno_id")
                if not aid and n_atual:
                    cursor.execute("SELECT id FROM public.alunos WHERE nome ILIKE %s LIMIT 1", (f"%{n_atual}%",))
                    row = cursor.fetchone()
                    aid = row["id"] if row else None
                if not aid:
                    raise ConsultorError(f"Aluno '{n_atual}' não encontrado para alteração.")
                cursor.execute("""
                    UPDATE public.alunos
                    SET nome = COALESCE(%s, nome),
                        telefone = COALESCE(%s, telefone),
                        email = COALESCE(%s, email),
                        updated_by = %s
                    WHERE id = %s
                    RETURNING id, nome, email, telefone
                """, (it.get("novo_nome"), it.get("novo_telefone"), it.get("novo_email"), usuario_id, aid))
                upd = cursor.fetchone()
                if not upd:
                    raise ConsultorError(f"Aluno '{n_atual}' não encontrado.")
                return dict(upd)

            ok, atualizado, err_msg = ConsultorModel._executar_com_savepoint(cursor, next_sp(), _op_upd_aluno)
            if ok:
                resumo["alunos_atualizados"].append(atualizado)
                mapa_alunos[atualizado["nome"].strip().lower()] = atualizado
            else:
                resumo["conflitos"].append(err_msg)

        # 3. Criar turmas em lote
        for t_item in dados_lote.get("turmas_criar") or []:
            def _op_criar_turma(td=t_item):
                return ConsultorModel._criar_turma_no_cursor(cursor, td, usuario_id)

            ok, nova_t, err_msg = ConsultorModel._executar_com_savepoint(cursor, next_sp(), _op_criar_turma)
            if ok and nova_t:
                resumo["turmas_criadas"].append(nova_t)
                mapa_turmas_nome[nova_t["nome"].strip().lower()] = nova_t
                if nova_t.get("horario_inicio"):
                    mapa_turmas_hora[nova_t["horario_inicio"]] = nova_t
            else:
                resumo["conflitos"].append(f"Turma '{t_item.get('nome') or ''}': {err_msg}")

        # 4. Atualizar turmas em lote
        for tu_item in dados_lote.get("turmas_atualizar") or []:
            def _op_upd_turma(tu=tu_item):
                tid = tu.get("turma_id")
                if not tid and tu.get("nome_atual"):
                    cursor.execute("SELECT id FROM public.turmas WHERE ativo = TRUE AND nome ILIKE %s LIMIT 1", (f"%{tu['nome_atual']}%",))
                    r = cursor.fetchone()
                    tid = r["id"] if r else None
                if not tid:
                    raise ConsultorError(f"Turma '{tu.get('nome_atual') or ''}' não encontrada para alteração.")
                cursor.execute("""
                    SELECT id, nome, usuario_id, horario_inicio, horario_fim, tipo_recorrencia,
                           dias_semana, dia_mes, data_inicio, data_fim, capacidade_maxima, ativo
                    FROM public.turmas WHERE id = %s FOR UPDATE
                """, (tid,))
                atual = cursor.fetchone()
                if not atual:
                    raise ConsultorError(f"Turma '{tu.get('nome_atual') or ''}' não encontrada.")
                nome_final = tu.get("novo_nome") or atual["nome"]
                h_ini = normalizar_horario(tu.get("horario_inicio") or atual["horario_inicio"], "horário de início")
                if tu.get("horario_fim"):
                    h_fim = normalizar_horario(tu["horario_fim"], "horário de fim")
                elif tu.get("horario_inicio"):
                    h_fim = calcular_horario_fim_padrao(h_ini, None)
                else:
                    h_fim = normalizar_horario(atual["horario_fim"], "horário de fim")
                dias = normalizar_dias_semana(tu["dias_semana"]) if tu.get("dias_semana") is not None else atual.get("dias_semana")
                d_ini = normalizar_data(atual.get("data_inicio"), "data de início", obrigatorio=True)
                d_fim = normalizar_data(atual.get("data_fim"), "data de fim", obrigatorio=False)
                dados_t = {
                    "nome": nome_final,
                    "usuario_id": atual.get("usuario_id") or usuario_id,
                    "horario_inicio": h_ini,
                    "horario_fim": h_fim,
                    "tipo_recorrencia": atual.get("tipo_recorrencia") or "semanal",
                    "dias_semana": dias,
                    "dia_mes": atual.get("dia_mes"),
                    "data_inicio": d_ini,
                    "data_fim": d_fim,
                    "capacidade_maxima": CAPACIDADE_PADRAO_TURMA,
                    "ativo": True,
                }
                TurmasModel._verificar_conflito_cursor(cursor, dados_t, ignorar_turma_id=tid)
                cursor.execute("""
                    UPDATE public.turmas
                    SET nome = %s, horario_inicio = %s, horario_fim = %s, dias_semana = %s,
                        updated_by = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s
                    RETURNING id, nome, usuario_id, horario_inicio, horario_fim,
                              tipo_recorrencia, dias_semana, dia_mes, data_inicio, data_fim,
                              capacidade_maxima, ativo, created_by, updated_by, created_at, updated_at
                """, (nome_final, h_ini, h_fim, dias, usuario_id, tid))
                return _serializar_turma(cursor.fetchone())

            ok, t_upd, err_msg = ConsultorModel._executar_com_savepoint(cursor, next_sp(), _op_upd_turma)
            if ok and t_upd:
                resumo["turmas_atualizadas"].append(t_upd)
            else:
                resumo["conflitos"].append(err_msg)

        # 5. Matricular alunos em turmas/aulas (inclui alunos criados no passo 1 e turmas criadas no passo 3)
        hoje_sp = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
        for mat in dados_lote.get("matriculas") or []:
            def _op_mat(m=mat):
                aluno_nome = (m.get("aluno_nome") or "").strip()
                aluno_id = m.get("aluno_id")
                if not aluno_id and aluno_nome:
                    if aluno_nome.lower() in mapa_alunos:
                        aluno_id = mapa_alunos[aluno_nome.lower()]["id"]
                    else:
                        cursor.execute("SELECT id, nome FROM public.alunos WHERE lower(btrim(nome)) = %s LIMIT 1", (aluno_nome.lower(),))
                        r_aluno = cursor.fetchone()
                        if not r_aluno:
                            cursor.execute("SELECT id, nome FROM public.alunos WHERE nome ILIKE %s LIMIT 1", (f"%{aluno_nome}%",))
                            r_aluno = cursor.fetchone()
                        if r_aluno:
                            aluno_id = r_aluno["id"]
                            aluno_nome = r_aluno["nome"]
                if not aluno_id:
                    raise ConsultorError(f"Não foi possível localizar o aluno '{aluno_nome}' para matrícula.")

                turma_id = m.get("turma_id")
                turma_nome = (m.get("turma_nome") or "").strip()
                horario_ini = (m.get("horario_inicio") or "").strip()
                if not turma_id:
                    if turma_nome and turma_nome.lower() in mapa_turmas_nome:
                        turma_id = mapa_turmas_nome[turma_nome.lower()]["id"]
                    elif horario_ini and horario_ini in mapa_turmas_hora:
                        turma_id = mapa_turmas_hora[horario_ini]["id"]
                if not turma_id and turma_nome:
                    cursor.execute("SELECT id FROM public.turmas WHERE ativo = TRUE AND lower(btrim(nome)) = %s LIMIT 1", (turma_nome.lower(),))
                    r_t = cursor.fetchone()
                    if r_t:
                        turma_id = r_t["id"]
                if not turma_id and horario_ini:
                    cursor.execute("SELECT id FROM public.turmas WHERE ativo = TRUE AND to_char(horario_inicio, 'HH24:MI') = %s LIMIT 1", (horario_ini,))
                    r_t = cursor.fetchone()
                    if r_t:
                        turma_id = r_t["id"]
                if not turma_id and horario_ini:
                    turma_nova = ConsultorModel._criar_turma_no_cursor(cursor, {
                        "nome": turma_nome or f"Turma {horario_ini}",
                        "horario_inicio": horario_ini,
                        "dias_semana": m.get("dias_semana"),
                        "tipo_recorrencia": m.get("tipo_recorrencia") or "semanal",
                        "data_inicio": m.get("data_inicio") or hoje_sp.isoformat(),
                    }, usuario_id)
                    resumo["turmas_criadas"].append(turma_nova)
                    mapa_turmas_nome[turma_nova["nome"].strip().lower()] = turma_nova
                    if turma_nova.get("horario_inicio"):
                        mapa_turmas_hora[turma_nova["horario_inicio"]] = turma_nova
                    turma_id = turma_nova["id"]

                if not turma_id:
                    raise ConsultorError(f"Turma '{turma_nome or horario_ini}' não localizada para matricular {aluno_nome}.")

                cursor.execute("""
                    SELECT id, nome, horario_inicio, horario_fim, tipo_recorrencia,
                           dias_semana, dia_mes, data_inicio, data_fim, capacidade_maxima, ativo
                    FROM public.turmas WHERE id = %s FOR UPDATE
                """, (turma_id,))
                turma_row = cursor.fetchone()
                if not turma_row:
                    raise ConsultorError(f"Turma para {aluno_nome} não encontrada.")

                cursor.execute("""
                    SELECT id FROM public.turmas_aluno
                    WHERE turma_id = %s AND aluno_id = %s AND ativo = TRUE
                    LIMIT 1
                """, (turma_id, aluno_id))
                if cursor.fetchone() is not None:
                    raise MatriculaDuplicadaTurmaError(f"{aluno_nome} já está matriculado(a) em {turma_row['nome']}.")

                tipo_rec_v = (m.get("tipo_recorrencia") or "semanal").lower()
                if tipo_rec_v not in ("diaria", "semanal", "mensal", "pontual", "reposicao", "avulsa"):
                    tipo_rec_v = "semanal"
                d_ini_v = normalizar_data(m.get("data_inicio") or hoje_sp.isoformat(), "data_inicio", obrigatorio=False) or hoje_sp
                dias_v = m.get("dias_semana")
                if dias_v is None and tipo_rec_v == "semanal":
                    dias_v = turma_row.get("dias_semana") or [d_ini_v.weekday()]
                elif dias_v is not None:
                    dias_v = normalizar_dias_semana(dias_v)
                dia_mes_v = turma_row.get("dia_mes") or d_ini_v.day if tipo_rec_v == "mensal" else None
                novo_vinculo = {
                    "turma_id": turma_id,
                    "aluno_id": aluno_id,
                    "tipo_recorrencia": tipo_rec_v,
                    "dias_semana": dias_v,
                    "dia_mes": dia_mes_v,
                    "data_inicio": d_ini_v,
                    "data_fim": None,
                    "ativo": True,
                }
                TurmasAlunoModel._validar_capacidade_cursor(cursor, turma_row, novo_vinculo)
                cursor.execute("""
                    INSERT INTO public.turmas_aluno (
                        turma_id, aluno_id, tipo_recorrencia, dias_semana,
                        dia_mes, data_inicio, data_fim, ativo, created_by
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, turma_id, aluno_id, tipo_recorrencia, dias_semana,
                              dia_mes, data_inicio, data_fim, ativo, created_by, updated_by,
                              created_at, updated_at
                """, (turma_id, aluno_id, tipo_rec_v, dias_v, dia_mes_v, d_ini_v, None, True, usuario_id))
                vinculo = _serializar_vinculo(cursor.fetchone())
                vinculo["aluno_nome"] = aluno_nome
                vinculo["turma_nome"] = turma_row["nome"]
                return vinculo

            ok, vinc, err_msg = ConsultorModel._executar_com_savepoint(cursor, next_sp(), _op_mat)
            if ok and vinc:
                resumo["matriculas_realizadas"].append(vinc)
            else:
                resumo["conflitos"].append(err_msg)

        # 6. Remover alunos e turmas em lote
        for rem_a in dados_lote.get("alunos_remover") or []:
            def _op_rem_a(ra=rem_a):
                aid = ra.get("aluno_id")
                nome_a = (ra.get("aluno_nome") or "").strip()
                if not aid and nome_a:
                    cursor.execute("SELECT id FROM public.alunos WHERE nome ILIKE %s LIMIT 1", (f"%{nome_a}%",))
                    r = cursor.fetchone()
                    aid = r["id"] if r else None
                if not aid:
                    raise ConsultorError(f"Aluno '{nome_a}' não encontrado para remoção.")
                return ConsultorModel._remover_aluno_no_cursor(cursor, aid, usuario_id)

            ok, nome_rem, err_msg = ConsultorModel._executar_com_savepoint(cursor, next_sp(), _op_rem_a)
            if ok:
                resumo["alunos_removidos"].append(nome_rem)
            else:
                resumo["conflitos"].append(err_msg)

        for rem_t in dados_lote.get("turmas_remover") or []:
            def _op_rem_t(rt=rem_t):
                tid = rt.get("turma_id")
                nome_t = (rt.get("turma_nome") or "").strip()
                if not tid and nome_t:
                    cursor.execute("SELECT id FROM public.turmas WHERE ativo = TRUE AND nome ILIKE %s LIMIT 1", (f"%{nome_t}%",))
                    r = cursor.fetchone()
                    tid = r["id"] if r else None
                if not tid:
                    raise ConsultorError(f"Turma '{nome_t}' não encontrada para remoção.")
                cursor.execute("SELECT id, nome, horario_inicio, horario_fim FROM public.turmas WHERE id = %s FOR UPDATE", (tid,))
                t_row = cursor.fetchone()
                if not t_row:
                    raise ConsultorError(f"Turma '{nome_t}' não encontrada.")
                ini = str(t_row.get("horario_inicio") or "")[:5]
                fim = str(t_row.get("horario_fim") or "")[:5]
                AuditoriaModel.registrar_no_cursor(
                    cursor=cursor,
                    entidade="turma",
                    acao="exclusao",
                    entidade_id=tid,
                    titulo=t_row["nome"],
                    subtitulo=f"{ini} - {fim}" if ini and fim else "",
                    usuario_id=usuario_id,
                )
                cursor.execute("DELETE FROM public.turmas WHERE id = %s", (tid,))
                return t_row["nome"]

            ok, t_rem, err_msg = ConsultorModel._executar_com_savepoint(cursor, next_sp(), _op_rem_t)
            if ok:
                resumo["turmas_removidas"].append(t_rem)
            else:
                resumo["conflitos"].append(err_msg)

        # 7. Se houver operações financeiras no lote, faz commit da parte estrutural antes
        #    para que FinanceiroService (conexão própria) enxergue alunos recém-criados.
        planos_lista = dados_lote.get("planos_vincular") or []
        pags_lista = dados_lote.get("pagamentos_registrar") or []
        if planos_lista or pags_lista:
            connection.commit()

            for p_item in planos_lista:
                aluno_nome = (p_item.get("aluno_nome") or "").strip()
                aid = p_item.get("aluno_id") or (mapa_alunos.get(aluno_nome.lower()) or {}).get("id")
                if not aid and aluno_nome:
                    cands = AlunosModel.buscar_alunos_por_nome(aluno_nome) or []
                    aid = cands[0]["id"] if cands else None
                pid = p_item.get("plano_id")
                if not pid and p_item.get("plano_nome"):
                    p_nome = p_item["plano_nome"].strip().lower()
                    for pl in FinanceiroModel.listar_planos():
                        if pl.get("ativo", True) and p_nome in (pl.get("nome") or "").lower():
                            pid = pl["id"]
                            break
                if not aid or not pid:
                    resumo["conflitos"].append(f"Vínculo de plano para '{aluno_nome}': aluno ou plano não encontrado.")
                    continue
                try:
                    contrato = FinanceiroService.contratar_aluno(aid, {
                        "plano_id": pid,
                        "dia_vencimento": int(p_item.get("dia_vencimento") or 10),
                        "inicio_em": p_item.get("inicio_em") or date(hoje_sp.year, hoje_sp.month, 1).isoformat(),
                    })
                    resumo["planos_vinculados"].append({
                        "aluno_nome": aluno_nome,
                        "plano_nome": p_item.get("plano_nome"),
                        "contrato": _serializar_json_seguro(contrato),
                    })
                except (RecursoNaoEncontrado, ContratoSobreposto, ValueError, ErroFinanceiro) as err:
                    resumo["conflitos"].append(f"Plano para '{aluno_nome}': {err}")

            for pg_item in pags_lista:
                aluno_nome = (pg_item.get("aluno_nome") or "").strip()
                aid = pg_item.get("aluno_id") or (mapa_alunos.get(aluno_nome.lower()) or {}).get("id")
                mid = pg_item.get("mensalidade_id")
                valor = pg_item.get("valor")
                if not aid or not mid or not valor:
                    resumo["conflitos"].append(f"Pagamento de '{aluno_nome}': mensalidade em aberto não encontrada.")
                    continue
                try:
                    recibo = FinanceiroService.registrar_pagamento_service(aid, {
                        "meio": pg_item.get("meio") or "pix",
                        "valor_informado": str(valor),
                        "mensalidades": [{"mensalidade_id": int(mid), "valor_alocado": str(valor)}],
                        "observacao": pg_item.get("observacao") or "Registrado via FluirIA",
                    }, usuario_id)
                    resumo["pagamentos_registrados"].append({
                        "aluno_nome": aluno_nome,
                        "valor": valor,
                        "recibo": _serializar_json_seguro(recibo),
                    })
                except (ErroFinanceiro, ValueError) as err:
                    resumo["conflitos"].append(f"Pagamento de '{aluno_nome}': {err}")

        # Monta mensagem humana consolidada
        sucessos_txt = []
        if resumo["alunos_cadastrados"]:
            sucessos_txt.append(f"{len(resumo['alunos_cadastrados'])} aluno(s) cadastrado(s)")
        if resumo["alunos_atualizados"]:
            sucessos_txt.append(f"{len(resumo['alunos_atualizados'])} aluno(s) atualizado(s)")
        if resumo["alunos_removidos"]:
            sucessos_txt.append(f"{len(resumo['alunos_removidos'])} aluno(s) removido(s)")
        if resumo["turmas_criadas"]:
            sucessos_txt.append(f"{len(resumo['turmas_criadas'])} turma(s) criada(s)")
        if resumo["turmas_atualizadas"]:
            sucessos_txt.append(f"{len(resumo['turmas_atualizadas'])} turma(s) alterada(s)")
        if resumo["turmas_removidas"]:
            sucessos_txt.append(f"{len(resumo['turmas_removidas'])} turma(s) removida(s)")
        if resumo["matriculas_realizadas"]:
            sucessos_txt.append(f"{len(resumo['matriculas_realizadas'])} matrícula(s) realizada(s)")
        if resumo["planos_vinculados"]:
            sucessos_txt.append(f"{len(resumo['planos_vinculados'])} plano(s) vinculado(s)")
        if resumo["pagamentos_registrados"]:
            sucessos_txt.append(f"{len(resumo['pagamentos_registrados'])} pagamento(s) registrado(s)")

        if sucessos_txt:
            msg = "Operação concluída com sucesso: " + ", ".join(sucessos_txt) + "."
        else:
            msg = "Nenhum item do lote pôde ser concluído devido aos conflitos abaixo."

        if resumo["conflitos"]:
            avisos = "\n".join(f"• {c}" for c in resumo["conflitos"][:10])
            msg += f"\n\nAlguns itens não puderam ser processados e foram ignorados:\n{avisos}"

        return {"mensagem": msg, **resumo}

    @staticmethod
    def confirmar(proposta_id, usuario_id, dados_confirmacao):
        dados_confirmacao_limpos = _serializar_json_seguro(dados_confirmacao)
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", (7331102026,))
                cursor.execute("""
                    SELECT id, tipo_acao, alunos, dados_proposta, explicacao_humana, expira_em, resultado, dados_confirmados
                    FROM public.consultor_propostas
                    WHERE id = %s AND usuario_id = %s FOR UPDATE
                """, (proposta_id, usuario_id))
                proposta = cursor.fetchone()
                if proposta is None:
                    raise ConsultorError("Proposta não encontrada para este usuário.", 404)
                if proposta["resultado"] is not None:
                    if proposta.get("dados_confirmados") != dados_confirmacao_limpos:
                        raise ConsultorError("Esta proposta já foi confirmada com outros dados.", 409)
                    connection.commit()
                    return proposta["resultado"]
                if proposta["expira_em"] <= datetime.now(timezone.utc):
                    raise ConsultorError("A proposta expirou. Envie a solicitação novamente.", 410)

                cursor.execute("SELECT id, perfil FROM public.usuarios WHERE id = %s AND ativo = true FOR SHARE", (usuario_id,))
                usuario_row = cursor.fetchone()
                if usuario_row is None:
                    raise ConsultorError("Seu usuário não tem acesso à FluirIA.", 403)

                tipo_acao = proposta.get("tipo_acao") or "cadastrar_alunos"
                perfil_atual = usuario_row.get("perfil")
                dados_prop = proposta.get("dados_proposta") or {}
                if perfil_atual == "professor":
                    tipo_rel = str(dados_prop.get("tipo_relatorio") or "geral").strip().lower()
                    if (
                        tipo_acao in ("consultar_financeiro", "vincular_plano", "registrar_pagamento")
                        or (tipo_acao == "gerar_relatorio" and tipo_rel not in ("turmas", "frequencia"))
                        or (
                            tipo_acao in ("executar_lote", "matricular_alunos")
                            and any(dados_prop.get(k) for k in ("planos_vincular", "pagamentos_registrar"))
                        )
                    ):
                        raise ConsultorError("Seu perfil de professor não tem acesso às informações financeiras do estúdio.", 403)
                if perfil_atual == "dev" and (
                    tipo_acao == "criar_turma"
                    or (
                        tipo_acao in ("executar_lote", "matricular_alunos")
                        and any(dados_prop.get(k) for k in ("turmas_criar", "turmas"))
                    )
                ):
                    raise ConsultorError("Contas técnicas não podem ser definidas como professoras de turma.", 403)
                resultado = {}

                if tipo_acao == "cadastrar_alunos":
                    alunos = dados_confirmacao_limpos if isinstance(dados_confirmacao_limpos, list) else (
                        dados_confirmacao_limpos.get("alunos") if isinstance(dados_confirmacao_limpos, dict) else proposta["alunos"]
                    )
                    if len(alunos) > len(proposta["alunos"]):
                        raise ConsultorError("A lista confirmada não pode conter mais alunos que a proposta.")

                    if len(alunos) == 1:
                        aluno = alunos[0]
                        email_val = (aluno.get("email") or "").strip().lower()
                        tel_val = (aluno.get("telefone") or "").strip()
                        if email_val or tel_val:
                            cursor.execute("""
                                SELECT id FROM public.alunos
                                WHERE (%s <> '' AND lower(btrim(email)) = %s)
                                   OR (%s <> '' AND regexp_replace(COALESCE(telefone, ''), '[^0-9]', '', 'g') = %s)
                                LIMIT 1
                            """, (email_val, email_val, tel_val, tel_val))
                            if cursor.fetchone() is not None:
                                raise ConsultorError("Um email ou telefone desta lista já está cadastrado. Revise a proposta.", 409)
                        aluno_id = AlunosModel.criar_aluno_no_cursor(
                            cursor, aluno["nome"], tel_val or None, email_val or None, usuario_id
                        )
                        criados = [{"id": aluno_id, **aluno}]
                        resultado = {
                            "mensagem": "1 aluno(a) cadastrado(a) com sucesso no estúdio.",
                            "alunos": criados,
                            "total": 1,
                        }
                    else:
                        criados = []
                        conflitos = []
                        for idx, aluno in enumerate(alunos, 1):
                            email_val = (aluno.get("email") or "").strip().lower()
                            tel_val = (aluno.get("telefone") or "").strip()
                            nome_val = (aluno.get("nome") or "").strip()

                            def _op_cad_unico(a_nome=nome_val, a_tel=tel_val, a_email=email_val, a_raw=aluno):
                                if a_email or a_tel:
                                    cursor.execute("""
                                        SELECT id FROM public.alunos
                                        WHERE (%s <> '' AND lower(btrim(email)) = %s)
                                           OR (%s <> '' AND regexp_replace(COALESCE(telefone, ''), '[^0-9]', '', 'g') = %s)
                                        LIMIT 1
                                    """, (a_email, a_email, a_tel, a_tel))
                                    if cursor.fetchone() is not None:
                                        raise ConsultorError(f"Aluno '{a_nome}' já possui e-mail ou telefone cadastrado.")
                                aid = AlunosModel.criar_aluno_no_cursor(
                                    cursor, a_nome, a_tel or None, a_email or None, usuario_id
                                )
                                return {"id": aid, **a_raw}

                            ok, criado, err_msg = ConsultorModel._executar_com_savepoint(cursor, f"sp_aluno_{idx}", _op_cad_unico)
                            if ok:
                                criados.append(criado)
                            else:
                                conflitos.append(err_msg)

                        if not criados and conflitos:
                            raise ConsultorError(conflitos[0], 409)
                        msg = f"{len(criados)} aluno(s) cadastrado(s) com sucesso no estúdio."
                        if conflitos:
                            msg += "\n\nAlguns alunos já estavam cadastrados e foram ignorados:\n" + "\n".join(f"• {c}" for c in conflitos[:10])
                        resultado = {
                            "mensagem": msg,
                            "alunos": criados,
                            "total": len(criados),
                            "conflitos": conflitos,
                        }

                elif tipo_acao in ("executar_lote", "matricular_alunos"):
                    dados_lote = (
                        dados_confirmacao_limpos.get("dados")
                        if isinstance(dados_confirmacao_limpos, dict) and isinstance(dados_confirmacao_limpos.get("dados"), dict)
                        else (proposta.get("dados_proposta") or {})
                    )
                    resultado = ConsultorModel._confirmar_lote(
                        connection, cursor, proposta_id, usuario_id, dados_lote, dados_confirmacao_limpos
                    )

                elif tipo_acao == "atualizar_aluno":
                    dados = proposta.get("dados_proposta") or {}
                    aluno_id = dados.get("aluno_id")
                    nome = dados.get("novo_nome") or dados.get("nome")
                    telefone = dados.get("novo_telefone") or dados.get("telefone")
                    email = dados.get("novo_email") or dados.get("email")
                    
                    cursor.execute("""
                        UPDATE public.alunos SET nome = COALESCE(%s, nome), telefone = COALESCE(%s, telefone), email = COALESCE(%s, email), updated_by = %s WHERE id = %s RETURNING id, nome, email, telefone
                    """, (nome, telefone, email, usuario_id, aluno_id))
                    atualizado = cursor.fetchone()
                    if not atualizado:
                        raise ConsultorError("O aluno solicitado não foi encontrado para atualização.", 404)
                    resultado = {
                        "mensagem": f"Os dados do aluno {atualizado['nome']} foram atualizados com sucesso.",
                        "aluno": _serializar_json_seguro(dict(atualizado))
                    }

                elif tipo_acao == "remover_aluno":
                    dados = proposta.get("dados_proposta") or {}
                    aluno_id = dados.get("aluno_id")
                    nome_removido = ConsultorModel._remover_aluno_no_cursor(cursor, aluno_id, usuario_id)

                    resultado = {
                        "mensagem": f"O aluno {nome_removido} foi removido com sucesso da lista de alunos.",
                        "removido": True
                    }

                elif tipo_acao in ("consultar_alunos", "consultar_turmas", "consultar_agenda", "consultar_financeiro"):
                    dados_consulta = dict(proposta.get("dados_proposta") or {})
                    if isinstance(dados_confirmacao_limpos, dict) and isinstance(dados_confirmacao_limpos.get("dados"), dict):
                        edits = dados_confirmacao_limpos["dados"]
                        for chave_filtro in ("termo", "data", "horario", "todos_os_dias", "tipo_consulta", "status", "data_formatada"):
                            if chave_filtro in edits:
                                dados_consulta[chave_filtro] = edits[chave_filtro]
                    resultado = ConsultorModel.executar_consulta_estruturada(tipo_acao, dados_consulta, cursor=cursor)

                else:
                    dados = proposta.get("dados_proposta") or {}
                    resultado = ConsultorModel._executar_acao_externa(tipo_acao, dados, usuario_id)

                resultado_seguro = _serializar_json_seguro(resultado)
                cursor.execute("""
                    UPDATE public.consultor_propostas
                    SET resultado = %s, dados_confirmados = %s, confirmado_em = NOW()
                    WHERE id = %s AND usuario_id = %s
                """, (Json(resultado_seguro), Json(dados_confirmacao_limpos), proposta_id, usuario_id))
                connection.commit()
                return resultado_seguro
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
