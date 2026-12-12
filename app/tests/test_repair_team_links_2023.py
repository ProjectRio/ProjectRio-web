"""`flask repair-1-9-team-links` on synthetic games, in in-memory SQLite.

Each game is built right, broken the way Rio Web broke 1.9.x games in 2023,
repaired, and compared with the original. Needs no server and writes nothing real.
"""

import pytest
from sqlalchemy import create_engine, text

from app.models import db
from app.repairs.team_links_2023 import EVENT_COUNTED, repair_game

AWAY_USER, HOME_USER = 1, 2
CAPTAIN_CAPABLE = 10  # a character who pays two stars when not the team's captain
ORDINARY = 20

# (half_inning, batter slot, pitcher slot, star swing, contact, star pitch, fielder slot)
PITCHES = [
    (0, 0, 0, True, True, False, 3),
    (0, 1, 0, False, False, True, None),
    (1, 0, 0, True, True, True, 5),
    (1, 2, 0, True, False, False, None),
]


@pytest.fixture
def conn():
    engine = create_engine('sqlite://')
    db.metadata.create_all(engine)
    with engine.connect() as c:
        c.execute(text('INSERT INTO character (char_id, chemistry_table_id, captain) VALUES '
                       f'({CAPTAIN_CAPABLE}, 1, 1), ({ORDINARY}, 1, 0)'))
        yield c


def cgs_id(game_id, team, slot):
    return game_id * 100 + team * 10 + slot


def build_game(c, game_id, version='1.9.6'):
    """A correct game. Away slot 0 is captain-capable but not captain; home slot 0 is not."""
    c.execute(text('INSERT INTO game (game_id, away_player_id, home_player_id, version, date_time_end) '
                   'VALUES (:g, :a, :h, :v, 0)'), dict(g=game_id, a=AWAY_USER, h=HOME_USER, v=version))
    for team in (0, 1):
        for slot in range(9):
            c.execute(text(
                'INSERT INTO character_game_summary (id, game_id, char_id, user_id, character_position_summary_id, '
                'team_id, roster_loc, captain, ' + ', '.join(EVENT_COUNTED) + ') VALUES (:id, :g, :ch, :u, 0, :t, :s, :cap, '
                + ', '.join(':' + col for col in EVENT_COUNTED) + ')'),
                dict(id=cgs_id(game_id, team, slot), g=game_id, ch=CAPTAIN_CAPABLE if (team, slot) == (0, 0) else ORDINARY,
                     u=HOME_USER if team else AWAY_USER, t=team, s=slot, cap=slot == 4,
                     **{col: 0 for col in EVENT_COUNTED}))
    totals = {}
    add = lambda cid, col, n=1: totals.setdefault(cid, {}).__setitem__(col, totals.get(cid, {}).get(col, 0) + n)
    for n, (half, bat, pit, swing, contact, star_pitch, fielder) in enumerate(PITCHES):
        rid = eid = game_id * 100 + n
        batter, pitcher = cgs_id(game_id, half, bat), cgs_id(game_id, 1 - half, pit)
        contact_id = fielding_id = None
        if contact:
            contact_id = rid
            if fielder is not None:
                fielding_id = rid
                c.execute(text('INSERT INTO fielding_summary (id, fielder_character_game_summary_id) VALUES (:i, :f)'),
                          dict(i=fielding_id, f=cgs_id(game_id, 1 - half, fielder)))
            c.execute(text('INSERT INTO contact_summary (id, fielding_summary_id, primary_result) VALUES (:i, :f, 2)'),
                      dict(i=contact_id, f=fielding_id))
        c.execute(text('INSERT INTO pitch_summary (id, contact_summary_id, type_of_swing, star_pitch) VALUES (:i, :c, :s, :p)'),
                  dict(i=rid, c=contact_id, s=3 if swing else 1, p=int(star_pitch)))
        c.execute(text('INSERT INTO runner (id, runner_character_game_summary_id, initial_base, result_base) VALUES (:i, :b, 0, 0)'),
                  dict(i=rid, b=batter))
        c.execute(text('INSERT INTO event (id, game_id, event_num, half_inning, batter_id, pitcher_id, catcher_id, '
                       'runner_on_0, pitch_summary_id) VALUES (:i, :g, :n, :h, :b, :p, :c, :r, :ps)'),
                  dict(i=eid, g=game_id, n=n, h=half, b=batter, p=pitcher, c=cgs_id(game_id, 1 - half, 1), r=rid, ps=rid))
        add(batter, 'plate_appearances')
        if swing:
            add(batter, 'offensive_star_swings')
            add(batter, 'offensive_stars_used', 2 if contact and (half, bat) == (0, 0) else 1)
        if star_pitch:
            add(pitcher, 'defensive_star_pitches')
            add(pitcher, 'defensive_stars_used', 2 if (1 - half, pit) == (0, 0) else 1)
    for cid, cols in totals.items():
        c.execute(text('UPDATE character_game_summary SET ' + ', '.join(f'{k} = :{k}' for k in cols) + ' WHERE id = :id'),
                  dict(cols, id=cid))


def snapshot(c, game_id):
    g = dict(g=game_id)
    return {
        'events': c.execute(text('SELECT id, batter_id, pitcher_id, catcher_id FROM event WHERE game_id = :g ORDER BY id'), g).all(),
        'runners': c.execute(text('SELECT id, runner_character_game_summary_id FROM runner WHERE id / 100 = :g ORDER BY id'), g).all(),
        'fielders': c.execute(text('SELECT id, fielder_character_game_summary_id FROM fielding_summary WHERE id / 100 = :g ORDER BY id'), g).all(),
        'box': c.execute(text('SELECT id, user_id, ' + ', '.join(EVENT_COUNTED) + ' FROM character_game_summary '
                              'WHERE game_id = :g ORDER BY id'), g).all(),
    }


def other_slot(sql_col):
    """SQL that moves a link to the same slot on the other team, as the 2023 bugs did."""
    return (f'(SELECT m.id FROM character_game_summary cur JOIN character_game_summary m '
            f'ON m.game_id = cur.game_id AND m.roster_loc = cur.roster_loc AND m.team_id <> cur.team_id '
            f'WHERE cur.id = {sql_col})')


def break_pitch_log(c, game_id):
    c.execute(text(f'UPDATE event SET batter_id = {other_slot("event.batter_id")}, pitcher_id = {other_slot("event.pitcher_id")}, '
                   f'catcher_id = {other_slot("event.catcher_id")} WHERE game_id = :g'), dict(g=game_id))


def break_everything(c, game_id, owners=False):
    """Mar 26 - Apr 30 2023: every link and every event-counted total on the other team."""
    break_pitch_log(c, game_id)
    c.execute(text(f'UPDATE runner SET runner_character_game_summary_id = {other_slot("runner.runner_character_game_summary_id")} '
                   'WHERE id / 100 = :g'), dict(g=game_id))
    c.execute(text(f'UPDATE fielding_summary SET fielder_character_game_summary_id = '
                   f'{other_slot("fielding_summary.fielder_character_game_summary_id")} WHERE id / 100 = :g'), dict(g=game_id))
    rows = {(r.team_id, r.roster_loc): r for r in c.execute(text(
        'SELECT id, team_id, roster_loc, char_id, captain, ' + ', '.join(EVENT_COUNTED) + ' FROM character_game_summary '
        'WHERE game_id = :g'), dict(g=game_id)).mappings()}
    contact = {r[0]: r[1] for r in c.execute(text(
        'SELECT e.batter_id, COUNT(*) FROM event e JOIN pitch_summary ps ON ps.id = e.pitch_summary_id '
        'WHERE e.game_id = :g AND ps.type_of_swing = 3 AND ps.contact_summary_id IS NOT NULL GROUP BY e.batter_id'), dict(g=game_id))}
    pitches = {r[0]: r[1] for r in c.execute(text(
        'SELECT e.pitcher_id, COUNT(*) FROM event e JOIN pitch_summary ps ON ps.id = e.pitch_summary_id '
        'WHERE e.game_id = :g AND ps.star_pitch = 1 GROUP BY e.pitcher_id'), dict(g=game_id))}
    cost = lambda r: 2 if r['char_id'] == CAPTAIN_CAPABLE and not r['captain'] else 1
    for (team, slot), r in rows.items():
        o = rows[(1 - team, slot)]
        new = {col: o[col] for col in EVENT_COUNTED}
        # upload priced the other character's star swings and pitches at this character's cost
        new['offensive_stars_used'] += contact.get(r['id'], 0) * (cost(r) - cost(o))
        new['defensive_stars_used'] += pitches.get(r['id'], 0) * (cost(r) - cost(o))
        c.execute(text('UPDATE character_game_summary SET ' + ', '.join(f'{k} = :{k}' for k in new) + ' WHERE id = :id'),
                  dict(new, id=r['id']))
    if owners:
        c.execute(text('UPDATE character_game_summary SET user_id = CASE WHEN team_id = 0 THEN :h ELSE :a END '
                       'WHERE game_id = :g'), dict(g=game_id, a=AWAY_USER, h=HOME_USER))


@pytest.mark.parametrize('brk, plan', [
    (break_everything, 'all_links'),
    (lambda c, g: break_everything(c, g, owners=True), 'all_links'),
    (break_pitch_log, 'pitch_log'),
])
def test_repair_restores_the_game_and_a_second_run_changes_nothing(conn, brk, plan):
    build_game(conn, 1)
    right = snapshot(conn, 1)
    brk(conn, 1)
    assert snapshot(conn, 1) != right

    assert repair_game(conn, 1)[0] == plan
    assert snapshot(conn, 1) == right
    assert repair_game(conn, 1)[0] == 'none'
    assert snapshot(conn, 1) == right


def test_a_right_game_is_untouched(conn):
    build_game(conn, 1)
    right = snapshot(conn, 1)
    assert repair_game(conn, 1)[0] == 'none'
    assert snapshot(conn, 1) == right


def test_other_clients_are_refused_even_when_flipped(conn):
    build_game(conn, 1, version='2.1.1')
    break_pitch_log(conn, 1)
    broken = snapshot(conn, 1)
    plan, reason, _ = repair_game(conn, 1)
    assert plan is None and '2.1.1' in reason
    assert snapshot(conn, 1) == broken


def test_a_partly_wrong_pitch_log_is_left_alone(conn):
    build_game(conn, 1)
    conn.execute(text(f'UPDATE event SET batter_id = {other_slot("event.batter_id")} WHERE id = 100'))
    broken = snapshot(conn, 1)
    assert repair_game(conn, 1)[0] is None
    assert snapshot(conn, 1) == broken
