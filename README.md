# Musica no Chat

Manda letras de música no chat do Block Strike (MSI App Player), linha por linha.

## Como usar

1. Abra o `iniciar.bat` e clique em **Sim** quando o Windows pedir administrador. Precisa disso porque o MSI App Player roda como admin.
2. Clique em **🔍 Buscar letra**, digite o nome da música e dê dois cliques no resultado. As que têm **♪** saem no ritmo da música.
3. Na primeira vez, abra o chat no jogo, aponte o mouse em "Para escrever a mensagem..." e aperte **F7**.
4. Escolha a música e aperte **F8** com o jogo aberto.
   - **No ritmo:** aperte F8 no mesmo instante em que der play na música (Spotify, YouTube...). Se preferir o botão **Tocar** da janela, ele conta 3 segundos: dê play quando chegar no 0.
   - **Intervalo fixo:** manda uma linha a cada X segundos (deslize "Intervalo entre linhas").

Se a busca não achar a música, copie a letra num site e use **📋 Colar letra**. Dois cliques numa linha da letra fazem a música começar dali.

| Tecla | Ação |
|-------|------|
| F7 | grava a caixa de texto do chat |
| F8 | toca / pausa |
| F9 | para |
| F10 | próxima música |

## Ajustes

- **Adiantar (ritmo):** manda cada linha um pouco antes, porque digitar leva quase 1 segundo. Se as mensagens chegam atrasadas, aumente; se chegam adiantadas, diminua.
- Linhas da música muito próximas (menos de 1,5s) saem juntas numa mensagem, separadas por ` / `, pra não tomar kick por spam.
- No `config.json`: `max_caracteres` (100, o limite do chat), `teclas_enviar` (Tab + Enter), `modo` (`colar` ou `digitar`).
