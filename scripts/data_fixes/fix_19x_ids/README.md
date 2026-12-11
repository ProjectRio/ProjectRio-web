# Fix swapped player IDs in 1.9.x games

A one-time data correction, run by hand. It is not an Alembic migration, so it never runs on deploy.

## The problem

In games uploaded from client 1.9.x (`game.version LIKE '1.9%'`, about March 2023 to April 2024), several
columns point to the character in the same roster slot (`character_game_summary.roster_loc`) on the
other team:

| Column | Rows affected (Dec 2026 data) |
|---|---|
| `event.batter_id`, `event.pitcher_id`, `event.catcher_id` | 870,156 events (about 88% of 1.9.x events) |
| `runner.runner_character_game_summary_id` | 211,403 runners (whole games, about 18% of 1.9.x games) |
| `fielding_summary.fielder_character_game_summary_id` | 69,031 rows (the same games) |

So per-player batting, pitching and fielding stats from that era credit the wrong player. Box-score
totals in `character_game_summary` are correct, which gives an independent check (see verify, V2 and V3).

The right team comes from `event.half_inning` (0 = team 0 bats, 1 = team 1 bats): the batter and
runners are on `team_id = half_inning`; the pitcher, catcher and fielders on `team_id = 1 - half_inning`.

## What the fix does

`fix_19x_ids.sql` replaces each wrong ID with the `character_game_summary` row that has the same
`game_id` and `roster_loc` on the correct team.

- It only touches 1.9.x games.
- It only touches rows whose current ID is on the wrong team, so a second run changes nothing.
- It runs in one transaction and leaves it open, so you can check before committing.

## How to run it

1. Take a backup of the database.
2. In `psql`, run `\i verify_19x.sql` to see the problem: the 1.9.x rows (`v19 = t`) show low
   `*_ok` and `*_match` shares, while 2.x rows are near 1.0.
3. In the same session, run `\i fix_19x_ids.sql`. It prints how many rows each table changed.
4. Run `\i verify_19x.sql` again. The 1.9.x shares should now match the 2.x ones.
5. Type `COMMIT;` if they do, or `ROLLBACK;` if not. Closing the session without `COMMIT` discards the change.

## How it was checked

- The same logic was run with DuckDB on a full export of the data (pull of 2026-12-07); the row
  counts above come from that run. The export has a `runner.game_id` column the live schema lacks, so
  this version takes a runner's game from its events instead.
- The SQL in this folder was also run on a small synthetic copy of the schema in `app/models.py`:
  it fixed every swapped row, left 2.x games alone, and changed nothing on a second run.
- It has not been run on PostgreSQL itself. A dry run on a staging copy (steps 2 to 5, ending in
  `ROLLBACK;`) is the safest first step.
