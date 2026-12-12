"""`flask repair-1-9-team-links`: see team_links_2023.py for what and why."""

import click
from flask import current_app as app

from ..models import db
from .team_links_2023 import games_in_scope, repair_game


@app.cli.command('repair-1-9-team-links')
@click.option('--apply', is_flag=True, help='Write the repairs. Without it, only report what would change.')
@click.option('--game', 'game_ids', multiple=True, type=int, help='Only this game, by its stored decimal game_id. Repeatable.')
def repair_1_9_team_links(apply, game_ids):
    """Point 1.9.x play-by-play at the right team's characters.

    Each game is surveyed and repaired in its own transaction; one that matches
    none of the known patterns is reported and left alone. Safe to run again.
    """
    ids = list(game_ids) or games_in_scope(db.session)
    counts, owners, skipped = {}, 0, []
    for game_id in ids:
        try:
            plan, reason, st = repair_game(db.session, game_id)
            if apply:
                db.session.commit()
            else:
                db.session.rollback()
        except Exception as e:
            db.session.rollback()
            plan, reason, st = None, f'error: {e}', None
        counts[plan] = counts.get(plan, 0) + 1
        if plan is not None and st.wrong_owners:
            owners += 1
        if plan is None:
            skipped.append((game_id, reason))

    click.echo(('Repaired' if apply else 'Would repair (dry run)') + f' in {db.engine.url.database}, {len(ids)} games:')
    for plan, label in (('all_links', 'every link, and the totals counted from them'),
                        ('pitch_log', 'batter, pitcher and catcher'),
                        ('owners_only', 'box score owners only'),
                        ('none', 'nothing to repair'),
                        (None, 'left alone')):
        if plan in counts:
            click.echo(f'  {counts[plan]:>6}  {label}')
    if owners:
        click.echo(f'  ({owners} of the games above also had box scores credited to the wrong player)')
    for game_id, reason in skipped:
        click.echo(f'  left alone {format(game_id, "X")} ({game_id}): {reason}')
