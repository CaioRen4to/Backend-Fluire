# Mensagem de cobrança pelo WhatsApp

Modelo oficial usado pelo workflow `Fluire - Cobrança diária WhatsApp`.

```text
💧 *FLUIRE*
_Cuidando do seu ritmo, dentro e fora dos treinos._

Olá, *{nome do aluno}*! Tudo bem?

Identificamos que sua mensalidade do plano *{nome do plano}*, com vencimento em *{data de vencimento}*, possui saldo pendente de *R$ {saldo}*.

🔑 *Chave PIX demonstrativa:*
`financeiro@pix.fluire.invalid`

Após o pagamento, envie o comprovante para nossa equipe. Caso já tenha realizado o pagamento, desconsidere esta mensagem.

Atenciosamente,
*Equipe Fluire*
```

A imagem `logo-fluire.png`, originada do frontend oficial, fica armazenada no volume persistente do n8n em `/home/node/.n8n/logo-fluire.png`. O nó `Ler logo Fluire` fornece a imagem em base64 puro ao endpoint `sendMedia` da Evolution, e o texto acima segue como legenda UTF-8.
