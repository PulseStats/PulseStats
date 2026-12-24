-- The playtime badges are about the time a player spent playing, not AFK and not spectating: the packs' badges have
-- `active_playtime` as their stat. Loading a pack again keeps the infos an entity already has, so the badges a server
-- has are moved here. Only the ones on `playtime`, the packs' value until now, and only on a server that counts the
-- active playtime. The players' badges follow when their next session ends.

UPDATE pulsestats_info_values v
JOIN pulsestats_info_definitions d ON d.id = v.info_id AND d.info_key = 'stat'
JOIN pulsestats_entity_types t ON t.id = d.entity_type_id AND t.code = 'playtime_badge'
JOIN pulsestats_entity_types p ON p.server_id = t.server_id AND p.code = 'player'
JOIN pulsestats_stat_definitions s ON s.entity_type_id = p.id AND s.stat_key = 'active_playtime'
SET v.info_value = JSON_QUOTE('active_playtime')
WHERE JSON_UNQUOTE(v.info_value) = 'playtime';
