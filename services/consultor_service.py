"""Bounded assistant: validate input, prepare proposals, confirm explicitly."""
import base64
import binascii
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import io
import re
import uuid
import warnings
from zoneinfo import ZoneInfo

from models.alunos_model import AlunosModel
from models.consultor_model import ConsultorModel, _formatar_moeda, _formatar_data_br
from models.turmas_model import (
    TurmasModel,
    normalizar_horario,
    calcular_horario_fim_padrao,
    normalizar_data,
    normalizar_dias_semana,
    NOMES_DIAS_SEMANA,
)
from models.financeiro_model import FinanceiroModel, primeiro_dia_outro_mes
from models.usuario_model import UsuarioModel
from services.consultor_errors import ConsultorError
from services.consultor_provider import config, gerar_resposta, transcrever_whisper

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_AUDIO_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 20_000_000
LIMITE_ITENS_LOTE = 50
FIELDS = {'nome', 'email', 'telefone'}

TERMOS_TECNICOS_PROIBIDOS = [
    r'\bget\b', r'\bpost\b', r'\bput\b', r'\bdelete\b',
    r'requisiç[aã]o', r'requisicao', r'endpoint', r'\bapi\b',
    r'banco de dados', r'\bjson\b', r'payload', r'backend',
    r'frontend', r'\bsql\b', r'query', r'tabela', r'c[oó]digo',
    r'par[aâ]metro', r'booleano', r'status code'
]


def autorizar(usuario_id):
    enabled = config('CONSULTOR_ENABLED', 'false')
    if str(enabled).lower() not in ('true', '1'):
        raise ConsultorError('A FluirIA ainda não está habilitada neste servidor.', 503)
    
    uid = str(usuario_id)
    if not uid.isdigit():
        raise ConsultorError('Seu usuário não tem acesso à FluirIA.', 403)
    
    allowed = config('CONSULTOR_ALLOWED_USER_IDS', '')
    if isinstance(allowed, str) and allowed.strip():
        ids = {part.strip() for part in allowed.split(',') if part.strip().isdigit()}
        if uid not in ids:
            raise ConsultorError('Seu usuário não tem acesso à FluirIA.', 403)

    if not ConsultorModel.usuario_ativo(int(uid)):
        raise ConsultorError('Seu usuário não tem acesso à FluirIA.', 403)
    return int(uid)


# --- Restrições por perfil (professor sem financeiro; dev não vira professor de turma) ---
ACOES_FINANCEIRAS = {'consultar_financeiro', 'vincular_plano', 'registrar_pagamento'}
SECOES_FINANCEIRAS = ('planos_vincular', 'pagamentos_registrar')
RELATORIOS_PERMITIDOS_PROFESSOR = ('turmas', 'frequencia')
SECOES_CRIAR_TURMA = ('turmas_criar', 'turmas')
MENSAGEM_SEM_FINANCEIRO = 'Seu perfil de professor não tem acesso às informações financeiras do estúdio.'
MENSAGEM_DEV_TURMA = 'Contas técnicas não podem ser definidas como professoras de turma.'


def _perfil_do_usuario(usuario_id):
    return (UsuarioModel.buscar_usuario_id(usuario_id) or {}).get('perfil')


def _tem_secao(dados, secoes):
    return isinstance(dados, dict) and any(
        isinstance(dados.get(chave), list) and len(dados.get(chave)) > 0 for chave in secoes
    )


def _bloqueio_por_perfil(usuario_id, acao, dados_acao):
    perfil = _perfil_do_usuario(usuario_id)
    dados_acao = dados_acao if isinstance(dados_acao, dict) else {}
    if perfil == 'professor':
        tipo_rel = str(dados_acao.get('tipo_relatorio') or 'geral').strip().lower()
        if (
            acao in ACOES_FINANCEIRAS
            or _tem_secao(dados_acao, SECOES_FINANCEIRAS)
            or (acao == 'gerar_relatorio' and tipo_rel not in RELATORIOS_PERMITIDOS_PROFESSOR)
        ):
            return MENSAGEM_SEM_FINANCEIRO
    if perfil == 'dev' and (acao == 'criar_turma' or _tem_secao(dados_acao, SECOES_CRIAR_TURMA)):
        return MENSAGEM_DEV_TURMA
    return None


def limpar_termos_tecnicos(texto_explicacao, fallback):
    if not texto_explicacao or not isinstance(texto_explicacao, str):
        return fallback
    texto_lower = texto_explicacao.lower()
    for padrao in TERMOS_TECNICOS_PROIBIDOS:
        if re.search(padrao, texto_lower, re.IGNORECASE):
            return fallback
    return texto_explicacao.strip()


def validar_alunos(alunos, completos=True):
    if not isinstance(alunos, list) or not 1 <= len(alunos) <= LIMITE_ITENS_LOTE:
        raise ConsultorError(f'Envie de 1 a {LIMITE_ITENS_LOTE} alunos por cadastro.')
    resultado, emails, telefones = [], set(), set()
    for index, aluno in enumerate(alunos, 1):
        if not isinstance(aluno, dict) or set(aluno) - FIELDS:
            raise ConsultorError(f'Aluno {index}: campos permitidos são nome, email e telefone.')
        normalizado = {}
        for field, limit in (('nome', 200), ('email', 254), ('telefone', 30)):
            value = aluno.get(field)
            if value is None:
                value = ''
            if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
                raise ConsultorError(f'Aluno {index}: {field} inválido.')
            normalizado[field] = value.strip()
        if completos:
            if not normalizado['nome']:
                raise ConsultorError(f'Aluno {index}: informe o nome antes de confirmar.')
            if normalizado['email']:
                email = normalizado['email'].lower()
                if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
                    raise ConsultorError(f'Aluno {index}: email inválido.')
                if email in emails:
                    raise ConsultorError('Há email repetido na lista. Revise os alunos.', 409)
                emails.add(email)
                normalizado['email'] = email
            if normalizado['telefone']:
                phone = normalizado['telefone']
                if not re.fullmatch(r'\+?[0-9 ()-.]+', phone):
                    raise ConsultorError(f'Aluno {index}: telefone inválido.')
                phone = re.sub(r'\D', '', phone)
                if not 8 <= len(phone) <= 15:
                    raise ConsultorError(f'Aluno {index}: telefone deve ter de 8 a 15 dígitos.')
                if phone in telefones:
                    raise ConsultorError('Há telefone repetido na lista. Revise os alunos.', 409)
                telefones.add(phone)
                normalizado['telefone'] = phone
        resultado.append(normalizado)
    return resultado


def validar_imagem(data_url):
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError:
        raise ConsultorError('O suporte a fotos ainda não está instalado no servidor. Instale as dependências da FluirIA.', 503) from None
    if not isinstance(data_url, str) or len(data_url) > ((MAX_IMAGE_BYTES + 2) // 3) * 4 + 40:
        raise ConsultorError('A imagem deve ter no máximo 5 MB.')
    match = re.fullmatch(r'data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)', data_url)
    if not match:
        raise ConsultorError('Envie uma foto JPEG, PNG ou WebP válida; URLs externas não são aceitas.')
    try:
        raw = base64.b64decode(match[2], validate=True)
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            raise ValueError('size')
        expected = {'jpeg': 'JPEG', 'png': 'PNG', 'webp': 'WEBP'}[match[1]]
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as probe:
                if probe.format != expected or probe.width * probe.height > MAX_PIXELS or getattr(probe, 'n_frames', 1) != 1:
                    raise ValueError('format or dimensions')
                probe.verify()
            with Image.open(io.BytesIO(raw)) as source:
                source.load()
                clean = ImageOps.exif_transpose(source).convert('RGB')
                clean.thumbnail((2400, 2400))
                output = io.BytesIO()
                clean.save(output, format='JPEG', quality=90)
                encoded = output.getvalue()
                if len(encoded) > MAX_IMAGE_BYTES:
                    raise ValueError('encoded size')
        return 'data:image/jpeg;base64,' + base64.b64encode(encoded).decode('ascii')
    except (ValueError, OSError, binascii.Error, UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ConsultorError('Imagem inválida, animada ou muito grande. Use JPEG, PNG ou WebP de até 20 megapixels.') from None


def validar_entrada(dados):
    if not isinstance(dados, dict) or set(dados) - {'mensagem', 'historico', 'imagem'}:
        raise ConsultorError('Solicitação inválida para a FluirIA.')
    mensagem = dados.get('mensagem', '')
    if not isinstance(mensagem, str) or len(mensagem) > 6000:
        raise ConsultorError('A mensagem deve ter no máximo 6000 caracteres.')
    historico = dados.get('historico', [])
    if not isinstance(historico, list) or len(historico) > 12:
        raise ConsultorError('Histórico muito longo. Inicie uma nova conversa.')
    clean_history, total = [], 0
    for item in historico:
        if (not isinstance(item, dict) or set(item) != {'autor', 'texto'}
                or item['autor'] not in ('usuario', 'consultor') or not isinstance(item['texto'], str)):
            raise ConsultorError('Histórico inválido.')
        total += len(item['texto'])
        if not item['texto'].strip() or len(item['texto']) > 6000 or total > 12000:
            raise ConsultorError('Histórico muito longo ou vazio. Inicie uma nova conversa.')
        clean_history.append({'autor': item['autor'], 'texto': item['texto']})
    imagem = dados.get('imagem')
    if imagem is not None:
        imagem = validar_imagem(imagem)
    if not mensagem.strip() and not imagem:
        raise ConsultorError('Envie uma mensagem ou uma foto.')
    return mensagem.strip(), clean_history, imagem


def _buscar_turma_por_termo(termo, turmas_cache=None):
    termo_limpo = (termo or '').strip().lower()
    if not termo_limpo:
        return []
    turmas = turmas_cache if turmas_cache is not None else TurmasModel.listar_turmas(apenas_ativas=True)
    exatas = [t for t in turmas if (t.get('nome') or '').strip().lower() == termo_limpo]
    if exatas:
        return exatas
    return [
        t for t in turmas
        if termo_limpo in (t.get('nome') or '').lower()
        or termo_limpo in (t.get('horario_inicio') or '')
    ]


def _extrair_horario_texto(texto):
    if not texto or not isinstance(texto, str):
        return None
    m = re.search(r'\b([01]?\d|2[0-3])\s*(?::|h)\s*([0-5]\d)?\b', texto, re.IGNORECASE)
    if not m:
        return None
    hora = int(m.group(1))
    minuto = int(m.group(2) or 0)
    return f'{hora:02d}:{minuto:02d}'


def _limitar_lista_lote(valor, nome_secao):
    if valor is None:
        return []
    if not isinstance(valor, list):
        return []
    if len(valor) > LIMITE_ITENS_LOTE:
        raise ConsultorError(f'Limite máximo de {LIMITE_ITENS_LOTE} itens excedido em {nome_secao}.', 400)
    return valor


def _preparar_turma_criar_item(item, hoje_sp, nome_padrao=''):
    if not isinstance(item, dict):
        return None
    nome = (item.get('nome') or nome_padrao or '').strip()
    horario_ini_raw = (item.get('horario_inicio') or '').strip() or _extrair_horario_texto(nome)
    if not horario_ini_raw:
        return None
    try:
        h_ini = normalizar_horario(horario_ini_raw, 'horário de início')
        h_fim = calcular_horario_fim_padrao(h_ini, item.get('horario_fim'))
        tipo_rec = (item.get('tipo_recorrencia') or 'semanal').lower()
        if tipo_rec not in ('semanal', 'diaria', 'mensal', 'pontual'):
            tipo_rec = 'semanal'
        d_ini = normalizar_data(item.get('data_inicio') or hoje_sp.isoformat(), 'data de início', obrigatorio=True)
        dias = normalizar_dias_semana(item.get('dias_semana')) if item.get('dias_semana') else ([d_ini.weekday()] if tipo_rec == 'semanal' else None)
        nomes_dias = [NOMES_DIAS_SEMANA[d] for d in (dias or []) if 0 <= d <= 6]
        return {
            'nome': nome or f"Turma {h_ini.strftime('%H:%M')}",
            'horario_inicio': h_ini.strftime('%H:%M'),
            'horario_fim': h_fim.strftime('%H:%M'),
            'tipo_recorrencia': tipo_rec,
            'dias_semana': dias,
            'dias_semana_nomes': nomes_dias,
            'data_inicio': d_ini.isoformat(),
            'criada_automaticamente': bool(item.get('criada_automaticamente', False)),
        }
    except ValueError:
        return None


def _ler_valor(texto):
    """Interpreta '150', '150.00', '150,00', '1.500' ou 'R$ 1.500,00'."""
    texto = str(texto).replace('R$', '').strip()
    if ',' in texto:
        texto = texto.replace('.', '').replace(',', '.')
    elif re.fullmatch(r'[0-9]{1,3}(\.[0-9]{3})+', texto):
        texto = texto.replace('.', '')
    try:
        valor = Decimal(texto)
    except InvalidOperation:
        return None
    return valor if valor.is_finite() else None


def _conferir_valor_da_baixa(aluno_nome, valor_informado, saldo):
    """
    Não há pagamento parcial: a baixa é sempre do saldo integral.
    Retorna (pode_propor, aviso). Um valor menor nunca é trocado pelo saldo,
    pois registraria dinheiro que não foi recebido.
    """
    if valor_informado is None or str(valor_informado).strip() == '':
        return True, None
    valor = _ler_valor(valor_informado)
    saldo_texto = _formatar_moeda(float(saldo))
    if valor is None or valor <= 0:
        return False, (
            f'Não entendi o valor do pagamento de {aluno_nome}. A baixa é sempre do '
            f'saldo integral ({saldo_texto}).'
        )
    if valor < saldo:
        return False, (
            f'Pagamento parcial não é permitido: o saldo em aberto de {aluno_nome} é '
            f'{saldo_texto}. A baixa só pode ser feita pelo valor integral.'
        )
    if valor > saldo:
        return True, (
            f'O valor informado para {aluno_nome} é maior que o saldo; a proposta '
            f'quita somente o saldo de {saldo_texto}.'
        )
    return True, None


def _saldo_em_aberto(mensalidade):
    saldo = mensalidade.get('saldo')
    return Decimal(str(mensalidade.get('valor') if saldo is None else saldo)).quantize(Decimal('0.01'))


def _preparar_proposta_lote(dados_acao, alunos_extraidos, usuario_id, hoje_sp, explicacao_ia):
    dados_acao = dados_acao if isinstance(dados_acao, dict) else {}

    # 1. Alunos para cadastrar
    bruto_alunos_cad = dados_acao.get('alunos_cadastrar') or dados_acao.get('alunos') or alunos_extraidos or []
    bruto_alunos_cad = _limitar_lista_lote(bruto_alunos_cad, 'cadastro de alunos')
    alunos_cadastrar = validar_alunos(bruto_alunos_cad, completos=False) if bruto_alunos_cad else []

    # Cache auxiliar de alunos existentes e turmas existentes
    turmas_ativas = TurmasModel.listar_turmas(apenas_ativas=True)
    planos_ativos = [p for p in FinanceiroModel.listar_planos() if p.get('ativo', True)]

    def _buscar_unico_aluno(nome_busca):
        nome_limpo = (nome_busca or '').strip()
        if not nome_limpo:
            return None
        cands = AlunosModel.buscar_alunos_por_nome(nome_limpo) or []
        if len(cands) == 1:
            return cands[0]
        exatos = [c for c in cands if (c.get('nome') or '').strip().lower() == nome_limpo.lower()]
        if len(exatos) == 1:
            return exatos[0]
        return None

    # 2. Alunos para atualizar
    alunos_atualizar = []
    for item in _limitar_lista_lote(dados_acao.get('alunos_atualizar'), 'atualização de alunos'):
        if not isinstance(item, dict):
            continue
        nome_busca = (item.get('nome') or item.get('aluno_nome') or '').strip()
        if not nome_busca:
            continue
        encontrado = _buscar_unico_aluno(nome_busca)
        alunos_atualizar.append({
            'aluno_id': encontrado['id'] if encontrado else None,
            'nome_atual': encontrado['nome'] if encontrado else nome_busca,
            'novo_nome': (item.get('novo_nome') or '').strip() or None,
            'novo_telefone': (item.get('novo_telefone') or '').strip() or None,
            'novo_email': (item.get('novo_email') or '').strip() or None,
        })

    # 3. Alunos para remover
    alunos_remover = []
    for item in _limitar_lista_lote(dados_acao.get('alunos_remover'), 'remoção de alunos'):
        nome_busca = (item.get('nome') or item.get('aluno_nome') or '') if isinstance(item, dict) else str(item or '')
        nome_busca = nome_busca.strip()
        if not nome_busca:
            continue
        encontrado = _buscar_unico_aluno(nome_busca)
        alunos_remover.append({
            'aluno_id': encontrado['id'] if encontrado else None,
            'aluno_nome': encontrado['nome'] if encontrado else nome_busca,
        })

    # 4. Turmas para criar
    turmas_criar = []
    for item in _limitar_lista_lote(dados_acao.get('turmas_criar') or dados_acao.get('turmas'), 'criação de turmas'):
        prep = _preparar_turma_criar_item(item, hoje_sp)
        if prep:
            turmas_criar.append(prep)

    # 5. Turmas para atualizar
    turmas_atualizar = []
    for item in _limitar_lista_lote(dados_acao.get('turmas_atualizar'), 'alteração de turmas'):
        if not isinstance(item, dict):
            continue
        nome_busca = (item.get('nome_busca') or item.get('nome') or '').strip()
        if not nome_busca:
            continue
        cands = _buscar_turma_por_termo(nome_busca, turmas_ativas)
        turma = cands[0] if len(cands) == 1 else (cands[0] if cands else None)
        dias_novos = None
        nomes_dias_novos = None
        if item.get('dias_semana'):
            try:
                dias_novos = normalizar_dias_semana(item.get('dias_semana'))
                nomes_dias_novos = [NOMES_DIAS_SEMANA[d] for d in (dias_novos or []) if 0 <= d <= 6]
            except ValueError:
                dias_novos = None
        turmas_atualizar.append({
            'turma_id': turma['id'] if turma else None,
            'nome_atual': turma['nome'] if turma else nome_busca,
            'horario_atual': f"{turma['horario_inicio']} às {turma['horario_fim']}" if turma else '',
            'novo_nome': (item.get('novo_nome') or '').strip() or None,
            'horario_inicio': (item.get('horario_inicio') or '').strip() or None,
            'horario_fim': (item.get('horario_fim') or '').strip() or None,
            'dias_semana': dias_novos,
            'dias_semana_nomes': nomes_dias_novos,
        })

    # 6. Turmas para remover
    turmas_remover = []
    for item in _limitar_lista_lote(dados_acao.get('turmas_remover'), 'remoção de turmas'):
        nome_busca = (item.get('nome_busca') or item.get('nome') or '') if isinstance(item, dict) else str(item or '')
        nome_busca = nome_busca.strip()
        if not nome_busca:
            continue
        cands = _buscar_turma_por_termo(nome_busca, turmas_ativas)
        turma = cands[0] if cands else None
        turmas_remover.append({
            'turma_id': turma['id'] if turma else None,
            'turma_nome': turma['nome'] if turma else nome_busca,
            'horario': f"{turma['horario_inicio']} às {turma['horario_fim']}" if turma else '',
        })

    # 7. Matrículas (com auto-criação de turma quando não existir)
    matriculas = []
    nomes_novos_alunos = {a['nome'].strip().lower(): a['nome'] for a in alunos_cadastrar if a.get('nome')}
    for item in _limitar_lista_lote(dados_acao.get('matriculas'), 'matrículas'):
        if not isinstance(item, dict):
            continue
        aluno_nome_raw = (item.get('aluno_nome') or item.get('nome') or '').strip()
        if not aluno_nome_raw:
            continue
        turma_nome_raw = (item.get('turma_nome') or item.get('turma') or '').strip()
        horario_raw = (item.get('horario_inicio') or item.get('horario') or '').strip() or _extrair_horario_texto(turma_nome_raw)
        try:
            horario_norm = normalizar_horario(horario_raw, 'horário de início').strftime('%H:%M') if horario_raw else ''
        except ValueError:
            horario_norm = ''

        # Identifica aluno (lote atual ou banco)
        aluno_id = None
        aluno_novo_no_lote = aluno_nome_raw.lower() in nomes_novos_alunos
        aluno_nome_final = nomes_novos_alunos.get(aluno_nome_raw.lower()) or aluno_nome_raw
        if not aluno_novo_no_lote:
            encontrado = _buscar_unico_aluno(aluno_nome_raw)
            if encontrado:
                aluno_id = encontrado['id']
                aluno_nome_final = encontrado['nome']

        # Identifica turma existente (no banco) ou planejada (em turmas_criar)
        turma_encontrada = None
        for termo in (turma_nome_raw, horario_norm):
            if not termo:
                continue
            cands = _buscar_turma_por_termo(termo, turmas_ativas)
            if cands:
                turma_encontrada = cands[0]
                break

        turma_planejada = None
        if not turma_encontrada:
            for t_plan in turmas_criar:
                nome_p = (t_plan.get('nome') or '').strip().lower()
                if (turma_nome_raw and nome_p == turma_nome_raw.lower()) or (horario_norm and t_plan.get('horario_inicio') == horario_norm):
                    turma_planejada = t_plan
                    break

        turma_criada_auto = False
        if not turma_encontrada and not turma_planejada and horario_norm:
            turma_auto = _preparar_turma_criar_item({
                'nome': turma_nome_raw or f"Turma {horario_norm}",
                'horario_inicio': horario_norm,
                'horario_fim': item.get('horario_fim'),
                'tipo_recorrencia': item.get('tipo_recorrencia') or 'semanal',
                'dias_semana': item.get('dias_semana'),
                'data_inicio': item.get('data_inicio'),
                'criada_automaticamente': True,
            }, hoje_sp)
            if turma_auto:
                turmas_criar.append(turma_auto)
                turma_planejada = turma_auto
                turma_criada_auto = True

        if turma_encontrada:
            turma_id = turma_encontrada['id']
            turma_nome_final = turma_encontrada['nome']
            horario_exib = f"{turma_encontrada['horario_inicio']} às {turma_encontrada['horario_fim']}"
            turma_criada_auto = False
        elif turma_planejada:
            turma_id = None
            turma_nome_final = turma_planejada['nome']
            horario_exib = f"{turma_planejada['horario_inicio']} às {turma_planejada['horario_fim']}"
            if turma_planejada.get('criada_automaticamente'):
                turma_criada_auto = True
        else:
            turma_id = None
            turma_nome_final = turma_nome_raw or (f"Turma {horario_norm}" if horario_norm else '')
            horario_exib = horario_norm

        if not turma_nome_final and not horario_norm:
            continue

        dias_mat = None
        if item.get('dias_semana'):
            try:
                dias_mat = normalizar_dias_semana(item.get('dias_semana'))
            except ValueError:
                dias_mat = None
        elif turma_planejada:
            dias_mat = turma_planejada.get('dias_semana')
        elif turma_encontrada:
            dias_mat = turma_encontrada.get('dias_semana')

        matriculas.append({
            'aluno_id': aluno_id,
            'aluno_nome': aluno_nome_final,
            'aluno_novo_no_lote': aluno_novo_no_lote,
            'turma_id': turma_id,
            'turma_nome': turma_nome_final,
            'horario_inicio': horario_norm or (turma_encontrada['horario_inicio'] if turma_encontrada else (turma_planejada['horario_inicio'] if turma_planejada else '')),
            'horario_exibicao': horario_exib,
            'tipo_recorrencia': (item.get('tipo_recorrencia') or (turma_planejada or {}).get('tipo_recorrencia') or 'semanal').lower(),
            'dias_semana': dias_mat,
            'data_inicio': (item.get('data_inicio') or hoje_sp.isoformat()),
            'turma_criada_automaticamente': turma_criada_auto,
        })

    # 8. Vínculo de planos em lote
    planos_vincular = []
    for item in _limitar_lista_lote(dados_acao.get('planos_vincular'), 'vínculo de planos'):
        if not isinstance(item, dict):
            continue
        aluno_nome_raw = (item.get('aluno_nome') or item.get('nome') or '').strip()
        plano_nome_raw = (item.get('plano_nome') or item.get('plano') or '').strip()
        if not aluno_nome_raw or not plano_nome_raw:
            continue
        encontrado = _buscar_unico_aluno(aluno_nome_raw)
        planos_cand = [p for p in planos_ativos if plano_nome_raw.lower() in (p.get('nome') or '').lower()]
        plano = planos_cand[0] if planos_cand else None
        try:
            dia_venc = int(item.get('dia_vencimento') or 10)
        except (ValueError, TypeError):
            dia_venc = 10
        dia_venc = max(1, min(28, dia_venc))
        inicio_mes = date(hoje_sp.year, hoje_sp.month, 1).isoformat()
        inicio_em = (item.get('inicio_em') or '').strip() or inicio_mes
        if len(inicio_em) >= 7:
            inicio_em = inicio_em[:7] + '-01'
        planos_vincular.append({
            'aluno_id': encontrado['id'] if encontrado else None,
            'aluno_nome': encontrado['nome'] if encontrado else aluno_nome_raw,
            'plano_id': plano['id'] if plano else None,
            'plano_nome': plano['nome'] if plano else plano_nome_raw,
            'valor_ciclo': _formatar_moeda(plano['valor_ciclo']) if plano else '',
            'dia_vencimento': dia_venc,
            'inicio_em': inicio_em,
        })

    # 9. Pagamentos em lote
    pagamentos_registrar = []
    avisos_pagamento = []
    inicio_mes = date(hoje_sp.year, hoje_sp.month, 1)
    for item in _limitar_lista_lote(dados_acao.get('pagamentos_registrar'), 'pagamentos'):
        if not isinstance(item, dict):
            continue
        aluno_nome_raw = (item.get('aluno_nome') or item.get('nome') or '').strip()
        if not aluno_nome_raw:
            continue
        encontrado = _buscar_unico_aluno(aluno_nome_raw)
        meio = (item.get('meio') or 'pix').strip().lower()
        if meio in ('cartão', 'cartao de credito', 'cartão de crédito', 'debito', 'débito'):
            meio = 'cartao'
        if meio not in ('pix', 'dinheiro', 'cartao', 'boleto', 'outro'):
            meio = 'pix'
        mensalidade_id = None
        plano_nome = 'Mensalidade'
        venc_br = ''
        valor_num = None
        if encontrado:
            mens = FinanceiroModel.listar_mensalidades(
                primeiro_dia_outro_mes(inicio_mes, -6),
                primeiro_dia_outro_mes(inicio_mes, 6),
                encontrado['id'],
                None,
                incluir_atrasados=True,
            )
            abertas = [m for m in mens if m.get('status_pagamento') in ('vencido', 'pendente', 'parcial')]
            if abertas:
                m = abertas[0]
                mensalidade_id = m['id']
                plano_nome = m.get('plano_nome') or 'Mensalidade'
                venc_br = _formatar_data_br(m.get('vencimento'))
                saldo = _saldo_em_aberto(m)
                pode_propor, aviso = _conferir_valor_da_baixa(
                    encontrado['nome'], item.get('valor'), saldo
                )
                if aviso:
                    avisos_pagamento.append(aviso)
                if not pode_propor:
                    continue
                valor_num = saldo
        if valor_num is None and item.get('valor'):
            valor_num = _ler_valor(item.get('valor'))
        pagamentos_registrar.append({
            'aluno_id': encontrado['id'] if encontrado else None,
            'aluno_nome': encontrado['nome'] if encontrado else aluno_nome_raw,
            'mensalidade_id': mensalidade_id,
            'plano_nome': plano_nome,
            'vencimento': venc_br,
            'valor': f'{valor_num:.2f}' if valor_num is not None else '',
            'valor_formatado': _formatar_moeda(float(valor_num)) if valor_num is not None else 'A confirmar',
            'meio': meio,
            'observacao': (item.get('observacao') or '').strip() or 'Registrado via FluirIA',
        })

    if len(turmas_criar) > LIMITE_ITENS_LOTE:
        raise ConsultorError(f'Limite máximo de {LIMITE_ITENS_LOTE} turmas por operação.', 400)

    dados_lote = {
        'alunos_cadastrar': alunos_cadastrar,
        'alunos_atualizar': alunos_atualizar,
        'alunos_remover': alunos_remover,
        'turmas_criar': turmas_criar,
        'turmas_atualizar': turmas_atualizar,
        'turmas_remover': turmas_remover,
        'matriculas': matriculas,
        'planos_vincular': planos_vincular,
        'pagamentos_registrar': pagamentos_registrar,
    }

    partes = []
    if alunos_cadastrar:
        partes.append(f'{len(alunos_cadastrar)} aluno(s) para cadastrar')
    if alunos_atualizar:
        partes.append(f'{len(alunos_atualizar)} aluno(s) para atualizar')
    if alunos_remover:
        partes.append(f'{len(alunos_remover)} aluno(s) para remover')
    if turmas_criar:
        partes.append(f'{len(turmas_criar)} turma(s) para criar')
    if turmas_atualizar:
        partes.append(f'{len(turmas_atualizar)} turma(s) para alterar')
    if turmas_remover:
        partes.append(f'{len(turmas_remover)} turma(s) para remover')
    if matriculas:
        partes.append(f'{len(matriculas)} matrícula(s) em aulas')
    if planos_vincular:
        partes.append(f'{len(planos_vincular)} vínculo(s) de plano')
    if pagamentos_registrar:
        partes.append(f'{len(pagamentos_registrar)} pagamento(s)')

    aviso_lote = ' '.join(avisos_pagamento) or None
    if not partes:
        return None, aviso_lote

    resumo = ', '.join(partes)
    fallback_exp = f'Preparei um lote com {resumo} para sua revisão. Confirma a execução dessas ações?'
    # Com pagamentos (ou aviso sobre eles), o texto da IA não é usado: pode citar outro valor.
    if pagamentos_registrar or aviso_lote:
        explicacao = fallback_exp
        if pagamentos_registrar:
            # Só soma o que tem parcela localizada, ou seja, o que será gravado.
            total = sum(
                (Decimal(p['valor']) for p in pagamentos_registrar if p['mensalidade_id']),
                Decimal('0'),
            )
            explicacao += f' Total dos pagamentos a registrar: {_formatar_moeda(float(total))}.'
            sem_parcela = sum(1 for p in pagamentos_registrar if not p['mensalidade_id'])
            if sem_parcela:
                explicacao += f' {sem_parcela} pagamento(s) sem mensalidade localizada não entram no total.'
        if aviso_lote:
            explicacao += f' {aviso_lote}'
    else:
        explicacao = limpar_termos_tecnicos(explicacao_ia, fallback_exp)
    tipo_final = 'matricular_alunos' if (len(partes) == 1 and matriculas) else 'executar_lote'
    proposta = ConsultorModel.criar_proposta(
        usuario_id, dados_lote, tipo_acao=tipo_final, explicacao_humana=explicacao
    )
    return proposta, aviso_lote


def preparar_mensagem(dados, usuario_id):
    usuario_id = autorizar(usuario_id)
    mensagem, historico, imagem = validar_entrada(dados)
    response = gerar_resposta(mensagem, historico, imagem)
    proposta = None
    acao = response.get('acao')
    alvo = response.get('aluno_alvo') or {}
    dados_acao = response.get('dados_acao') or {}
    hoje_sp = datetime.now(ZoneInfo('America/Sao_Paulo')).date()

    # Limpa também a mensagem conversacional para garantir zero termos técnicos
    response['mensagem'] = limpar_termos_tecnicos(
        response.get('mensagem'),
        'Preparei a solicitação abaixo para sua revisão. Confirme se deseja prosseguir.'
    )

    tem_lote_em_dados = isinstance(dados_acao, dict) and any(
        isinstance(dados_acao.get(chave), list) and len(dados_acao.get(chave)) > 0
        for chave in (
            'alunos_cadastrar', 'alunos_atualizar', 'alunos_remover',
            'turmas_criar', 'turmas_atualizar', 'turmas_remover',
            'turmas', 'matriculas', 'planos_vincular', 'pagamentos_registrar',
        )
    )

    bloqueio = _bloqueio_por_perfil(usuario_id, acao, dados_acao)
    if bloqueio:
        return {'mensagem': bloqueio, 'proposta': None, 'uso': response.get('uso', {})}

    if acao in ('executar_lote', 'matricular_alunos') or tem_lote_em_dados:
        proposta, aviso_lote = _preparar_proposta_lote(
            dados_acao,
            response.get('alunos') or [],
            usuario_id,
            hoje_sp,
            response.get('explicacao'),
        )
        if aviso_lote:
            response['mensagem'] = aviso_lote
        elif not proposta:
            response['mensagem'] = 'Não consegui identificar os itens completos do lote. Poderia detalhar os nomes ou horários desejados?'

    elif acao == 'cadastrar_alunos':
        try:
            alunos = validar_alunos(response['alunos'], completos=False)
        except ConsultorError:
            raise ConsultorError('A IA retornou campos inválidos. Tente uma lista menor ou mais legível.', 502) from None
        
        fallback_exp = f"Preparei a inclusão de {len(alunos)} aluno(s) no estúdio. Você confirma o cadastro?"
        explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
        proposta = ConsultorModel.criar_proposta(usuario_id, alunos)
        if isinstance(proposta, dict):
            proposta['explicacao'] = explicacao

    elif acao == 'atualizar_aluno':
        nome_busca = (alvo.get('nome') or dados_acao.get('aluno_nome') or dados_acao.get('nome') or '').strip()
        if nome_busca:
            candidatos = AlunosModel.buscar_alunos_por_nome(nome_busca)
            if not candidatos:
                response['mensagem'] = f"Não encontrei nenhum aluno chamado '{nome_busca}' no estúdio. Poderia conferir o nome para alterarmos?"
            elif len(candidatos) > 1:
                nomes = ", ".join(c['nome'] for c in candidatos[:4])
                response['mensagem'] = f"Encontrei mais de um aluno com esse nome ({nomes}). Qual deles você deseja atualizar?"
            else:
                aluno = candidatos[0]
                dados_proposta = {
                    'aluno_id': aluno['id'],
                    'nome_atual': aluno['nome'],
                    'novo_nome': alvo.get('novo_nome') or dados_acao.get('novo_nome') or None,
                    'novo_telefone': alvo.get('novo_telefone') or dados_acao.get('novo_telefone') or None,
                    'novo_email': alvo.get('novo_email') or dados_acao.get('novo_email') or None
                }
                fallback_exp = f"Vou atualizar os dados cadastrais de {aluno['nome']} no estúdio. Você confirma essa alteração?"
                explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
                proposta = ConsultorModel.criar_proposta(
                    usuario_id, dados_proposta, tipo_acao='atualizar_aluno', explicacao_humana=explicacao
                )

    elif acao == 'remover_aluno':
        nome_busca = (alvo.get('nome') or dados_acao.get('aluno_nome') or dados_acao.get('nome') or '').strip()
        if nome_busca:
            candidatos = AlunosModel.buscar_alunos_por_nome(nome_busca)
            if not candidatos:
                response['mensagem'] = f"Não encontrei o aluno '{nome_busca}' na lista de alunos do estúdio."
            elif len(candidatos) > 1:
                nomes = ", ".join(c['nome'] for c in candidatos[:4])
                response['mensagem'] = f"Encontrei mais de um aluno com esse nome ({nomes}). Qual deles você deseja remover?"
            else:
                aluno = candidatos[0]
                dados_proposta = {'aluno_id': aluno['id'], 'aluno_nome': aluno['nome']}
                fallback_exp = f"Atenção: o aluno {aluno['nome']} será removido da lista de alunos do estúdio. Você confirma a exclusão?"
                explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
                proposta = ConsultorModel.criar_proposta(
                    usuario_id, dados_proposta, tipo_acao='remover_aluno', explicacao_humana=explicacao
                )

    elif acao == 'consultar_alunos':
        termo = (alvo.get('nome') or dados_acao.get('termo') or dados_acao.get('aluno_nome') or '').strip()
        dados_proposta = {'termo': termo}
        fallback_exp = f"Vou consultar a lista de alunos do estúdio para localizar '{termo or 'todos os alunos'}'. Você confirma a busca?"
        explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
        proposta = ConsultorModel.criar_proposta(
            usuario_id, dados_proposta, tipo_acao='consultar_alunos', explicacao_humana=explicacao
        )

    elif acao == 'consultar_turmas':
        termo = (dados_acao.get('termo') or dados_acao.get('nome') or '').strip()
        horario_raw = (dados_acao.get('horario') or dados_acao.get('horario_inicio') or '').strip() or _extrair_horario_texto(termo)
        horario = ''
        if horario_raw:
            try:
                horario = normalizar_horario(horario_raw, 'horário').strftime('%H:%M')
                if horario == termo or re.fullmatch(r'\d{1,2}\s*(?:h|:00|horas?)?', termo, re.IGNORECASE):
                    termo = ''
            except ValueError:
                horario = ''
        dados_proposta = {'termo': termo, 'horario': horario}
        filtro_txt = ', '.join(p for p in (termo, f'às {horario}' if horario else '') if p)
        fallback_exp = f"Vou buscar as informações das turmas ativas do estúdio{f' ({filtro_txt})' if filtro_txt else ''}. Você confirma a consulta?"
        explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
        proposta = ConsultorModel.criar_proposta(
            usuario_id, dados_proposta, tipo_acao='consultar_turmas', explicacao_humana=explicacao
        )

    elif acao == 'consultar_agenda':
        data_raw = (dados_acao.get('data') or '').strip()
        termo = (dados_acao.get('termo') or dados_acao.get('nome') or '').strip()
        horario_raw = (dados_acao.get('horario') or dados_acao.get('horario_inicio') or '').strip() or _extrair_horario_texto(termo)
        horario = ''
        if horario_raw:
            try:
                horario = normalizar_horario(horario_raw, 'horário').strftime('%H:%M')
            except ValueError:
                horario = ''
        pediu_todos = (
            data_raw.lower() in ('todos', 'todas', 'geral', '*', 'semana')
            or bool(re.search(r'\b(todos\s+os\s+dias|todas\s+as\s+aulas|todos\s+os\s+momentos)\b', mensagem or '', re.IGNORECASE))
        )
        if pediu_todos:
            data_str = 'todos'
            data_br = 'Todos os dias'
            dados_proposta = {
                'data': data_str,
                'data_formatada': data_br,
                'todos_os_dias': True,
                'horario': horario,
                'termo': termo,
            }
            fallback_exp = f"Vou consultar todas as aulas e alunos cadastrados no estúdio{f' ({horario})' if horario else ''}. Você confirma a consulta?"
        else:
            data_str = data_raw or hoje_sp.isoformat()
            data_br = _formatar_data_br(data_str)
            dados_proposta = {
                'data': data_str,
                'data_formatada': data_br,
                'todos_os_dias': False,
                'horario': horario,
                'termo': termo,
            }
            fallback_exp = f"Vou consultar a agenda de aulas e alunos programados para o dia {data_br}{f' às {horario}' if horario else ''}. Você confirma a consulta?"
        explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
        proposta = ConsultorModel.criar_proposta(
            usuario_id, dados_proposta, tipo_acao='consultar_agenda', explicacao_humana=explicacao
        )

    elif acao == 'criar_turma':
        nome = (dados_acao.get('nome') or '').strip()
        horario_ini_raw = (dados_acao.get('horario_inicio') or '').strip()
        if not nome or not horario_ini_raw:
            response['mensagem'] = 'Para criar uma nova turma, informe pelo menos o nome da turma e o horário de início (por exemplo: Pilates Manhã às 09:00).'
        else:
            try:
                h_ini = normalizar_horario(horario_ini_raw, 'horário de início')
                h_fim = calcular_horario_fim_padrao(h_ini, dados_acao.get('horario_fim'))
                tipo_rec = (dados_acao.get('tipo_recorrencia') or 'semanal').lower()
                if tipo_rec not in ('semanal', 'diaria', 'mensal', 'pontual'):
                    tipo_rec = 'semanal'
                d_ini = normalizar_data(dados_acao.get('data_inicio') or hoje_sp.isoformat(), 'data de início', obrigatorio=True)
                dias = normalizar_dias_semana(dados_acao.get('dias_semana')) if dados_acao.get('dias_semana') else ([d_ini.weekday()] if tipo_rec == 'semanal' else None)
                nomes_dias = [NOMES_DIAS_SEMANA[d] for d in (dias or []) if 0 <= d <= 6]
                dados_proposta = {
                    'nome': nome,
                    'horario_inicio': h_ini.strftime('%H:%M'),
                    'horario_fim': h_fim.strftime('%H:%M'),
                    'tipo_recorrencia': tipo_rec,
                    'dias_semana': dias,
                    'dias_semana_nomes': nomes_dias,
                    'data_inicio': d_ini.isoformat(),
                }
                dias_txt = ', '.join(nomes_dias) if nomes_dias else tipo_rec
                fallback_exp = f"Vou abrir a nova turma '{nome}' das {h_ini.strftime('%H:%M')} às {h_fim.strftime('%H:%M')} ({dias_txt}). Você confirma a criação desta turma?"
                explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
                proposta = ConsultorModel.criar_proposta(
                    usuario_id, dados_proposta, tipo_acao='criar_turma', explicacao_humana=explicacao
                )
            except ValueError as err:
                response['mensagem'] = f"Não foi possível preparar a turma: {err}."

    elif acao == 'atualizar_turma':
        nome_busca = (dados_acao.get('nome_busca') or dados_acao.get('nome') or '').strip()
        if not nome_busca:
            response['mensagem'] = 'Informe qual turma você deseja alterar.'
        else:
            candidatas = _buscar_turma_por_termo(nome_busca)
            if not candidatas:
                response['mensagem'] = f"Não encontrei nenhuma turma ativa chamada '{nome_busca}' no estúdio."
            elif len(candidatas) > 1:
                resumo = ', '.join(f"{t['nome']} ({t['horario_inicio']})" for t in candidatas[:4])
                response['mensagem'] = f"Encontrei mais de uma turma parecida ({resumo}). Qual delas você deseja alterar?"
            else:
                turma = candidatas[0]
                dias_novos = None
                nomes_dias_novos = None
                if dados_acao.get('dias_semana'):
                    try:
                        dias_novos = normalizar_dias_semana(dados_acao.get('dias_semana'))
                        nomes_dias_novos = [NOMES_DIAS_SEMANA[d] for d in (dias_novos or []) if 0 <= d <= 6]
                    except ValueError:
                        dias_novos = None
                dados_proposta = {
                    'turma_id': turma['id'],
                    'nome_atual': turma['nome'],
                    'horario_atual': f"{turma['horario_inicio']} às {turma['horario_fim']}",
                    'novo_nome': (dados_acao.get('novo_nome') or '').strip() or None,
                    'horario_inicio': (dados_acao.get('horario_inicio') or '').strip() or None,
                    'horario_fim': (dados_acao.get('horario_fim') or '').strip() or None,
                    'dias_semana': dias_novos,
                    'dias_semana_nomes': nomes_dias_novos,
                }
                fallback_exp = f"Vou atualizar as informações da turma '{turma['nome']}' no estúdio. Você confirma essa alteração?"
                explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
                proposta = ConsultorModel.criar_proposta(
                    usuario_id, dados_proposta, tipo_acao='atualizar_turma', explicacao_humana=explicacao
                )

    elif acao == 'remover_turma':
        nome_busca = (dados_acao.get('nome_busca') or dados_acao.get('nome') or '').strip()
        if not nome_busca:
            response['mensagem'] = 'Informe qual turma você deseja excluir.'
        else:
            candidatas = _buscar_turma_por_termo(nome_busca)
            if not candidatas:
                response['mensagem'] = f"Não encontrei nenhuma turma ativa chamada '{nome_busca}' no estúdio."
            elif len(candidatas) > 1:
                resumo = ', '.join(f"{t['nome']} ({t['horario_inicio']})" for t in candidatas[:4])
                response['mensagem'] = f"Encontrei mais de uma turma parecida ({resumo}). Qual delas você deseja excluir?"
            else:
                turma = candidatas[0]
                dados_proposta = {
                    'turma_id': turma['id'],
                    'turma_nome': turma['nome'],
                    'horario': f"{turma['horario_inicio']} às {turma['horario_fim']}",
                }
                fallback_exp = f"Atenção: a turma '{turma['nome']}' ({turma['horario_inicio']} às {turma['horario_fim']}) será removida do estúdio. Você confirma a exclusão?"
                explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
                proposta = ConsultorModel.criar_proposta(
                    usuario_id, dados_proposta, tipo_acao='remover_turma', explicacao_humana=explicacao
                )

    elif acao == 'consultar_financeiro':
        tipo_consulta = (dados_acao.get('tipo_consulta') or 'mensalidades').strip().lower()
        if tipo_consulta not in ('mensalidades', 'planos', 'resumo'):
            tipo_consulta = 'mensalidades'
        aluno_nome = (dados_acao.get('aluno_nome') or alvo.get('nome') or '').strip()
        status = (dados_acao.get('status') or '').strip().lower()
        aluno_id = None
        if aluno_nome and tipo_consulta == 'mensalidades':
            candidatos = AlunosModel.buscar_alunos_por_nome(aluno_nome)
            if len(candidatos) == 1:
                aluno_id = candidatos[0]['id']
                aluno_nome = candidatos[0]['nome']
        dados_proposta = {
            'tipo_consulta': tipo_consulta,
            'aluno_id': aluno_id,
            'aluno_nome': aluno_nome or None,
            'status': status or None,
        }
        fallback_exp = (
            'Vou consultar os planos disponíveis no estúdio. Você confirma a consulta?'
            if tipo_consulta == 'planos'
            else 'Vou consultar o resumo financeiro do mês atual no estúdio. Você confirma a consulta?'
            if tipo_consulta == 'resumo'
            else f"Vou consultar as mensalidades{f' de {aluno_nome}' if aluno_nome else ''} no sistema. Você confirma a consulta?"
        )
        explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
        proposta = ConsultorModel.criar_proposta(
            usuario_id, dados_proposta, tipo_acao='consultar_financeiro', explicacao_humana=explicacao
        )

    elif acao == 'vincular_plano':
        aluno_nome = (dados_acao.get('aluno_nome') or alvo.get('nome') or '').strip()
        plano_nome = (dados_acao.get('plano_nome') or '').strip()
        if not aluno_nome or not plano_nome:
            response['mensagem'] = 'Para vincular um plano, informe o nome do aluno e o nome do plano desejado.'
        else:
            alunos_cand = AlunosModel.buscar_alunos_por_nome(aluno_nome)
            planos_ativos = [p for p in FinanceiroModel.listar_planos() if p.get('ativo', True)]
            planos_cand = [p for p in planos_ativos if plano_nome.lower() in (p.get('nome') or '').lower()]
            if not alunos_cand:
                response['mensagem'] = f"Não encontrei nenhum aluno chamado '{aluno_nome}' no estúdio."
            elif len(alunos_cand) > 1:
                nomes = ', '.join(a['nome'] for a in alunos_cand[:4])
                response['mensagem'] = f"Encontrei mais de um aluno com esse nome ({nomes}). Qual deles receberá o plano?"
            elif not planos_cand:
                nomes_p = ', '.join(p['nome'] for p in planos_ativos) or 'nenhum plano ativo'
                response['mensagem'] = f"Não encontrei o plano '{plano_nome}'. Planos disponíveis: {nomes_p}."
            else:
                aluno = alunos_cand[0]
                plano = planos_cand[0]
                try:
                    dia_venc = int(dados_acao.get('dia_vencimento') or 10)
                except (ValueError, TypeError):
                    dia_venc = 10
                dia_venc = max(1, min(28, dia_venc))
                inicio_mes = date(hoje_sp.year, hoje_sp.month, 1).isoformat()
                inicio_em = (dados_acao.get('inicio_em') or '').strip() or inicio_mes
                if len(inicio_em) >= 7:
                    inicio_em = inicio_em[:7] + '-01'
                dados_proposta = {
                    'aluno_id': aluno['id'],
                    'aluno_nome': aluno['nome'],
                    'plano_id': plano['id'],
                    'plano_nome': plano['nome'],
                    'valor_ciclo': _formatar_moeda(plano['valor_ciclo']),
                    'duracao_meses': plano['duracao_meses'],
                    'dia_vencimento': dia_venc,
                    'inicio_em': inicio_em,
                }
                fallback_exp = (
                    f"Vou vincular o plano '{plano['nome']}' ({_formatar_moeda(plano['valor_ciclo'])}) "
                    f"para {aluno['nome']}, com vencimento no dia {dia_venc}. Você confirma?"
                )
                explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
                proposta = ConsultorModel.criar_proposta(
                    usuario_id, dados_proposta, tipo_acao='vincular_plano', explicacao_humana=explicacao
                )

    elif acao == 'registrar_pagamento':
        aluno_nome = (dados_acao.get('aluno_nome') or alvo.get('nome') or '').strip()
        if not aluno_nome:
            response['mensagem'] = 'Informe o nome do aluno para localizarmos a mensalidade e registrar o pagamento.'
        else:
            alunos_cand = AlunosModel.buscar_alunos_por_nome(aluno_nome)
            if not alunos_cand:
                response['mensagem'] = f"Não encontrei nenhum aluno chamado '{aluno_nome}' no estúdio."
            elif len(alunos_cand) > 1:
                nomes = ', '.join(a['nome'] for a in alunos_cand[:4])
                response['mensagem'] = f"Encontrei mais de um aluno com esse nome ({nomes}). De qual deles é o pagamento?"
            else:
                aluno = alunos_cand[0]
                inicio_mes = date(hoje_sp.year, hoje_sp.month, 1)
                mensalidades = FinanceiroModel.listar_mensalidades(
                    primeiro_dia_outro_mes(inicio_mes, -6),
                    primeiro_dia_outro_mes(inicio_mes, 6),
                    aluno['id'],
                    None,
                    incluir_atrasados=True,
                )
                abertas = [m for m in mensalidades if m.get('status_pagamento') in ('vencido', 'pendente', 'parcial')]
                if not abertas:
                    response['mensagem'] = f"{aluno['nome']} não possui mensalidades em aberto no momento."
                else:
                    mensalidade = abertas[0]
                    saldo_atual = _saldo_em_aberto(mensalidade)
                    pode_propor, aviso = _conferir_valor_da_baixa(
                        aluno['nome'], dados_acao.get('valor'), saldo_atual
                    )
                    if aviso:
                        response['mensagem'] = aviso
                    if not pode_propor:
                        return {'mensagem': aviso, 'proposta': None, 'uso': response.get('uso', {})}
                    valor_num = saldo_atual
                    meio = (dados_acao.get('meio') or 'pix').strip().lower()
                    if meio in ('cartão', 'cartao de credito', 'cartão de crédito', 'debito', 'débito'):
                        meio = 'cartao'
                    if meio not in ('pix', 'dinheiro', 'cartao', 'boleto', 'outro'):
                        meio = 'pix'
                    venc_br = _formatar_data_br(mensalidade.get('vencimento'))
                    dados_proposta = {
                        'aluno_id': aluno['id'],
                        'aluno_nome': aluno['nome'],
                        'mensalidade_id': mensalidade['id'],
                        'plano_nome': mensalidade.get('plano_nome') or 'Mensalidade',
                        'vencimento': venc_br,
                        'valor': f"{valor_num:.2f}",
                        'valor_formatado': _formatar_moeda(float(valor_num)),
                        'meio': meio,
                        'observacao': (dados_acao.get('observacao') or '').strip() or 'Registrado via FluirIA',
                    }
                    fallback_exp = (
                        f"Vou registrar o pagamento de {_formatar_moeda(float(valor_num))} via {meio.upper()} "
                        f"referente à mensalidade de {aluno['nome']} (vencimento {venc_br}). Você confirma?"
                    )
                    # Texto fixo: o valor exibido é sempre o que será gravado.
                    explicacao = f"{fallback_exp} {aviso}" if aviso else fallback_exp
                    proposta = ConsultorModel.criar_proposta(
                        usuario_id, dados_proposta, tipo_acao='registrar_pagamento', explicacao_humana=explicacao
                    )

    elif acao == 'gerar_relatorio':
        tipo_rel = (dados_acao.get('tipo_relatorio') or 'geral').strip().lower()
        if tipo_rel not in ('geral', 'alunos', 'turmas', 'frequencia', 'financeiro'):
            tipo_rel = 'geral'
        periodo = (dados_acao.get('periodo') or 'mes_atual').strip().lower()
        if periodo not in ('mes_atual', 'ultimos_30_dias', 'geral'):
            periodo = 'mes_atual'
        titulos_rel = {
            'geral': 'Relatório Geral 360º do Estúdio (Alunos, Turmas, Frequência e Financeiro)',
            'alunos': 'Relatório de Alunos, Planos e Matrículas',
            'turmas': 'Relatório de Turmas e Ocupação de Vagas',
            'frequencia': 'Relatório de Frequência, Presenças e Faltas',
            'financeiro': 'Relatório Financeiro Detalhado do Estúdio',
        }
        periodos_rel = {
            'mes_atual': f"Mês atual ({hoje_sp.strftime('%m/%Y')})",
            'ultimos_30_dias': 'Últimos 30 dias',
            'geral': 'Histórico completo do estúdio',
        }
        dados_proposta = {
            'tipo_relatorio': tipo_rel,
            'titulo_relatorio': titulos_rel[tipo_rel],
            'periodo': periodo,
            'periodo_descricao': periodos_rel[periodo],
        }
        fallback_exp = (
            f"Vou montar o {titulos_rel[tipo_rel]} referente a {periodos_rel[periodo].lower()} "
            f"para apresentar aqui na nossa conversa. Você confirma a geração deste relatório?"
        )
        explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
        proposta = ConsultorModel.criar_proposta(
            usuario_id, dados_proposta, tipo_acao='gerar_relatorio', explicacao_humana=explicacao
        )

    return {'mensagem': response['mensagem'], 'proposta': proposta, 'uso': response.get('uso', {})}


def confirmar_proposta(dados, usuario_id):
    usuario_id = autorizar(usuario_id)
    if not isinstance(dados, dict) or 'proposta_id' not in dados or dados.get('confirmar') is not True:
        raise ConsultorError('Revise os dados e confirme explicitamente a ação.', 400)

    try:
        proposta_id = str(uuid.UUID(dados['proposta_id']))
    except (ValueError, TypeError, AttributeError):
        raise ConsultorError('Identificador da proposta inválido.') from None

    perfil = _perfil_do_usuario(usuario_id)
    if perfil == 'professor' and _tem_secao(dados.get('dados'), SECOES_FINANCEIRAS):
        raise ConsultorError(MENSAGEM_SEM_FINANCEIRO, 403)
    if perfil == 'dev' and _tem_secao(dados.get('dados'), SECOES_CRIAR_TURMA):
        raise ConsultorError(MENSAGEM_DEV_TURMA, 403)

    if 'alunos' in dados and isinstance(dados['alunos'], list) and 'dados' not in dados:
        dados_confirmacao = validar_alunos(dados['alunos'], completos=True)
    elif isinstance(dados.get('dados'), dict):
        dados_lote = dict(dados['dados'])
        for secao in (
            'alunos_cadastrar', 'alunos_atualizar', 'alunos_remover',
            'turmas_criar', 'turmas_atualizar', 'turmas_remover',
            'matriculas', 'planos_vincular', 'pagamentos_registrar',
        ):
            if secao in dados_lote and isinstance(dados_lote[secao], list):
                if len(dados_lote[secao]) > LIMITE_ITENS_LOTE:
                    raise ConsultorError(f'Limite máximo de {LIMITE_ITENS_LOTE} itens excedido.', 400)
        if dados_lote.get('alunos_cadastrar'):
            dados_lote['alunos_cadastrar'] = validar_alunos(dados_lote['alunos_cadastrar'], completos=True)
        dados_confirmacao = {**dados, 'dados': dados_lote}
    else:
        dados_confirmacao = dados

    return ConsultorModel.confirmar(proposta_id, usuario_id, dados_confirmacao)


def validar_audio(data_url):
    if not isinstance(data_url, str) or len(data_url) > ((MAX_AUDIO_BYTES + 2) // 3) * 4 + 80:
        raise ConsultorError('O áudio deve ter no máximo 5 MB.')
    match = re.fullmatch(
        r'data:(audio/(?:webm|ogg|wav|mp4|mpeg))(?:;codecs=[^;,]+)?;base64,([A-Za-z0-9+/=]+)',
        data_url.strip(),
    )
    if not match:
        raise ConsultorError('Envie um áudio gravado em formato WebM, OGG, WAV, MP4 ou MP3 válido.')
    try:
        raw = base64.b64decode(match.group(2), validate=True)
        if not raw or len(raw) > MAX_AUDIO_BYTES:
            raise ValueError('size')
        return raw, match.group(1)
    except (ValueError, binascii.Error):
        raise ConsultorError('Áudio inválido ou muito grande (máximo de 5 MB).') from None


def transcrever_audio(dados, usuario_id):
    autorizar(usuario_id)
    if not isinstance(dados, dict) or set(dados) - {'audio'}:
        raise ConsultorError('Solicitação de áudio inválida para a FluirIA.')
    audio_raw, mime_type = validar_audio(dados.get('audio'))
    texto = transcrever_whisper(audio_raw, mime_type)
    return {'texto': texto[:6000], 'motor': 'whisper'}
