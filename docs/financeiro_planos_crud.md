# CRUD de planos financeiros

Todas as rotas abaixo exigem o JWT de uma conta interna no cabeçalho
`Authorization: Bearer <token>`.

## Catálogo de planos

As rotas já existentes são `GET /financeiro/planos` e
`POST /financeiro/planos`. As novas rotas são:

- `GET /financeiro/planos/5`: consulta um plano, inclusive inativo.
- `PUT /financeiro/planos/5`: atualiza nome, descrição, duração, valor e,
  opcionalmente, `ativo`. Envie os campos obrigatórios completos:

```json
{
  "nome": "Pilates trimestral",
  "descricao": "Três meses",
  "duracao_meses": 3,
  "valor_ciclo": "450.00",
  "ativo": true
}
```

- `DELETE /financeiro/planos/5`: desativa (`ativo=false`), sem remover
  vínculos, mensalidades ou pagamentos anteriores. `PUT` com `ativo=true`
  reativa o mesmo registro; o nome e a duração são únicos no catálogo.

Alterar o catálogo afeta novas contratações; cada vínculo antigo mantém as
cópias originais do preço e da duração em `aluno_planos`.

## Plano contratado por um aluno

O vínculo já pode ser criado com
`POST /financeiro/alunos/3/plano`. Para encontrar seu identificador, use:

- `GET /financeiro/alunos/3/planos`: lista vínculos atuais e históricos com
  `aluno_plano_id`. A listagem de mensalidades também devolve esse ID.

Para trocar o vínculo 9 a partir de novembro:

`PUT /financeiro/alunos/3/planos/9`

```json
{
  "plano_id": 5,
  "inicio_em": "2026-11-01",
  "dia_vencimento": 10
}
```

Para cancelar o vínculo 9 a partir de novembro:

`DELETE /financeiro/alunos/3/planos/9?a_partir=2026-11-01`

A data informada deve ser o primeiro dia do mês atual ou de um mês futuro e
estar dentro da vigência do vínculo. A troca encerra o vínculo anterior,
cancela apenas suas mensalidades afetadas e cria outro vínculo com novas
mensalidades. O cancelamento encerra o vínculo e cancela suas mensalidades
afetadas, mantendo meses anteriores. Quando o período começa no primeiro mês
do vínculo, a situação antiga passa a `cancelado`; caso contrário, passa a
`encerrado` e seu fim é ajustado.

Se alguma mensalidade afetada tem pagamento vinculado, mesmo ainda não
confirmado, a operação responde `409` sem alterar dados. A equipe deve
conferir e regularizar esse pagamento antes de tentar de novo. A troca também
responde `409` se o novo período se sobrepõe a outro vínculo ativo do aluno.

Erros de validação respondem `400`; aluno, vínculo ou plano inexistente
respondem `404`. Nenhuma alteração SQL de esquema é necessária.
