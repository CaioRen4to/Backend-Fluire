"""Proposal persistence and atomic confirmation, for a single studio."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

from psycopg2.extras import Json

from config.database import get_connection
from models.alunos_model import AlunosModel
from models.turmas_model import (
    TurmasModel,
    ConflitoHorarioTurmaError,
    normalizar_horario,
    calcular_horario_fim_padrao,
    normalizar_data,
    normalizar_dias_semana,
    NOMES_DIAS_SEMANA,
)
from models.turmas_aluno_model import TurmasAlunoModel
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
    def _executar_acao_externa(tipo_acao, dados, usuario_id):
        if tipo_acao == "consultar_turmas":
            termo = (dados.get("termo") or "").strip().lower()
            turmas = TurmasModel.listar_turmas(apenas_ativas=True)
            if termo:
                turmas = [
                    t for t in turmas
                    if termo in (t.get("nome") or "").lower()
                    or termo in (t.get("horario_inicio") or "")
                ]
            if not turmas:
                msg = "Não encontrei nenhuma turma ativa com esse filtro no estúdio." if termo else "Não há turmas ativas cadastradas no momento."
            else:
                linhas = []
                for t in turmas[:15]:
                    dias = ", ".join(t.get("dias_semana_nomes") or []) or t.get("tipo_recorrencia") or "semanal"
                    linhas.append(f"• {t['nome']} ({t['horario_inicio']} às {t['horario_fim']}) — {dias}")
                msg = f"Encontrei {len(turmas)} turma(s) ativa(s) no estúdio:\n" + "\n".join(linhas)
            return {
                "mensagem": msg,
                "turmas": _serializar_json_seguro(turmas[:15]),
                "total": len(turmas),
            }

        if tipo_acao == "consultar_agenda":
            hoje_sp = datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()
            data_str = dados.get("data") or hoje_sp
            try:
                agenda = TurmasAlunoModel.resolver_agenda_por_data(data_str)
            except ValueError as err:
                raise ConsultorError(str(err), 400) from None
            data_br = _formatar_data_br(data_str)
            if not agenda:
                msg = f"Não há turmas ou aulas programadas para a data {data_br}."
            else:
                linhas = []
                for item in agenda:
                    nomes_alunos = [a.get("aluno_nome") or a.get("nome") for a in (item.get("alunos") or [])]
                    lista_str = ", ".join(nomes_alunos) if nomes_alunos else "nenhum aluno matriculado"
                    linhas.append(f"• {item['horario_inicio']} às {item['horario_fim']} — {item['nome']}: {lista_str}")
                msg = f"Agenda do estúdio para {data_br} ({len(agenda)} aula(s)):\n" + "\n".join(linhas)
            return {
                "mensagem": msg,
                "agenda": _serializar_json_seguro(agenda),
                "data": data_str,
                "total": len(agenda),
            }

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

        if tipo_acao == "consultar_financeiro":
            subtipo = dados.get("tipo_consulta") or "mensalidades"
            hoje_sp = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
            inicio_mes = date(hoje_sp.year, hoje_sp.month, 1)

            if subtipo == "planos":
                planos = [p for p in FinanceiroModel.listar_planos() if p.get("ativo", True)]
                if not planos:
                    msg = "Não há planos ativos cadastrados no momento."
                else:
                    linhas = [
                        f"• {p['nome']} ({p['duracao_meses']} mês/meses): {_formatar_moeda(p['valor_ciclo'])}"
                        for p in planos
                    ]
                    msg = f"Planos ativos do estúdio ({len(planos)}):\n" + "\n".join(linhas)
                return {"mensagem": msg, "planos": _serializar_json_seguro(planos), "total": len(planos)}

            if subtipo == "resumo":
                res = resumo_financeiro(inicio_mes)
                mens_mes = FinanceiroModel.listar_mensalidades(inicio_mes, primeiro_dia_outro_mes(inicio_mes, 1), None, None)
                kpis = _extrair_kpis_financeiros(res, mens_mes)
                msg = (
                    f"Resumo financeiro do mês ({inicio_mes.strftime('%m/%Y')}):\n"
                    f"• Receita prevista: {_formatar_moeda(kpis.get('receita_prevista', 0))}\n"
                    f"• Receita recebida: {_formatar_moeda(kpis.get('receita_realizada', 0))}\n"
                    f"• Em aberto / a receber: {_formatar_moeda(kpis.get('a_receber', 0))}\n"
                    f"• Em atraso (inadimplência): {_formatar_moeda(kpis.get('inadimplencia', 0))}\n"
                    f"• Saídas / despesas realizadas: {_formatar_moeda(kpis.get('despesa_realizada', 0))}"
                )
                return {"mensagem": msg, "resumo": _serializar_json_seguro(kpis)}

            aluno_id = dados.get("aluno_id")
            status = dados.get("status") or None
            if status not in (None, "pendente", "parcial", "pago", "vencido"):
                status = None
            inicio_janela = primeiro_dia_outro_mes(inicio_mes, -2)
            fim_janela = primeiro_dia_outro_mes(inicio_mes, 4)
            mensalidades = FinanceiroModel.listar_mensalidades(inicio_janela, fim_janela, aluno_id, status)
            if not mensalidades:
                msg = "Nenhuma mensalidade encontrada para os critérios informados."
            else:
                linhas = []
                for m in mensalidades[:15]:
                    venc_br = _formatar_data_br(m.get("vencimento"))
                    est = m.get("status_pagamento") or "pendente"
                    linhas.append(
                        f"• {m.get('aluno_nome')} — {m.get('plano_nome')} (venc. {venc_br}): {_formatar_moeda(m.get('valor'))} [{est}]"
                    )
                msg = f"Encontrei {len(mensalidades)} mensalidade(s):\n" + "\n".join(linhas)
            return {
                "mensagem": msg,
                "mensalidades": _serializar_json_seguro(mensalidades[:15]),
                "total": len(mensalidades),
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
            return {
                "mensagem": f"O plano '{plano_nome}' foi vinculado com sucesso para {aluno_nome} (vencimento todo dia {dia_vencimento}).",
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
                        SELECT a.id, a.nome, COALESCE(NULLIF(btrim(a.telefone), ''), 'Não informado') AS telefone,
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

        if escopo in ("geral", "financeiro"):
            mensalidades_foco = [
                m for m in mensalidades
                if m.get("status_pagamento") in ("vencido", "pendente", "parcial")
            ] or mensalidades[:15]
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

        relatorio = {
            "titulo": titulos[escopo],
            "escopo": escopo,
            "periodo_label": periodo_label,
            "gerado_em": agora_sp.strftime("%d/%m/%Y às %H:%M"),
            "indicadores": indicadores,
            "secoes": secoes,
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

                cursor.execute("SELECT id FROM public.usuarios WHERE id = %s AND ativo = true FOR SHARE", (usuario_id,))
                if cursor.fetchone() is None:
                    raise ConsultorError("Seu usuário não tem acesso à FluirIA.", 403)

                tipo_acao = proposta.get("tipo_acao") or "cadastrar_alunos"
                resultado = {}

                if tipo_acao == "cadastrar_alunos":
                    alunos = dados_confirmacao_limpos if isinstance(dados_confirmacao_limpos, list) else (
                        dados_confirmacao_limpos.get("alunos") if isinstance(dados_confirmacao_limpos, dict) else proposta["alunos"]
                    )
                    if len(alunos) > len(proposta["alunos"]):
                        raise ConsultorError("A lista confirmada não pode conter mais alunos que a proposta.")
                    for aluno in alunos:
                        cursor.execute("""
                            SELECT id FROM public.alunos
                            WHERE lower(btrim(email)) = %s
                               OR regexp_replace(COALESCE(telefone, ''), '[^0-9]', '', 'g') = %s
                            LIMIT 1
                        """, (aluno["email"], aluno["telefone"]))
                        if cursor.fetchone() is not None:
                            raise ConsultorError("Um email ou telefone desta lista já está cadastrado. Revise a proposta.", 409)
                    criados = []
                    for aluno in alunos:
                        aluno_id = AlunosModel.criar_aluno_no_cursor(
                            cursor, aluno["nome"], aluno["telefone"], aluno["email"], usuario_id)
                        criados.append({"id": aluno_id, **aluno})
                    resultado = {
                        "mensagem": f"{len(criados)} aluno(s) cadastrado(s) com sucesso no estúdio.",
                        "alunos": criados,
                        "total": len(criados)
                    }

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
                    
                    cursor.execute("SELECT id, nome FROM public.alunos WHERE id = %s FOR UPDATE", (aluno_id,))
                    aluno = cursor.fetchone()
                    if not aluno:
                        raise ConsultorError("O aluno solicitado não foi encontrado para remoção.", 404)
                    
                    cursor.execute("DELETE FROM automacoes.cobranca_envios WHERE mensalidade_id IN (SELECT id FROM public.mensalidades WHERE aluno_id = %s)", (aluno_id,))
                    cursor.execute("DELETE FROM public.pagamento_mensalidades WHERE aluno_id = %s", (aluno_id,))
                    cursor.execute("DELETE FROM public.pagamentos WHERE aluno_id = %s", (aluno_id,))
                    cursor.execute("DELETE FROM public.mensalidades WHERE aluno_id = %s", (aluno_id,))
                    cursor.execute("DELETE FROM public.aluno_planos WHERE aluno_id = %s", (aluno_id,))
                    cursor.execute("DELETE FROM public.avaliacoes_alunos WHERE aluno_id = %s", (aluno_id,))
                    cursor.execute("DELETE FROM public.turmas_aluno WHERE aluno_id = %s", (aluno_id,))
                    cursor.execute("DELETE FROM public.frequencias WHERE aluno_id = %s", (aluno_id,))
                    cursor.execute("DELETE FROM public.alunos WHERE id = %s", (aluno_id,))

                    resultado = {
                        "mensagem": f"O aluno {aluno['nome']} foi removido com sucesso da lista de alunos.",
                        "removido": True
                    }

                elif tipo_acao == "consultar_alunos":
                    dados = proposta.get("dados_proposta") or {}
                    termo = dados.get("termo") or dados.get("nome") or ""
                    cursor.execute("SELECT id, nome, email, telefone FROM public.alunos WHERE nome ILIKE %s ORDER BY nome LIMIT 15", (f"%{termo}%",))
                    encontrados = [dict(r) for r in (cursor.fetchall() or [])]
                    if not encontrados:
                        msg = f"Nenhum aluno encontrado para '{termo}'." if termo else "Nenhum aluno cadastrado no momento."
                    else:
                        linhas = [f"• {a['nome']} — Tel: {a.get('telefone') or 'não informado'} | E-mail: {a.get('email') or 'não informado'}" for a in encontrados]
                        msg = f"Consulta realizada ({len(encontrados)} aluno(s) localizado(s)):\n" + "\n".join(linhas)
                    resultado = {
                        "mensagem": msg,
                        "alunos": _serializar_json_seguro(encontrados),
                        "total": len(encontrados)
                    }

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
