"""Repair 1.9.x games whose play-by-play points at the wrong team.

Client 1.9.5 started labelling team 0 as away; Rio Web's upload code fixed which
player owns a box score on 2023-03-26 but kept sorting characters into its roster
lookup by the old labels until 2023-04-30. Games uploaded in between link every
batter, pitcher, catcher, runner and fielder to the character in the same roster
slot on the other team, and the star totals and plate appearances counted from
those links sit on that character too. The 1.9.5 beta games uploaded before
2023-03-26 also credit each box score to the other player.

Two later bulk updates each moved every event's batter, pitcher and catcher to
the other team: one on 2023-04-30, which repaired those three links in the games
above, and one around 2023-09-02 04:00 UTC, which moved them back in those games
and broke them in every 1.9.x game uploaded since 2023-04-30.

So in a 1.9.x game each kind of link is either right everywhere or wrong
everywhere, and the right character is always the one in the same roster slot on
the team the half-inning calls for. (A separate client glitch leaves one stale
runner row at a half-inning change in about a dozen games; this leaves it be.) The repair sets links by that rule rather
than moving them to the other team, so running it again changes nothing. A game
in any other state is reported and left alone.
"""

from dataclasses import dataclass

from sqlalchemy import text

# Box score columns Rio Web counts from the event log at upload, through the same
# roster lookup as the links. Everything else on character_game_summary comes
# from the client and is correct.
EVENT_COUNTED = (
    'plate_appearances',
    'offensive_star_swings', 'offensive_stars_used', 'offensive_stars_put_in_play',
    'offensive_star_successes', 'offensive_star_chances', 'offensive_star_chances_won',
    'defensive_star_pitches', 'defensive_stars_used', 'defensive_star_successes',
    'defensive_star_chances', 'defensive_star_chances_won',
)

# The same slot on the team the link should name.
_SLOT_ON_TEAM = (
    'SELECT m.id FROM character_game_summary cur '
    'JOIN character_game_summary m ON m.game_id = cur.game_id AND m.roster_loc = cur.roster_loc '
    'WHERE cur.id = {link} AND m.team_id = {team}'
)

_GAME_RUNNER_IDS = ' UNION '.join(
    f'SELECT runner_on_{k} FROM event WHERE game_id = :g AND runner_on_{k} IS NOT NULL' for k in range(4)
)

_GAME_FIELDING_IDS = (
    'SELECT cs.fielding_summary_id FROM event e '
    'JOIN pitch_summary ps ON ps.id = e.pitch_summary_id '
    'JOIN contact_summary cs ON cs.id = ps.contact_summary_id '
    'WHERE e.game_id = :g AND cs.fielding_summary_id IS NOT NULL'
)


@dataclass
class GameState:
    game_id: int
    version: str = None
    pitches: int = 0
    wrong_pitch_log: tuple = (0, 0, 0)  # batter, pitcher, catcher
    runners: int = 0
    wrong_runners: int = 0
    runners_across_halves: int = 0
    fielders: int = 0
    wrong_fielders: int = 0
    wrong_owners: int = 0
    roster_ok: bool = True
    empty: bool = False

    def kind(self, wrong, total):
        if wrong == 0:
            return 'right'
        return 'wrong' if wrong == total else 'mixed'

    @property
    def pitch_log(self):
        b, p, c = self.wrong_pitch_log
        if b == p == c:
            return self.kind(b, self.pitches)
        return 'mixed'

    @property
    def runner_links(self):
        return self.kind(self.wrong_runners, self.runners)

    @property
    def fielder_links(self):
        return self.kind(self.wrong_fielders, self.fielders)

    def plan(self):
        """What to repair, or why the game is left alone."""
        if self.version is None:
            return None, 'no such game'
        if not self.version.startswith('1.9.'):
            return None, f'client {self.version}: the bug only wrote 1.9.x games'
        if self.empty:
            return 'none', None
        if not self.roster_ok:
            return None, 'roster is not 9 + 9 distinct slots'
        if self.pitch_log == 'mixed':
            return None, 'pitch log partly wrong'
        if self.runner_links == 'wrong':
            if self.pitch_log != 'wrong' or self.fielder_links == 'mixed' or self.runners_across_halves:
                return None, 'runners wrong but the rest does not match the Mar-Apr 2023 pattern'
            return 'all_links', None
        if self.pitch_log == 'wrong':
            return 'pitch_log', None
        return ('owners_only', None) if self.wrong_owners else ('none', None)


def survey(session, game_id):
    g = {'g': game_id}
    st = GameState(game_id)
    st.version = session.execute(text('SELECT version FROM game WHERE game_id = :g'), g).scalar()
    roster = session.execute(text(
        'SELECT team_id, COUNT(DISTINCT roster_loc), COUNT(*) FROM character_game_summary '
        'WHERE game_id = :g GROUP BY team_id'), g).all()
    st.roster_ok = sorted(roster) == [(0, 9, 9), (1, 9, 9)]
    st.empty = not roster

    row = session.execute(text(
        'SELECT COUNT(*), '
        'SUM(CASE WHEN b.team_id <> e.half_inning THEN 1 ELSE 0 END), '
        'SUM(CASE WHEN p.team_id = e.half_inning THEN 1 ELSE 0 END), '
        'SUM(CASE WHEN c.team_id = e.half_inning THEN 1 ELSE 0 END) '
        'FROM event e '
        'JOIN character_game_summary b ON b.id = e.batter_id '
        'JOIN character_game_summary p ON p.id = e.pitcher_id '
        'JOIN character_game_summary c ON c.id = e.catcher_id '
        'WHERE e.game_id = :g'), g).one()
    st.pitches, st.wrong_pitch_log = row[0], tuple(int(x or 0) for x in row[1:])

    # A runner row can be shared by every pitch of an at-bat, so judge each row once.
    row = session.execute(text(
        'SELECT COUNT(*), SUM(CASE WHEN bad > 0 THEN 1 ELSE 0 END), SUM(CASE WHEN halves > 1 THEN 1 ELSE 0 END) FROM ('
        '  SELECT r.id, COUNT(DISTINCT e.half_inning) AS halves, '
        '         SUM(CASE WHEN rc.team_id <> e.half_inning THEN 1 ELSE 0 END) AS bad '
        '  FROM event e '
        '  JOIN runner r ON r.id IN (e.runner_on_0, e.runner_on_1, e.runner_on_2, e.runner_on_3) '
        '  JOIN character_game_summary rc ON rc.id = r.runner_character_game_summary_id '
        '  WHERE e.game_id = :g GROUP BY r.id) per_runner'), g).one()
    st.runners, st.wrong_runners, st.runners_across_halves = row[0], int(row[1] or 0), int(row[2] or 0)

    row = session.execute(text(
        'SELECT COUNT(*), SUM(CASE WHEN fc.team_id = e.half_inning THEN 1 ELSE 0 END) '
        'FROM event e '
        'JOIN pitch_summary ps ON ps.id = e.pitch_summary_id '
        'JOIN contact_summary cs ON cs.id = ps.contact_summary_id '
        'JOIN fielding_summary f ON f.id = cs.fielding_summary_id '
        'JOIN character_game_summary fc ON fc.id = f.fielder_character_game_summary_id '
        'WHERE e.game_id = :g'), g).one()
    st.fielders, st.wrong_fielders = row[0], int(row[1] or 0)

    st.wrong_owners = session.execute(text(
        'SELECT COUNT(*) FROM character_game_summary c JOIN game ON game.game_id = c.game_id '
        'WHERE c.game_id = :g AND c.user_id <> CASE WHEN c.team_id = 0 '
        'THEN game.away_player_id ELSE game.home_player_id END'), g).scalar()
    return st


def _set_pitch_log(session, g):
    slot = lambda link, team: _SLOT_ON_TEAM.format(link=link, team=team)
    session.execute(text(
        'UPDATE event SET '
        f'batter_id = ({slot("event.batter_id", "event.half_inning")}), '
        f'pitcher_id = ({slot("event.pitcher_id", "1 - event.half_inning")}), '
        f'catcher_id = ({slot("event.catcher_id", "1 - event.half_inning")}) '
        'WHERE game_id = :g'), g)


def _set_runners(session, g):
    half = ('(SELECT MIN(e.half_inning) FROM event e WHERE e.game_id = :g '
            'AND runner.id IN (e.runner_on_0, e.runner_on_1, e.runner_on_2, e.runner_on_3))')
    session.execute(text(
        'UPDATE runner SET runner_character_game_summary_id = '
        f'({_SLOT_ON_TEAM.format(link="runner.runner_character_game_summary_id", team=half)}) '
        f'WHERE id IN ({_GAME_RUNNER_IDS})'), g)


def _set_fielders(session, g):
    half = ('(SELECT e.half_inning FROM event e '
            'JOIN pitch_summary ps ON ps.id = e.pitch_summary_id '
            'JOIN contact_summary cs ON cs.id = ps.contact_summary_id '
            'WHERE cs.fielding_summary_id = fielding_summary.id)')
    session.execute(text(
        'UPDATE fielding_summary SET fielder_character_game_summary_id = '
        f'({_SLOT_ON_TEAM.format(link="fielding_summary.fielder_character_game_summary_id", team="1 - " + half)}) '
        f'WHERE id IN ({_GAME_FIELDING_IDS})'), g)


def _set_owners(session, g):
    session.execute(text(
        'UPDATE character_game_summary SET user_id = ('
        'SELECT CASE WHEN character_game_summary.team_id = 0 THEN game.away_player_id ELSE game.home_player_id END '
        'FROM game WHERE game.game_id = character_game_summary.game_id) '
        'WHERE game_id = :g'), g)


def _move_event_counts(session, g):
    """Move the event-counted totals to the character they belong to.

    Upload credited each one to the other team's character in the same slot, so
    the values swap across each slot pair. Stars spent also depended on that
    character: a captain-capable character who isn't the team's captain pays two
    stars for a star pitch or for a star swing that makes contact, everyone else
    one. Those are corrected by the difference in cost, counted from the (now
    corrected) events, so whatever else upload counted is kept as it was.
    """
    cols = ', '.join(EVENT_COUNTED)
    rows = session.execute(text(
        f'SELECT c.id, c.team_id, c.roster_loc, '
        f'CASE WHEN ch.captain = 1 AND NOT c.captain THEN 2 ELSE 1 END AS cost, {cols} '
        'FROM character_game_summary c JOIN character ch ON ch.char_id = c.char_id '
        'WHERE c.game_id = :g'), g).mappings().all()
    by_slot = {(r['team_id'], r['roster_loc']): r for r in rows}

    contact_swings = dict(session.execute(text(
        'SELECT e.batter_id, COUNT(*) FROM event e JOIN pitch_summary ps ON ps.id = e.pitch_summary_id '
        'WHERE e.game_id = :g AND ps.type_of_swing = 3 AND ps.contact_summary_id IS NOT NULL '
        'GROUP BY e.batter_id'), g).all())
    star_pitches = dict(session.execute(text(
        'SELECT e.pitcher_id, COUNT(*) FROM event e JOIN pitch_summary ps ON ps.id = e.pitch_summary_id '
        'WHERE e.game_id = :g AND ps.star_pitch = 1 GROUP BY e.pitcher_id'), g).all())

    for r in rows:
        other = by_slot[(1 - r['team_id'], r['roster_loc'])]
        new = {col: other[col] for col in EVENT_COUNTED}
        extra = r['cost'] - other['cost']
        new['offensive_stars_used'] += contact_swings.get(r['id'], 0) * extra
        new['defensive_stars_used'] += star_pitches.get(r['id'], 0) * extra
        session.execute(text(
            'UPDATE character_game_summary SET '
            + ', '.join(f'{col} = :{col}' for col in EVENT_COUNTED)
            + ' WHERE id = :id'), {**new, 'id': r['id']})


def repair_game(session, game_id):
    """Survey one game and repair it. Returns (plan, reason, state); does not commit."""
    st = survey(session, game_id)
    plan, reason = st.plan()
    g = {'g': game_id}
    if plan in ('pitch_log', 'all_links'):
        _set_pitch_log(session, g)
    if plan == 'all_links':
        _set_runners(session, g)
        if st.fielders:
            _set_fielders(session, g)
        _move_event_counts(session, g)
    if plan is not None and st.wrong_owners:
        _set_owners(session, g)
    return plan, reason, st


def games_in_scope(session):
    return [row[0] for row in session.execute(text(
        "SELECT game_id FROM game WHERE version LIKE '1.9.%' ORDER BY date_time_end"))]
