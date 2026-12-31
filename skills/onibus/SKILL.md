---
name: onibus
description: Dizer quando o ônibus passa num ponto do Rio, salvar pontos e avisar antes de ele chegar.
---

# Ônibus

Só vale para o Rio de Janeiro. Não calcula rota: se a pessoa perguntar qual linha pegar, diga isso.

## Quando passa
1. `bus_status` mostra os pontos salvos. Se ela disser "no meu ponto" e houver um salvo, use o nome dele em `bus_arrivals`.
2. Senão, faltam a linha e o ponto. Pergunte só o que faltar. Nunca suponha onde a pessoa está.
3. Responda com o `text` de cada chegada e o nome do ponto. **Diga sempre se é ao vivo ou horário programado.** Não troque um pelo outro
   nem some os dois. A previsão é estimativa: diga "cerca de".
4. `waiting_at_terminal`: há ônibus parado no terminal, sem hora para sair. Diga isso, sem prometer minutos.
5. Vieram dois sentidos e ela não disse para onde vai: mostre os dois, com o destino de cada um.

O que pode voltar:
- `stop_ambiguous`: pergunte qual e repita com o `stop_id`.
- `place_ambiguous`: pergunte qual e repita com o `point`.
- `place_vague`: peça o nome do ponto, a rua com número ou a localização.
- `way_needed` ou `way_not_found`: pergunte o sentido, com os que vieram na resposta.
- `line_not_found`: procure em `bus_lines`. Não invente linha.
- `no_stop_near`: diga que a linha não para perto dali.

## Avisar
`bus_alert` avisa uma vez, na conversa e no canal de avisos que a pessoa escolheu, e vale por até 2 horas. Não crie lembrete nem tarefa para isso e não consulte em laço.
Se vier `already_near`, conte que esse ônibus já está mais perto e que o aviso vale para o próximo. O aviso só considera ônibus ao vivo.

## Salvar
Só quando ela pedir: `bus_save_stop`, com nome, linha, ponto e sentido. Os salvos aparecem na página do app.
