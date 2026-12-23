# Visual e perfis

Como a interface e a entrada no app funcionam desde a repaginação de dezembro de 2026.

## Entrada e perfis

1. **Código da mesa** (`/login/`): pedido uma vez por aparelho; a sessão dura um ano.
   O valor vem da variável de ambiente `MTG_ACCESS_CODE`.
2. **Quem vai jogar?** (`/perfis/`): o jogador escolhe o próprio rosto. Não há senha por
   perfil, como no LifeCounter.
3. O perfil escolhido fica na sessão (`player_id`). O WebSocket identifica o jogador só
   pela sessão; nada que venha na URL é aceito.

`accounts.middleware.TableAccessMiddleware` exige o código e um perfil em todas as
páginas (APIs respondem 401 em JSON).

### De onde vêm os perfis

Os perfis pré-definidos (nome, cor e foto) são copiados do LifeCounter:

    python manage.py sync_lifecounter_profiles
    python manage.py sync_lifecounter_profiles --map Reis2=reis   # liga um perfil antigo
    python manage.py sync_lifecounter_profiles --hide-others      # esconde os demais

O comando pode ser repetido à vontade: atualiza nome, cor e foto de quem já existe.
Perfis escondidos (`active=False`) somem da tela de escolha, mas mantêm decks e histórico.
Qualquer pessoa com o código da mesa pode criar um perfil novo em `/perfis/novo/`.

As fotos ficam em `MEDIA_ROOT/profiles` (variável `DJANGO_MEDIA_ROOT`), fora do
repositório, sempre como JPEG quadrado de até 512 px.

## Sistema visual

Direção: mesa de jogo à noite. Fundo de feltro escuro, latão como acento, texto cor de
osso. A cor de cada jogador é o único tom vivo: aparece no anel do avatar, nos assentos
da sala e na mesa.

| Arquivo | Conteúdo |
| --- | --- |
| `static/css/tokens.css` | Cores, fontes, ícones, símbolos de mana e avatares. Carregado em todas as telas. |
| `static/css/app.css` | Componentes das páginas (botões, painéis, formulários, navegação...). Não é carregado na mesa de jogo. |
| `static/js/app.js` | `UI.icon`, `UI.avatar`, `UI.mana`, `UI.pips`, `UI.art`, `UI.toast`, `UI.escapeHtml`. |
| `static/img/icons.svg` | Sprite de ícones sólidos (Phosphor, licença MIT). |
| `templates/base.html` | Base de todas as páginas, com a navegação. |
| `accounts/templatetags/ui.py` | `{% icon %}`, `{% avatar %}`, `{% asset %}`, `\|mana`, `\|pips`, `\|art` (disponíveis sem `{% load %}`). |

Regras:

- **Sem emojis.** Todo ícone sai do sprite: `{% icon 'sword' %}` no template,
  `UI.icon('sword')` no JavaScript.
- Custos de mana e identidade de cor usam os símbolos oficiais (`|mana`, `|pips`).
- Fontes: Marcellus nos títulos, Instrument Sans no texto e nos números.
- Ao mudar CSS, JS ou o sprite, troque `ASSET_VERSION` em `mtg_cards/settings.py` para o
  navegador buscar a versão nova.
- A mesa de jogo (`game/templates/game/game.html`) tem folha de estilos própria e usa só
  `tokens.css`, porque os nomes de classe dela colidem com os de `app.css`.
