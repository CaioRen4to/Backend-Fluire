"""Prévia exclusivamente fictícia. Não consulta banco nem envia mensagens."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.cobranca_card_service import gerar_card_cobranca


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='preview_lembrete.png')
    args = parser.parse_args()
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = gerar_card_cobranca(nome='Mariana', plano='Pilates', vencimento='2026-11-22',
                               saldo='150.00', pix_disponivel=True, modo_teste=True)
    target.write_bytes(data)
    print(f'Prévia fictícia: 1080x1350, {len(data)} bytes; {target}')
