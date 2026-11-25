"""Card de lembrete gerado offline, sem dados persistidos ou chamadas externas."""
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
FONTES = ROOT / 'assets' / 'cobranca'
CREME = '#F4DFBA'
AREIA = '#ECD09C'
BRONZE = '#9C680C'
TEXTO = '#2C2315'
TITULO = '#543612'


def _fonte(tamanho, editorial=False):
    return ImageFont.truetype(str(FONTES / ('CormorantGaramond.ttf' if editorial else 'Inter.ttf')), tamanho)


def _texto(valor):
    texto = ' '.join(str(valor).split())
    if not texto or len(texto) > 500:
        raise ValueError('Texto do card vazio ou longo demais')
    return texto


def _bloco(draw, texto, xy, largura, tamanho, *, editorial=False, linhas=2, cor=TEXTO):
    """Ajusta até palavras sem espaços, preservando todo o conteúdo."""
    for size in range(tamanho, 21, -1):
        font = _fonte(size, editorial)
        partes, atual = [], ''
        for char in texto:
            if draw.textlength(atual + char, font=font) > largura:
                # Prefere quebra de palavra, mas suporta nomes sem espaços.
                corte = atual.rfind(' ')
                if corte > 0:
                    partes.append(atual[:corte])
                    atual = atual[corte + 1:] + char
                else:
                    partes.append(atual)
                    atual = char
            else:
                atual += char
        partes.append(atual.strip())
        if len(partes) <= linhas:
            for i, linha in enumerate(partes):
                draw.text((xy[0], xy[1] + i * (size + 9)), linha, font=font, fill=cor)
            return
    raise ValueError('Texto não cabe no card com legibilidade')


def gerar_card_cobranca(*, nome: str, plano: str, vencimento: str, saldo: str,
                       pix_disponivel: bool = False, modo_teste: bool = False) -> bytes:
    nome, plano = _texto(nome), _texto(plano)
    venc = date.fromisoformat(vencimento)
    try:
        valor = Decimal(saldo)
    except InvalidOperation as exc:
        raise ValueError('Saldo inválido') from exc
    if not valor.is_finite() or valor <= 0:
        raise ValueError('Saldo deve ser positivo e finito')
    dinheiro = f'{valor:,.2f}'.replace(',', '_').replace('.', ',').replace('_', '.')
    canvas = Image.new('RGB', (1080, 1350), AREIA)
    draw = ImageDraw.Draw(canvas)
    # Ornamentos suaves, sem competir com as informações da mensalidade.
    draw.ellipse((760, -230, 1360, 370), fill='#E4C48A')
    draw.arc((-380, 880, 380, 1640), 230, 355, fill='#D7B778', width=3)
    sombra = Image.new('RGBA', canvas.size)
    ImageDraw.Draw(sombra).rounded_rectangle((55, 53, 1025, 1295), radius=38, fill=(84, 54, 18, 24))
    canvas = Image.alpha_composite(canvas.convert('RGBA'), sombra.filter(ImageFilter.GaussianBlur(14)))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((48, 40, 1032, 1280), radius=34, fill=CREME)
    logo = Image.open(ROOT / 'artifacts' / 'logo-fluire.png').convert('RGBA')
    logo.thumbnail((380, 125), Image.Resampling.LANCZOS)
    canvas.alpha_composite(logo, (92, 92))
    draw.text((94, 248), 'UM LEMBRETE COM CARINHO', font=_fonte(22), fill=BRONZE)
    _bloco(draw, f'Olá, {nome}', (90, 292), 880, 64, editorial=True, linhas=2, cor=TITULO)
    draw.text((94, 455), 'Seu cuidado merece continuidade.', font=_fonte(28), fill=TEXTO)
    draw.line((94, 519, 986, 519), fill='#D5B880', width=2)
    draw.text((94, 557), 'SEU PLANO', font=_fonte(20), fill=BRONZE)
    _bloco(draw, plano, (90, 594), 885, 46, editorial=True, linhas=2, cor=TITULO)
    draw.text((94, 725), 'VENCIMENTO', font=_fonte(20), fill=BRONZE)
    draw.text((92, 765), venc.strftime('%d/%m/%Y'), font=_fonte(37), fill=TEXTO)
    # A data atual usa o mesmo fuso de negócio da cobrança.
    from zoneinfo import ZoneInfo
    from datetime import datetime
    hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    selo = 'VENCE HOJE' if venc == hoje else ('EM ABERTO' if venc < hoje else 'A VENCER')
    draw.rounded_rectangle((694, 755, 984, 812), radius=28, fill='#ECD09C')
    draw.text((839, 782), selo, anchor='mm', font=_fonte(21), fill=TITULO)
    draw.text((94, 868), 'SALDO EM ABERTO', font=_fonte(20), fill=BRONZE)
    _bloco(draw, f'R$ {dinheiro}', (86, 899), 900, 105, editorial=True, linhas=1, cor=TITULO)
    if pix_disponivel:
        draw.rounded_rectangle((92, 1052, 988, 1115), radius=18, fill='#ECD09C')
        draw.text((540, 1083), 'As chaves Pix estão na mensagem abaixo.', anchor='mm', font=_fonte(25), fill=TITULO)
    draw.text((540, 1160), 'Já pagou? Envie seu comprovante na conversa.', anchor='mm', font=_fonte(23), fill=TEXTO)
    draw.text((540, 1201), 'Obrigada por fazer parte da Fluire.', anchor='mm', font=_fonte(25, True), fill=TITULO)
    if modo_teste:
        draw.text((540, 1315), 'MODO TESTE · DADOS FICTÍCIOS · NÃO PAGAR', anchor='mm', font=_fonte(20), fill=TEXTO)
    output = BytesIO()
    canvas.convert('RGB').save(output, format='PNG', optimize=True)
    resultado = output.getvalue()
    if len(resultado) >= 500_000:
        raise ValueError('Card excede o limite de 500 KB')
    return resultado
