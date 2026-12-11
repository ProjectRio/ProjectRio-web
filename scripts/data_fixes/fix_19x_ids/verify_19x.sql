-- Verification for fix_19x_ids.sql. Run before (shows the problem) and after (should be clean).
-- PostgreSQL; each query compares 1.9.x games with 2.x games.

-- V1. Share of rows whose character is on the expected team (after fix: 1.0 everywhere)
SELECT (g.version LIKE '1.9%') AS v19, COUNT(*) AS n,
       AVG((b.team_id = e.half_inning)::int)     AS batter_ok,
       AVG((p.team_id = 1 - e.half_inning)::int) AS pitcher_ok,
       AVG((c.team_id = 1 - e.half_inning)::int) AS catcher_ok
FROM event e
JOIN game g ON g.game_id = e.game_id
JOIN character_game_summary b ON b.id = e.batter_id
JOIN character_game_summary p ON p.id = e.pitcher_id
LEFT JOIN character_game_summary c ON c.id = e.catcher_id
GROUP BY 1;

SELECT (g.version LIKE '1.9%') AS v19, COUNT(*) AS n,
       AVG((cr.team_id = e.half_inning)::int) AS runner0_ok
FROM event e
JOIN game g ON g.game_id = e.game_id
JOIN runner r ON r.id = e.runner_on_0
JOIN character_game_summary cr ON cr.id = r.runner_character_game_summary_id
GROUP BY 1;

SELECT (g.version LIKE '1.9%') AS v19, COUNT(*) AS n,
       AVG((cf.team_id = 1 - e.half_inning)::int) AS fielder_ok
FROM event e
JOIN game g ON g.game_id = e.game_id
JOIN pitch_summary p ON p.id = e.pitch_summary_id
JOIN contact_summary cs ON cs.id = p.contact_summary_id
JOIN fielding_summary fs ON fs.id = cs.fielding_summary_id
JOIN character_game_summary cf ON cf.id = fs.fielder_character_game_summary_id
GROUP BY 1;

-- V2. Independent check against box scores: hits and home runs counted from the pitch log
-- per batter must equal character_game_summary.hits / homeruns (after fix: share ~= 1.0, same as 2.x).
-- (result_of_ab: 7 single, 8 double, 9 triple, 10 home run)
WITH ev AS (
  SELECT e.game_id, e.batter_id,
         SUM(CASE WHEN e.result_of_ab IN (7,8,9,10) THEN 1 ELSE 0 END) AS h_log,
         SUM(CASE WHEN e.result_of_ab = 10 THEN 1 ELSE 0 END) AS hr_log
  FROM event e WHERE e.result_of_ab > 0 GROUP BY 1,2)
SELECT (g.version LIKE '1.9%') AS v19, COUNT(*) AS batter_games,
       AVG((ev.h_log = b.hits)::int)      AS hits_match,
       AVG((ev.hr_log = b.homeruns)::int) AS hr_match
FROM ev
JOIN character_game_summary b ON b.id = ev.batter_id
JOIN game g ON g.game_id = ev.game_id
GROUP BY 1;

-- V3. Strikeouts per pitcher from the log vs box (strikeouts_pitched)
WITH ev AS (
  SELECT e.game_id, e.pitcher_id, SUM(CASE WHEN e.result_of_ab = 1 THEN 1 ELSE 0 END) AS k_log
  FROM event e WHERE e.result_of_ab > 0 GROUP BY 1,2)
SELECT (g.version LIKE '1.9%') AS v19, COUNT(*) AS pitcher_games,
       AVG((ev.k_log = p.strikeouts_pitched)::int) AS k_match
FROM ev
JOIN character_game_summary p ON p.id = ev.pitcher_id
JOIN game g ON g.game_id = ev.game_id
GROUP BY 1;
