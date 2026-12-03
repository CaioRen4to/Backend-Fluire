from psycopg2.errors import UniqueViolation

from config.database import get_connection
from models.auditoria_model import AuditoriaModel
from datetime import date, timedelta
from decimal import Decimal

class FinanceiroModel:
    @staticmethod
    def listar_planos():
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                               SELECT id, nome, descricao, duracao_meses, valor_ciclo, ativo, criado_em 
                               FROM public.planos 
                               ORDER BY nome, duracao_meses""")
                
                return cursor.fetchall()

        except Exception as e:
            raise Exception(f"Erro ao listar planos: {str(e)}")
        finally:
            connection.close()
            
    @staticmethod
    def criar_plano(nome, descricao, duracao_meses, valor_ciclo):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                               INSERT INTO public.planos 
                                    (nome, descricao, duracao_meses, valor_ciclo) 
                               VALUES (%s, %s, %s, %s)
                               RETURNING id, nome, descricao, duracao_meses, valor_ciclo, ativo, criado_em""",
                               (nome, descricao, duracao_meses, valor_ciclo))
                plano = cursor.fetchone()
                
            connection.commit()
            return plano

        except Exception as e:
            connection.rollback()
            raise
        finally:
            connection.close()
            
    @staticmethod
    def contratar_aluno(aluno_id, plano_id, inicio_em, dia_vencimento):
        connection = get_connection()

        try:
            with connection.cursor() as cursor:
                contrato = FinanceiroModel.contratar_aluno_no_cursor(
                    cursor, aluno_id, plano_id, inicio_em, dia_vencimento
                )
            connection.commit()
            return contrato

        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def contratar_aluno_no_cursor(cursor, aluno_id, plano_id, inicio_em, dia_vencimento):
        """Cria o vínculo e as mensalidades na transação de quem chama (commit/rollback são dele)."""
        cursor.execute(
            "SELECT id FROM public.alunos WHERE id = %s FOR UPDATE",
            (aluno_id,),
        )
        if not cursor.fetchone():
            raise RecursoNaoEncontrado("Aluno não encontrado")

        cursor.execute("""
            SELECT id, duracao_meses, valor_ciclo
            FROM public.planos
            WHERE id = %s AND ativo = true
            FOR SHARE
        """, (plano_id,))
        plano = cursor.fetchone()

        if not plano:
            raise RecursoNaoEncontrado("Plano ativo não encontrado")

        duracao = plano["duracao_meses"]
        valor_ciclo = plano["valor_ciclo"]
        fim_em = primeiro_dia_outro_mes(
            inicio_em, duracao
        ) - timedelta(days=1)

        cursor.execute("""
            SELECT id
            FROM public.aluno_planos
            WHERE aluno_id = %s
              AND situacao = 'ativo'
              AND inicio_em <= %s
              AND (fim_em IS NULL OR fim_em >= %s)
            LIMIT 1
        """, (aluno_id, fim_em, inicio_em))

        if cursor.fetchone():
            raise ContratoSobreposto(
                "Aluno já possui um plano ativo nesse período"
            )

        cursor.execute("""
            INSERT INTO public.aluno_planos
                (aluno_id, plano_id, inicio_em, fim_em,
                 dia_vencimento, duracao_meses, valor_ciclo)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        """, (
            aluno_id, plano_id, inicio_em, fim_em,
            dia_vencimento, duracao, valor_ciclo
        ))
        aluno_plano_id = cursor.fetchone()["id"]

        centavos = int(valor_ciclo * 100)
        valor_base, centavos_restantes = divmod(centavos, duracao)
        mensalidades = []

        for indice in range(duracao):
            competencia = primeiro_dia_outro_mes(inicio_em, indice)
            vencimento = date(
                competencia.year,
                competencia.month,
                dia_vencimento,
            )

            # O último mês recebe os centavos que sobrarem.
            valor_mensal = Decimal(
                valor_base + (
                    centavos_restantes
                    if indice == duracao - 1 else 0
                )
            ) / Decimal("100")

            cursor.execute("""
                INSERT INTO public.mensalidades
                    (aluno_plano_id, aluno_id, competencia,
                     vencimento, valor)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
            """, (
                aluno_plano_id, aluno_id, competencia,
                vencimento, valor_mensal
            ))

            mensalidades.append({
                "id": cursor.fetchone()["id"],
                "competencia": competencia.isoformat(),
                "vencimento": vencimento.isoformat(),
                "valor": str(valor_mensal),
            })

        return {
            "aluno_plano_id": aluno_plano_id,
            "aluno_id": aluno_id,
            "plano_id": plano_id,
            "inicio_em": inicio_em.isoformat(),
            "fim_em": fim_em.isoformat(),
            "valor_ciclo": str(valor_ciclo),
            "mensalidades": mensalidades,
        }
            
    @staticmethod
    def listar_mensalidades(inicio, fim, aluno_id=None, status=None, incluir_atrasados=False):
        sql = """
            WITH resumo AS (
                SELECT
                    m.id,
                    m.aluno_id,
                    a.nome AS aluno_nome,
                    ap.id AS aluno_plano_id,
                    ap.plano_id,
                    pl.nome AS plano_nome,
                    m.competencia,
                    m.vencimento,
                    m.valor,
                    (m.competencia < %s) AS atraso_anterior,
                    COALESCE(
                        SUM(pm.valor_alocado)
                            FILTER (WHERE p.situacao = 'confirmado'),
                        0
                    ) AS valor_pago
                FROM public.mensalidades AS m
                JOIN public.alunos AS a
                    ON a.id = m.aluno_id
                JOIN public.aluno_planos AS ap
                    ON ap.id = m.aluno_plano_id
                AND ap.aluno_id = m.aluno_id
                JOIN public.planos AS pl
                    ON pl.id = ap.plano_id
                LEFT JOIN public.pagamento_mensalidades AS pm
                    ON pm.mensalidade_id = m.id
                AND pm.aluno_id = m.aluno_id
                LEFT JOIN public.pagamentos AS p
                    ON p.id = pm.pagamento_id
                AND p.aluno_id = pm.aluno_id
                WHERE m.situacao = 'ativa'
                AND (
                    (m.competencia >= %s AND m.competencia < %s)
                    OR (
                        %s AND m.competencia < %s
                        AND m.vencimento < (NOW() AT TIME ZONE 'America/Sao_Paulo')::date
                    )
                )
                AND (%s IS NULL OR m.aluno_id = %s)
                GROUP BY m.id, a.nome, ap.id, ap.plano_id, pl.nome
            ),
            resultado AS (
                SELECT
                    resumo.*,
                    GREATEST(valor - valor_pago, 0) AS saldo,
                    CASE
                        WHEN valor_pago >= valor THEN 'pago'
                        WHEN vencimento < (NOW() AT TIME ZONE 'America/Sao_Paulo')::date
                            THEN 'vencido'
                        WHEN valor_pago > 0 THEN 'parcial'
                        ELSE 'pendente'
                    END AS status_pagamento
                FROM resumo
            )
            SELECT *
            FROM resultado
            WHERE (%s IS NULL OR status_pagamento = %s)
            -- parcelas anteriores ao período só entram se ainda houver saldo
            AND (NOT atraso_anterior OR saldo > 0)
            ORDER BY vencimento, aluno_nome, id
        """

        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    sql,
                    (inicio, inicio, fim, incluir_atrasados, inicio,
                     aluno_id, aluno_id, status, status)
                )
                return cursor.fetchall()
        finally:
            connection.close()
    
    @staticmethod
    def _buscar_pagamento_repetido(cursor, aluno_id, chave, hash_payload):
        """None se a chave é nova; o pagamento original se o conteúdo é o mesmo."""
        cursor.execute("""
            SELECT id, meio, situacao, valor_informado, recebido_em, idempotency_hash
            FROM public.pagamentos
            WHERE aluno_id = %s AND idempotency_key = %s
        """, (aluno_id, chave))
        original = cursor.fetchone()
        if original is None:
            return None
        if original["idempotency_hash"] != hash_payload:
            raise ErroFinanceiro(
                "Esta chave de idempotência já foi usada em outro pagamento",
                409, "IDEMPOTENCY_KEY_REUSADA"
            )
        cursor.execute("""
            SELECT mensalidade_id, valor_alocado
            FROM public.pagamento_mensalidades
            WHERE pagamento_id = %s
            ORDER BY mensalidade_id
        """, (original["id"],))
        return PagamentoRepetido(_recibo(
            original["id"], aluno_id, original["meio"], original["situacao"],
            original["valor_informado"], original["recebido_em"], cursor.fetchall()
        ))

    @staticmethod
    def registrar_pagamento_no_cursor(cursor, aluno_id, meio, valor_total, itens, observacao,
                                      usuario_id, recebido_em=None, chave=None, hash_payload=None):
        """
        Confere a quitação integral e grava o pagamento na transação de quem chama,
        que já deve ter bloqueado o aluno. itens vem ordenado por mensalidade_id.
        """
        ids = [item["mensalidade_id"] for item in itens]

        # Bloqueia as mensalidades durante a conferência do saldo.
        cursor.execute("""
            SELECT id, valor
            FROM public.mensalidades
            WHERE id = ANY(%s)
            AND aluno_id = %s
            AND situacao = 'ativa'
            ORDER BY id
            FOR UPDATE
        """, (ids, aluno_id))

        mensalidades = {
            row["id"]: row for row in cursor.fetchall()
        }

        if len(mensalidades) != len(ids):
            raise ErroFinanceiro(
                "Uma mensalidade não existe, está cancelada "
                "ou pertence a outro aluno",
                404
            )

        cursor.execute("""
            SELECT
                pm.mensalidade_id,
                COALESCE(SUM(pm.valor_alocado), 0) AS total_pago
            FROM public.pagamento_mensalidades AS pm
            JOIN public.pagamentos AS p
            ON p.id = pm.pagamento_id
            AND p.aluno_id = pm.aluno_id
            WHERE pm.mensalidade_id = ANY(%s)
            AND p.situacao = 'confirmado'
            GROUP BY pm.mensalidade_id
        """, (ids,))

        ja_pago = {
            row["mensalidade_id"]: row["total_pago"]
            for row in cursor.fetchall()
        }

        for item in itens:
            _conferir_quitacao_integral(
                item["mensalidade_id"],
                item["valor_alocado"],
                mensalidades[item["mensalidade_id"]]["valor"]
                - ja_pago.get(item["mensalidade_id"], Decimal("0"))
            )

        colunas_extra, marcas_extra, valores_extra = "", "", ()
        if chave:
            # Sem chave, o INSERT não depende das colunas de idempotência.
            colunas_extra = ", idempotency_key, idempotency_hash"
            marcas_extra = ", %s, %s"
            valores_extra = (chave, hash_payload)

        cursor.execute(f"""
            INSERT INTO public.pagamentos (
                aluno_id,
                valor_informado,
                meio,
                situacao,
                recebido_em,
                validado_em,
                observacao,
                registrado_por,
                validado_por{colunas_extra}
            )
            VALUES (%s, %s, %s, 'confirmado', COALESCE(%s, NOW()), NOW(), %s, %s, %s{marcas_extra})
            RETURNING id, recebido_em
        """, (aluno_id, valor_total, meio, recebido_em, observacao,
              usuario_id, usuario_id, *valores_extra))

        pagamento = cursor.fetchone()

        for item in itens:
            cursor.execute("""
                INSERT INTO public.pagamento_mensalidades (
                    pagamento_id,
                    mensalidade_id,
                    aluno_id,
                    valor_alocado
                )
                VALUES (%s, %s, %s, %s)
            """, (
                pagamento["id"],
                item["mensalidade_id"],
                aluno_id,
                item["valor_alocado"]
            ))

        return _recibo(
            pagamento["id"], aluno_id, meio, "confirmado",
            valor_total, pagamento["recebido_em"], itens
        )

    @staticmethod
    def listar_abertas(aluno_id):
        """
        Mensalidades ativas com saldo, de qualquer competência, e o vínculo não
        cancelado mais recente. Retorna None se o aluno não existe.
        """
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM public.alunos WHERE id = %s", (aluno_id,))
                if cursor.fetchone() is None:
                    return None
                cursor.execute("""
                    WITH resumo AS (
                        SELECT
                            m.id,
                            m.aluno_id,
                            a.nome AS aluno_nome,
                            ap.id AS aluno_plano_id,
                            ap.plano_id,
                            pl.nome AS plano_nome,
                            m.competencia,
                            m.vencimento,
                            m.valor,
                            COALESCE(
                                SUM(pm.valor_alocado)
                                    FILTER (WHERE p.situacao = 'confirmado'),
                                0
                            ) AS valor_pago
                        FROM public.mensalidades AS m
                        JOIN public.alunos AS a ON a.id = m.aluno_id
                        JOIN public.aluno_planos AS ap
                            ON ap.id = m.aluno_plano_id AND ap.aluno_id = m.aluno_id
                        JOIN public.planos AS pl ON pl.id = ap.plano_id
                        LEFT JOIN public.pagamento_mensalidades AS pm
                            ON pm.mensalidade_id = m.id AND pm.aluno_id = m.aluno_id
                        LEFT JOIN public.pagamentos AS p
                            ON p.id = pm.pagamento_id AND p.aluno_id = pm.aluno_id
                        WHERE m.situacao = 'ativa' AND m.aluno_id = %s
                        GROUP BY m.id, a.nome, ap.id, ap.plano_id, pl.nome
                    )
                    SELECT
                        resumo.*,
                        valor - valor_pago AS saldo,
                        CASE
                            WHEN vencimento < (NOW() AT TIME ZONE 'America/Sao_Paulo')::date
                                THEN 'vencido'
                            WHEN valor_pago > 0 THEN 'parcial'
                            ELSE 'pendente'
                        END AS status_pagamento
                    FROM resumo
                    WHERE valor > valor_pago
                    ORDER BY vencimento, id
                """, (aluno_id,))
                mensalidades = cursor.fetchall()
                cursor.execute("""
                    SELECT
                        ap.id AS aluno_plano_id,
                        ap.plano_id,
                        pl.nome AS plano_nome,
                        pl.ativo AS plano_ativo,
                        pl.duracao_meses,
                        pl.valor_ciclo,
                        ap.fim_em,
                        ap.dia_vencimento
                    FROM public.aluno_planos AS ap
                    JOIN public.planos AS pl ON pl.id = ap.plano_id
                    WHERE ap.aluno_id = %s AND ap.situacao <> 'cancelado'
                    ORDER BY ap.fim_em DESC NULLS FIRST, ap.id DESC
                    LIMIT 1
                """, (aluno_id,))
                return mensalidades, cursor.fetchone()
        finally:
            connection.close()

    @staticmethod
    def registrar_pagamento(aluno_id, meio, valor_total, itens, observacao, usuario_id,
                            resolver_recebido_em=None, chave=None, hash_payload=None):
        connection = get_connection()
        itens = sorted(itens, key=lambda item: item["mensalidade_id"])

        try:
            with connection.cursor() as cursor:
                # Serializa os pagamentos do mesmo aluno (reenvios simultâneos).
                cursor.execute(
                    "SELECT id FROM public.alunos WHERE id = %s FOR UPDATE",
                    (aluno_id,)
                )
                if cursor.fetchone() is None:
                    raise ErroFinanceiro("Aluno não encontrado", 404)

                # Antes de conferir saldo: um reenvio já quitou a mensalidade.
                if chave:
                    repetido = FinanceiroModel._buscar_pagamento_repetido(
                        cursor, aluno_id, chave, hash_payload
                    )
                    if repetido is not None:
                        connection.rollback()
                        return repetido

                # Validado só depois do replay: o prazo conta para pagamentos novos.
                recebido_em = resolver_recebido_em() if resolver_recebido_em else None

                recibo = FinanceiroModel.registrar_pagamento_no_cursor(
                    cursor, aluno_id, meio, valor_total, itens, observacao,
                    usuario_id, recebido_em, chave, hash_payload
                )

            connection.commit()
            return recibo

        except UniqueViolation:
            connection.rollback()
            if chave:
                with connection.cursor() as cursor:
                    repetido = FinanceiroModel._buscar_pagamento_repetido(
                        cursor, aluno_id, chave, hash_payload
                    )
                connection.rollback()
                if repetido is not None:
                    return repetido
            raise
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def criar_lancamento(tipo, descricao, valor, data_prevista, usuario_id):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    INSERT INTO public.lancamentos_avulsos
                        (tipo, descricao, valor, data_prevista, registrado_por)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING *
                """, (tipo, descricao, valor, data_prevista, usuario_id))
                resultado = cursor.fetchone()

            connection.commit()
            return resultado
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def listar_lancamentos(inicio, fim, tipo=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    WITH lancamentos AS (
                        SELECT
                            id, tipo, descricao, valor, data_prevista,
                            realizado_em, situacao,
                            CASE
                                WHEN situacao = 'realizado' THEN realizado_em
                                ELSE data_prevista
                            END AS data_fluxo
                        FROM public.lancamentos_avulsos
                        WHERE situacao <> 'cancelado'
                    )
                    SELECT *
                    FROM lancamentos
                    WHERE data_fluxo >= %s
                    AND data_fluxo < %s
                    AND (%s IS NULL OR tipo = %s)
                    ORDER BY data_fluxo, id
                """, (inicio, fim, tipo, tipo))
                return cursor.fetchall()
        finally:
            connection.close()

    @staticmethod
    def realizar_lancamento(lancamento_id, realizado_em):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT id, situacao
                    FROM public.lancamentos_avulsos
                    WHERE id = %s
                    FOR UPDATE
                """, (lancamento_id,))
                atual = cursor.fetchone()

                if atual is None:
                    raise ErroFinanceiro("Lançamento não encontrado", 404)
                if atual["situacao"] != "previsto":
                    raise ErroFinanceiro(
                        "Somente um lançamento previsto pode ser realizado",
                        409
                    )

                cursor.execute("""
                    UPDATE public.lancamentos_avulsos
                    SET situacao = 'realizado',
                        realizado_em = %s
                    WHERE id = %s
                    RETURNING *
                """, (realizado_em, lancamento_id))
                resultado = cursor.fetchone()

            connection.commit()
            return resultado
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
            
    @staticmethod
    def atualizar_lancamento(lancamento_id, tipo, descricao, valor, data_prevista, usuario_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT id, tipo, descricao, valor, data_prevista, situacao
                    FROM public.lancamentos_avulsos
                    WHERE id = %s
                    FOR UPDATE
                """, (lancamento_id,))
                atual = cursor.fetchone()

                if atual is None:
                    raise ErroFinanceiro("Lançamento não encontrado", 404)
                if atual["situacao"] == "cancelado":
                    raise ErroFinanceiro("Lançamento cancelado não pode ser editado", 409)

                cursor.execute("""
                    UPDATE public.lancamentos_avulsos
                    SET tipo = %s,
                        descricao = %s,
                        valor = %s,
                        data_prevista = %s
                    WHERE id = %s
                    RETURNING *
                """, (tipo, descricao, valor, data_prevista, lancamento_id))
                resultado = cursor.fetchone()

                AuditoriaModel.registrar_no_cursor(
                    cursor,
                    "lancamento",
                    "edicao",
                    lancamento_id,
                    f"Lançamento editado: {descricao}",
                    f"Valor: R$ {valor}",
                    usuario_id
                )

            connection.commit()
            return resultado
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def excluir_lancamento(lancamento_id, usuario_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT id, descricao, valor, situacao
                    FROM public.lancamentos_avulsos
                    WHERE id = %s
                    FOR UPDATE
                """, (lancamento_id,))
                atual = cursor.fetchone()

                if atual is None or atual["situacao"] == "cancelado":
                    raise ErroFinanceiro("Lançamento não encontrado", 404)

                cursor.execute("""
                    UPDATE public.lancamentos_avulsos
                    SET situacao = 'cancelado'
                    WHERE id = %s
                    RETURNING id
                """, (lancamento_id,))

                AuditoriaModel.registrar_no_cursor(
                    cursor,
                    "lancamento",
                    "exclusao",
                    lancamento_id,
                    f"Lançamento excluído: {atual['descricao']}",
                    f"Valor: R$ {atual['valor']}",
                    usuario_id
                )

            connection.commit()
            return {"mensagem": "Lançamento excluído com sucesso", "id": lancamento_id}
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def excluir_mensalidade(mensalidade_id, usuario_id=None):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT m.id, m.aluno_id, a.nome AS aluno_nome, m.competencia, m.valor, m.situacao
                    FROM public.mensalidades m
                    JOIN public.alunos a ON a.id = m.aluno_id
                    WHERE m.id = %s
                    FOR UPDATE
                """, (mensalidade_id,))
                atual = cursor.fetchone()

                if atual is None or atual["situacao"] != "ativa":
                    raise ErroFinanceiro("Mensalidade não encontrada", 404)

                cursor.execute("""
                    SELECT 1 FROM public.pagamento_mensalidades
                    WHERE mensalidade_id = %s
                    LIMIT 1
                """, (mensalidade_id,))
                if cursor.fetchone() is not None:
                    raise ErroFinanceiro("Esta mensalidade possui pagamentos vinculados e não pode ser excluída", 409)

                cursor.execute("""
                    UPDATE public.mensalidades
                    SET situacao = 'cancelada'
                    WHERE id = %s
                    RETURNING id
                """, (mensalidade_id,))

                competencia_str = atual["competencia"].isoformat() if hasattr(atual["competencia"], "isoformat") else str(atual["competencia"])
                AuditoriaModel.registrar_no_cursor(
                    cursor,
                    "mensalidade",
                    "exclusao",
                    mensalidade_id,
                    f"Mensalidade cancelada - {atual['aluno_nome']}",
                    f"Competência: {competencia_str}",
                    usuario_id
                )

            connection.commit()
            return {"mensagem": "Mensalidade cancelada com sucesso", "id": mensalidade_id}
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def listar_cobrancas_automacao(data_referencia):
            connection = get_connection()
    
            try:
                with connection.cursor() as cursor:
                    cursor.execute("""
                        WITH resumo AS (
                            SELECT
                                m.id AS mensalidade_id,
                                m.aluno_id,
                                a.nome AS aluno_nome,
                                a.telefone,
                                m.competencia,
                                m.vencimento,
                                m.valor,
                                pl.id AS plano_id,
                                pl.nome AS plano_nome,
    
                                COALESCE(
                                    SUM(pm.valor_alocado)
                                        FILTER (
                                            WHERE p.situacao = 'confirmado'
                                        ),
                                    0
                                ) AS valor_pago
    
                            FROM public.mensalidades AS m
    
                            JOIN public.alunos AS a
                                ON a.id = m.aluno_id
    
                            JOIN public.aluno_planos AS ap
                                ON ap.id = m.aluno_plano_id
                                AND ap.aluno_id = m.aluno_id
    
                            JOIN public.planos AS pl
                                ON pl.id = ap.plano_id
    
                            LEFT JOIN public.pagamento_mensalidades AS pm
                                ON pm.mensalidade_id = m.id
                                AND pm.aluno_id = m.aluno_id
    
                            LEFT JOIN public.pagamentos AS p
                                ON p.id = pm.pagamento_id
                                AND p.aluno_id = pm.aluno_id
    
                            WHERE m.situacao = 'ativa'
    
                            AND m.vencimento = %s
    
                            AND NULLIF(
                                BTRIM(a.telefone),
                                ''
                            ) IS NOT NULL
    
                            GROUP BY
                                m.id,
                                m.aluno_id,
                                a.nome,
                                a.telefone,
                                m.competencia,
                                m.vencimento,
                                m.valor,
                                pl.id,
                                pl.nome
                        )
    
                        SELECT
                            *,
                            GREATEST(
                                valor - valor_pago,
                                0
                            ) AS saldo,
    
                            'vencimento' AS tipo_aviso
    
                        FROM resumo
    
                        WHERE valor_pago < valor
    
                        ORDER BY
                            vencimento,
                            aluno_nome,
                            mensalidade_id
                    """, (data_referencia,))
    
                    return cursor.fetchall()
    
            finally:
                connection.close()
    
    
def resumo_financeiro(inicio):
        connection = get_connection()
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    WITH meses AS (
                        SELECT generate_series(
                            %s::date,
                            %s::date + INTERVAL '3 months',
                            INTERVAL '1 month'
                        )::date AS mes
                    ),
                    pagamentos_mes AS (
                        SELECT
                            date_trunc(
                                'month',
                                recebido_em AT TIME ZONE 'America/Sao_Paulo'
                            )::date AS mes,
                            SUM(valor_informado) AS total
                        FROM public.pagamentos
                        WHERE situacao = 'confirmado'
                        GROUP BY 1
                    ),
                    valores_alocados AS (
                        SELECT
                            pm.mensalidade_id,
                            SUM(pm.valor_alocado) AS total
                        FROM public.pagamento_mensalidades AS pm
                        JOIN public.pagamentos AS p
                        ON p.id = pm.pagamento_id
                        AND p.aluno_id = pm.aluno_id
                        WHERE p.situacao = 'confirmado'
                        GROUP BY pm.mensalidade_id
                    ),
                    mensalidades_mes AS (
                        SELECT
                            date_trunc(
                                'month', m.vencimento::timestamp
                            )::date AS mes,
                            SUM(
                                GREATEST(
                                    m.valor - COALESCE(a.total, 0), 0
                                )
                            ) AS total
                        FROM public.mensalidades AS m
                        LEFT JOIN valores_alocados AS a
                        ON a.mensalidade_id = m.id
                        WHERE m.situacao = 'ativa'
                        GROUP BY 1
                    ),
                    avulsos_mes AS (
                        SELECT
                            date_trunc(
                                'month',
                                (
                                    CASE
                                        WHEN situacao = 'realizado'
                                            THEN realizado_em
                                        ELSE data_prevista
                                    END
                                )::timestamp
                            )::date AS mes,
                            SUM(valor) FILTER (
                                WHERE tipo = 'entrada'
                                AND situacao = 'realizado'
                            ) AS entradas_realizadas,
                            SUM(valor) FILTER (
                                WHERE tipo = 'saida'
                                AND situacao = 'realizado'
                            ) AS saidas_realizadas,
                            SUM(valor) FILTER (
                                WHERE tipo = 'entrada'
                                AND situacao = 'previsto'
                            ) AS entradas_previstas,
                            SUM(valor) FILTER (
                                WHERE tipo = 'saida'
                                AND situacao = 'previsto'
                            ) AS saidas_previstas
                        FROM public.lancamentos_avulsos
                        WHERE situacao <> 'cancelado'
                        GROUP BY 1
                    )
                    SELECT
                        meses.mes,
                        COALESCE(p.total, 0) AS pagamentos_recebidos,
                        COALESCE(a.entradas_realizadas, 0)
                            AS outras_entradas_realizadas,
                        COALESCE(a.saidas_realizadas, 0)
                            AS saidas_realizadas,
                        COALESCE(m.total, 0)
                            AS mensalidades_em_aberto,
                        COALESCE(a.entradas_previstas, 0)
                            AS outras_entradas_previstas,
                        COALESCE(a.saidas_previstas, 0)
                            AS saidas_previstas
                    FROM meses
                    LEFT JOIN pagamentos_mes AS p ON p.mes = meses.mes
                    LEFT JOIN mensalidades_mes AS m ON m.mes = meses.mes
                    LEFT JOIN avulsos_mes AS a ON a.mes = meses.mes
                    ORDER BY meses.mes
                """, (inicio, inicio))

                return cursor.fetchall()
        finally:
            connection.close()
        
    
class RecursoNaoEncontrado(Exception):
    pass


class ContratoSobreposto(Exception):
    pass


class ErroFinanceiro(Exception):
    def __init__(self, mensagem, status=400, codigo=None, **detalhes):
        super().__init__(mensagem)
        self.status = status
        self.codigo = codigo
        self.detalhes = detalhes

    def corpo(self):
        corpo = {"erro": str(self)}
        if self.codigo:
            corpo["codigo"] = self.codigo
        corpo.update(self.detalhes)
        return corpo


class PagamentoRepetido(dict):
    """Recibo de um pagamento já gravado, devolvido num reenvio idempotente."""


def _dinheiro(valor):
    return str(Decimal(valor).quantize(Decimal("0.01")))


def _recibo(pagamento_id, aluno_id, meio, situacao, valor, recebido_em, itens):
    return {
        "id": pagamento_id,
        "aluno_id": aluno_id,
        "meio": meio,
        "situacao": situacao,
        "valor_informado": _dinheiro(valor),
        "recebido_em": recebido_em,
        "mensalidades": [
            {
                "mensalidade_id": item["mensalidade_id"],
                "valor_alocado": _dinheiro(item["valor_alocado"])
            }
            for item in itens
        ]
    }


def _conferir_quitacao_integral(mensalidade_id, valor_alocado, saldo):
    """Não há pagamento parcial: o valor alocado é exatamente o saldo em aberto."""
    if saldo <= 0:
        raise ErroFinanceiro(
            f"A mensalidade {mensalidade_id} já está quitada",
            409, "MENSALIDADE_JA_QUITADA", mensalidade_id=mensalidade_id
        )
    if valor_alocado < saldo:
        raise ErroFinanceiro(
            "Pagamento parcial não é permitido. Quite o saldo integral.",
            422, "PAGAMENTO_PARCIAL_NAO_PERMITIDO",
            mensalidade_id=mensalidade_id, saldo=_dinheiro(saldo)
        )
    if valor_alocado > saldo:
        raise ErroFinanceiro(
            f"Valor alocado excede o saldo da mensalidade {mensalidade_id}",
            409, "VALOR_EXCEDE_SALDO", mensalidade_id=mensalidade_id
        )


def primeiro_dia_outro_mes(data, quantidade):
    indice = data.year * 12 + data.month - 1 + quantidade
    return date(indice // 12, indice % 12 + 1, 1)
