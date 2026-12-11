-- Project Rio: fix wrong-team character IDs in games recorded on client 1.9.x
-- ---------------------------------------------------------------------------
-- Problem: in games with game.version LIKE '1.9%', several columns point to the
-- character in the SAME roster slot (character_game_summary.roster_loc) on the
-- OTHER team:
--   event.batter_id, event.pitcher_id, event.catcher_id   -> ~88% of 1.9.x events
--   runner.runner_character_game_summary_id               -> ~18% of 1.9.x games (whole games)
--   fielding_summary.fielder_character_game_summary_id    -> same ~18% of games
-- Correct team, using event.half_inning (0 = away/team 0 bats, 1 = home/team 1 bats):
--   batter, runner  -> team_id = half_inning
--   pitcher, catcher, fielder -> team_id = 1 - half_inning
-- Fix: replace each wrong ID with the character_game_summary row that has the same
-- game_id and roster_loc on the correct team.
--
-- Safety:
--   * Only touches games with version LIKE '1.9%'.
--   * Only touches rows whose CURRENT id is on the wrong team, so running it twice
--     changes nothing the second time (idempotent; cannot double-flip).
--   * Runs in one transaction. Run verify_19x.sql before and after.
-- Written for PostgreSQL against the schema in app/models.py (runner has no game_id,
-- so a runner's game is taken from the events that reference it).
-- The logic was checked on a full copy of the data (pull of 2026-12-07): see README.md.

BEGIN;

-- 1) event: batter / pitcher / catcher ---------------------------------------
CREATE TEMP TABLE fix_event AS
SELECT e.id,
       nb.id AS new_batter_id,
       np.id AS new_pitcher_id,
       nc.id AS new_catcher_id
FROM event e
JOIN game g                     ON g.game_id = e.game_id AND g.version LIKE '1.9%'
JOIN character_game_summary ob  ON ob.id = e.batter_id
JOIN character_game_summary op  ON op.id = e.pitcher_id
LEFT JOIN character_game_summary oc ON oc.id = e.catcher_id
JOIN character_game_summary nb  ON nb.game_id = e.game_id AND nb.roster_loc = ob.roster_loc AND nb.team_id = e.half_inning
JOIN character_game_summary np  ON np.game_id = e.game_id AND np.roster_loc = op.roster_loc AND np.team_id = 1 - e.half_inning
LEFT JOIN character_game_summary nc ON nc.game_id = e.game_id AND nc.roster_loc = oc.roster_loc AND nc.team_id = 1 - e.half_inning
WHERE ob.team_id <> e.half_inning;          -- only rows that are currently wrong

UPDATE event
SET batter_id  = f.new_batter_id,
    pitcher_id = f.new_pitcher_id,
    catcher_id = COALESCE(f.new_catcher_id, event.catcher_id)
FROM fix_event f
WHERE event.id = f.id;

-- 2) runner ------------------------------------------------------------------
-- A runner row can be referenced by several events (same half-inning); take its game and
-- half-inning from those events and skip any runner whose events disagree.
CREATE TEMP TABLE runner_half AS
SELECT rid, MIN(game_id) AS game_id, MIN(half_inning) AS half_inning
FROM (
  SELECT e.runner_on_0 AS rid, e.game_id, e.half_inning FROM event e JOIN game g ON g.game_id = e.game_id AND g.version LIKE '1.9%' WHERE e.runner_on_0 IS NOT NULL
  UNION ALL SELECT e.runner_on_1, e.game_id, e.half_inning FROM event e JOIN game g ON g.game_id = e.game_id AND g.version LIKE '1.9%' WHERE e.runner_on_1 IS NOT NULL
  UNION ALL SELECT e.runner_on_2, e.game_id, e.half_inning FROM event e JOIN game g ON g.game_id = e.game_id AND g.version LIKE '1.9%' WHERE e.runner_on_2 IS NOT NULL
  UNION ALL SELECT e.runner_on_3, e.game_id, e.half_inning FROM event e JOIN game g ON g.game_id = e.game_id AND g.version LIKE '1.9%' WHERE e.runner_on_3 IS NOT NULL
) x
GROUP BY rid
HAVING COUNT(DISTINCT half_inning) = 1 AND COUNT(DISTINCT game_id) = 1;

CREATE TEMP TABLE fix_runner AS
SELECT r.id, n.id AS new_char_id
FROM runner r
JOIN runner_half h             ON h.rid = r.id
JOIN character_game_summary o  ON o.id = r.runner_character_game_summary_id
JOIN character_game_summary n  ON n.game_id = h.game_id AND n.roster_loc = o.roster_loc AND n.team_id = h.half_inning
WHERE o.team_id <> h.half_inning;

UPDATE runner
SET runner_character_game_summary_id = f.new_char_id
FROM fix_runner f
WHERE runner.id = f.id;

-- 3) fielding_summary ---------------------------------------------------------
-- fielding_summary <- contact_summary.fielding_summary_id <- pitch_summary.contact_summary_id <- event.pitch_summary_id
CREATE TEMP TABLE fix_fielding AS
SELECT fs.id, n.id AS new_char_id
FROM event e
JOIN game g                    ON g.game_id = e.game_id AND g.version LIKE '1.9%'
JOIN pitch_summary p           ON p.id = e.pitch_summary_id
JOIN contact_summary cs        ON cs.id = p.contact_summary_id
JOIN fielding_summary fs       ON fs.id = cs.fielding_summary_id
JOIN character_game_summary o  ON o.id = fs.fielder_character_game_summary_id
JOIN character_game_summary n  ON n.game_id = e.game_id AND n.roster_loc = o.roster_loc AND n.team_id = 1 - e.half_inning
WHERE o.team_id <> 1 - e.half_inning;

UPDATE fielding_summary
SET fielder_character_game_summary_id = f.new_char_id
FROM fix_fielding f
WHERE fielding_summary.id = f.id;

-- Row counts changed (Dec 2026 data: event 870,156; runner 211,403; fielding_summary 69,031)
SELECT 'event' AS tbl, COUNT(*) AS rows_fixed FROM fix_event
UNION ALL SELECT 'runner', COUNT(*) FROM fix_runner
UNION ALL SELECT 'fielding_summary', COUNT(*) FROM fix_fielding;

-- The transaction is left OPEN on purpose. In the same psql session, run \i verify_19x.sql
-- (it sees the uncommitted changes). If the 1.9.x rows now match the 2.x rows, type COMMIT;
-- otherwise ROLLBACK;. Ending the session without COMMIT discards everything.
