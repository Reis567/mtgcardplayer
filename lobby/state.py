"""Estado da sala de espera, igual para a pagina (carga inicial) e para o WebSocket."""


def build_lobby_state(lobby):
    players = []
    for lp in lobby.players.select_related('player', 'deck__commander').order_by('seat_position', 'joined_at'):
        commander = lp.deck.commander if lp.deck else None
        players.append({
            'id': str(lp.player.id),
            'nickname': lp.player.nickname,
            'slug': lp.player.slug,
            'photo_url': lp.player.photo_url,
            'avatar_color': lp.player.avatar_color or '#c9a24b',
            'is_ready': lp.is_ready,
            'is_bot': lp.player.is_bot,   # SALA
            'level': lp.player.bot_level if lp.player.is_bot else '',
            'reserved': lp.reserved,   # NOITE: confirmou a noite e ainda nao chegou
            'deck_id': str(lp.deck.id) if lp.deck else None,
            'deck_name': lp.deck.name if lp.deck else None,
            'commander_name': commander.name if commander else None,
            'commander_image': (commander.image_normal or '') if commander else '',
            'seat_position': lp.seat_position,
        })

    return {
        'id': str(lobby.id),
        'name': lobby.name,
        'status': lobby.status,
        'kind': lobby.kind,
        'player_count': len(players),
        'min_players': lobby.min_players,
        'max_players': lobby.max_players,
        'players': players,
        'can_start': lobby.can_start(),
        'game_id': str(lobby.game.id) if lobby.game else None,
    }
