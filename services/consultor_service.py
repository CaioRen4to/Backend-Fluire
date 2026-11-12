"""Bounded assistant: validate input, prepare proposals, confirm explicitly."""
import base64
import binascii
from datetime import date, datetime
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
from services.consultor_errors import ConsultorError
from services.consultor_provider import config, gerar_resposta, transcrever_whisper

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_AUDIO_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 20_000_000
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


def limpar_termos_tecnicos(texto_explicacao, fallback):
    if not texto_explicacao or not isinstance(texto_explicacao, str):
        return fallback
    texto_lower = texto_explicacao.lower()
    for padrao in TERMOS_TECNICOS_PROIBIDOS:
        if re.search(padrao, texto_lower, re.IGNORECASE):
            return fallback
    return texto_explicacao.strip()


def validar_alunos(alunos, completos=True):
    if not isinstance(alunos, list) or not 1 <= len(alunos) <= 20:
        raise ConsultorError('Envie de 1 a 20 alunos por cadastro.')
    resultado, emails, telefones = [], set(), set()
    for index, aluno in enumerate(alunos, 1):
        if not isinstance(aluno, dict) or set(aluno) - FIELDS:
            raise ConsultorError(f'Aluno {index}: campos permitidos são nome, email e telefone.')
        normalizado = {}
        for field, limit in (('nome', 200), ('email', 254), ('telefone', 30)):
            value = aluno.get(field)
            if value is None and not completos:
                value = ''
            if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
                raise ConsultorError(f'Aluno {index}: {field} inválido.')
            normalizado[field] = value.strip()
        if completos:
            if not all(normalizado.values()):
                raise ConsultorError(f'Aluno {index}: preencha nome, email e telefone antes de confirmar.')
            email = normalizado['email'].lower()
            if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
                raise ConsultorError(f'Aluno {index}: email inválido.')
            phone = normalizado['telefone']
            if not re.fullmatch(r'\+?[0-9 ()-.]+', phone):
                raise ConsultorError(f'Aluno {index}: telefone inválido.')
            phone = re.sub(r'\D', '', phone)
            if not 8 <= len(phone) <= 15:
                raise ConsultorError(f'Aluno {index}: telefone deve ter de 8 a 15 dígitos.')
            if email in emails or phone in telefones:
                raise ConsultorError('Há email ou telefone repetido na lista. Revise os alunos.', 409)
            emails.add(email)
            telefones.add(phone)
            normalizado.update(email=email, telefone=phone)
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


def _buscar_turma_por_termo(termo):
    termo_limpo = (termo or '').strip().lower()
    if not termo_limpo:
        return []
    turmas = TurmasModel.listar_turmas(apenas_ativas=True)
    exatas = [t for t in turmas if (t.get('nome') or '').strip().lower() == termo_limpo]
    if exatas:
        return exatas
    return [
        t for t in turmas
        if termo_limpo in (t.get('nome') or '').lower()
        or termo_limpo in (t.get('horario_inicio') or '')
    ]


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

    if acao == 'cadastrar_alunos':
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
        dados_proposta = {'termo': termo}
        fallback_exp = f"Vou buscar as informações das turmas ativas do estúdio{f' ({termo})' if termo else ''}. Você confirma a consulta?"
        explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
        proposta = ConsultorModel.criar_proposta(
            usuario_id, dados_proposta, tipo_acao='consultar_turmas', explicacao_humana=explicacao
        )

    elif acao == 'consultar_agenda':
        data_str = (dados_acao.get('data') or '').strip() or hoje_sp.isoformat()
        data_br = _formatar_data_br(data_str)
        dados_proposta = {'data': data_str, 'data_formatada': data_br}
        fallback_exp = f"Vou consultar a agenda de aulas e alunos programados para o dia {data_br}. Você confirma a consulta?"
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
                )
                abertas = [m for m in mensalidades if m.get('status_pagamento') in ('vencido', 'pendente', 'parcial')]
                if not abertas:
                    response['mensagem'] = f"{aluno['nome']} não possui mensalidades em aberto no momento."
                else:
                    mensalidade = abertas[0]
                    saldo_atual = float(mensalidade.get('saldo') or mensalidade.get('valor') or 0)
                    valor_raw = dados_acao.get('valor')
                    try:
                        valor_num = float(str(valor_raw).replace('R$', '').replace(',', '.').strip()) if valor_raw else saldo_atual
                        if valor_num <= 0 or valor_num > saldo_atual:
                            valor_num = saldo_atual
                    except (ValueError, TypeError):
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
                        'valor_formatado': _formatar_moeda(valor_num),
                        'meio': meio,
                        'observacao': (dados_acao.get('observacao') or '').strip() or 'Registrado via FluirIA',
                    }
                    fallback_exp = (
                        f"Vou registrar o pagamento de {_formatar_moeda(valor_num)} via {meio.upper()} "
                        f"referente à mensalidade de {aluno['nome']} (vencimento {venc_br}). Você confirma?"
                    )
                    explicacao = limpar_termos_tecnicos(response.get('explicacao'), fallback_exp)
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

    if 'alunos' in dados and isinstance(dados['alunos'], list):
        dados_confirmacao = validar_alunos(dados['alunos'], completos=True)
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
