"""Only the player view and raw unit commands cross the worker boundary."""
import math

from sc2.ids.ability_id import AbilityId
from s2clientprotocol import raw_pb2 as raw, sc2api_pb2 as sc

ABILITIES = {ability.value for ability in AbilityId if ability.value}
METRICS = ('minerals', 'vespene', 'food_army', 'food_workers', 'food_used', 'food_cap', 'units', 'structures')


class ParticipantError(Exception):
    pass


def view(observation, start, starts, bounds):
    common = observation.player_common
    units = []
    for u in observation.raw_data.units:
        if u.alliance != raw.Self and (u.display_type != raw.Visible or u.is_blip or u.cloak == raw.Cloaked):
            continue
        unit = dict(tag=u.tag, type=u.unit_type, alliance=raw.Alliance.Name(u.alliance),
                    x=u.pos.x, y=u.pos.y, health=u.health, build=u.build_progress)
        if u.alliance == raw.Self:
            unit.update(orders=[o.ability_id for o in u.orders], energy=u.energy,
                        addon=u.add_on_tag, assigned=u.assigned_harvesters, ideal=u.ideal_harvesters)
        elif u.alliance == raw.Neutral:
            unit.update(mineral_contents=u.mineral_contents, vespene_contents=u.vespene_contents)
        units.append(unit)
    units.sort(key=lambda u: u['tag'])
    return dict(game_loop=observation.game_loop, start=start, starts=starts, bounds=bounds, units=units,
                **{k: getattr(common, k) for k in METRICS[:6]})


def actions(proposed, shown):
    if not isinstance(proposed, list) or len(proposed) > 64:
        raise ParticipantError('action response must be a list of at most 64 commands')
    own = {u['tag'] for u in shown['units'] if u['alliance'] == 'Self'}
    visible = {u['tag'] for u in shown['units']}
    x1, y1, x2, y2 = shown['bounds']
    result = []
    for cmd in proposed:
        if not isinstance(cmd, dict) or cmd.keys() - {'ability', 'units', 'point', 'target', 'queue'}:
            raise ParticipantError('only raw unit commands are allowed')
        ability, tags, queue = cmd.get('ability'), cmd.get('units'), cmd.get('queue', False)
        if (type(ability) is not int or ability not in ABILITIES or not isinstance(tags, list)
                or not 1 <= len(tags) <= 256 or any(type(tag) is not int or tag not in own for tag in tags)
                or type(queue) is not bool):
            raise ParticipantError('invalid ability, unit ownership, group size or queue flag')
        action = raw.ActionRawUnitCommand(ability_id=ability, unit_tags=tags, queue_command=queue)
        if 'point' in cmd:
            p = cmd['point']
            if ('target' in cmd or not isinstance(p, list) or len(p) != 2
                    or any(type(v) not in (int, float) or not -100000 < v < 100000 or not math.isfinite(v) for v in p)
                    or not x1 <= p[0] < x2 or not y1 <= p[1] < y2):
                raise ParticipantError('invalid map point')
            action.target_world_space_pos.x, action.target_world_space_pos.y = p
        elif 'target' in cmd:
            if type(cmd['target']) is not int or cmd['target'] not in visible:
                raise ParticipantError('target tag is not in the player view')
            action.target_unit_tag = cmd['target']
        result.append(sc.Action(action_raw=raw.ActionRaw(unit_command=action)))
    return result
