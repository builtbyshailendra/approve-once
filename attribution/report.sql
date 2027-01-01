-- The tables come from attribute.py: cases (one row per case ID), runs (one row per grading run), results (one row
-- per case reported by a run) and pair (the two answers being compared, as 'older' and 'newer').

-- name: views
CREATE TEMP VIEW nodes AS
    SELECT id, 'old' AS grader, v1 AS node FROM cases WHERE v1 IS NOT NULL
    UNION ALL SELECT id, 'new', v2 FROM cases WHERE v2 IS NOT NULL;

CREATE TEMP VIEW shared AS
    SELECT id FROM cases WHERE v1 IS NOT NULL AND v2 IS NOT NULL AND input = 'same' AND requirement = 'same';

-- A case's outcome for one answer and one grader, over all the runs. It counts only if at least two runs reported it
-- and all of them agree. Runs that disagree leave it unresolved; too few reports leave it missing. Neither is a fail.
CREATE TEMP VIEW outcome AS
    SELECT n.id, r.answer, n.grader,
           count(s.status) AS reported,
           sum(s.status = 'passed') AS passed,
           CASE WHEN count(s.status) < 2 THEN 'missing'
                WHEN sum(s.status = 'passed') = count(s.status) THEN 'pass'
                WHEN sum(s.status = 'passed') = 0 THEN 'fail'
                ELSE 'unresolved' END AS outcome
    FROM nodes n
    JOIN runs r ON r.grader = n.grader
    LEFT JOIN results s ON s.run = r.run AND s.node = n.node
    GROUP BY n.id, r.answer, n.grader;

-- Shared cases with a clear pass or fail in all four cells: both answers, both graders. Every score is on this set.
CREATE TEMP VIEW common AS
    SELECT id FROM shared
    WHERE id NOT IN (SELECT id FROM outcome WHERE answer IN ((SELECT answer FROM pair WHERE role = 'older'), (SELECT answer FROM pair WHERE role = 'newer')) AND outcome NOT IN ('pass', 'fail'));

CREATE TEMP VIEW cell AS
    SELECT o.id, c.family, c.rule,
           max(CASE WHEN o.answer = (SELECT answer FROM pair WHERE role = 'older') AND o.grader = 'old' THEN o.outcome = 'pass' END) AS older_old,
           max(CASE WHEN o.answer = (SELECT answer FROM pair WHERE role = 'older') AND o.grader = 'new' THEN o.outcome = 'pass' END) AS older_new,
           max(CASE WHEN o.answer = (SELECT answer FROM pair WHERE role = 'newer') AND o.grader = 'old' THEN o.outcome = 'pass' END) AS newer_old,
           max(CASE WHEN o.answer = (SELECT answer FROM pair WHERE role = 'newer') AND o.grader = 'new' THEN o.outcome = 'pass' END) AS newer_new
    FROM outcome o JOIN cases c USING (id)
    WHERE o.id IN (SELECT id FROM common) AND o.answer IN ((SELECT answer FROM pair WHERE role = 'older'), (SELECT answer FROM pair WHERE role = 'newer'))
    GROUP BY o.id;

-- name: per_case
SELECT id, family, rule, older_old, older_new, newer_old, newer_new FROM cell ORDER BY id;

-- name: coverage
-- For each answer and grader: how many shared cases passed, failed, stayed unresolved or went missing.
SELECT o.answer, o.grader,
       sum(o.outcome = 'pass') AS pass, sum(o.outcome = 'fail') AS fail,
       sum(o.outcome = 'unresolved') AS unresolved, sum(o.outcome = 'missing') AS missing
FROM outcome o WHERE o.id IN (SELECT id FROM shared) AND o.answer IN ((SELECT answer FROM pair WHERE role = 'older'), (SELECT answer FROM pair WHERE role = 'newer'))
GROUP BY o.answer, o.grader ORDER BY o.answer = (SELECT answer FROM pair WHERE role = 'newer'), o.grader = 'new';

-- name: left_out
-- Shared cases that aren't in the common set, and why.
SELECT o.id, o.answer, o.grader, o.outcome, o.reported, o.passed
FROM outcome o WHERE o.id IN (SELECT id FROM shared) AND o.id NOT IN (SELECT id FROM common)
  AND o.answer IN ((SELECT answer FROM pair WHERE role = 'older'), (SELECT answer FROM pair WHERE role = 'newer')) AND o.outcome NOT IN ('pass', 'fail')
ORDER BY o.id, o.answer, o.grader;

-- name: paired
-- With each grader: cases only the newer answer passes (wins), only the older one passes (losses), and ties.
SELECT 'old' AS grader, sum(newer_old AND NOT older_old) AS wins, sum(older_old AND NOT newer_old) AS losses,
       sum(older_old AND newer_old) AS both_pass, sum(NOT older_old AND NOT newer_old) AS both_fail FROM cell
UNION ALL
SELECT 'new', sum(newer_new AND NOT older_new), sum(older_new AND NOT newer_new),
       sum(older_new AND newer_new), sum(NOT older_new AND NOT newer_new) FROM cell;

-- name: families
SELECT family, count(*) AS cases,
       sum(newer_old AND NOT older_old) AS wins_old, sum(older_old AND NOT newer_old) AS losses_old,
       sum(newer_new AND NOT older_new) AS wins_new, sum(older_new AND NOT newer_new) AS losses_new
FROM cell GROUP BY family ORDER BY min(id);

-- name: changed_judgments
-- The same answer, judged differently by the two graders.
SELECT id, rule, (SELECT answer FROM pair WHERE role = 'older') AS answer, older_old AS old, older_new AS new FROM cell WHERE older_old != older_new
UNION ALL
SELECT id, rule, (SELECT answer FROM pair WHERE role = 'newer'), newer_old, newer_new FROM cell WHERE newer_old != newer_new
ORDER BY id;

-- name: reversals
-- Cases where the grader changes who is ahead.
SELECT id, family, rule, older_old, newer_old, older_new, newer_new FROM cell
WHERE (newer_old - older_old) != (newer_new - older_new) ORDER BY id;

-- name: panel
-- Cases that the two graders don't share, or that changed their requests or what they ask for. Shown for every answer,
-- and never part of a score above.
SELECT c.id, c.family, c.v1, c.v2, c.input, c.requirement, o.answer, o.grader, o.outcome
FROM cases c JOIN outcome o USING (id)
WHERE c.id NOT IN (SELECT id FROM shared) AND o.answer IN ((SELECT answer FROM pair WHERE role = 'older'), (SELECT answer FROM pair WHERE role = 'newer'))
ORDER BY c.id, o.answer = (SELECT answer FROM pair WHERE role = 'newer'), o.grader = 'new';

-- name: headline
-- What a dashboard would show: each answer with its own grader, on every case that grader has.
SELECT o.answer, o.grader, count(*) AS cases, sum(o.outcome = 'pass') AS pass,
       sum(o.outcome NOT IN ('pass', 'fail')) AS unclear
FROM outcome o
WHERE (o.answer = (SELECT answer FROM pair WHERE role = 'older') AND o.grader = 'old') OR (o.answer = (SELECT answer FROM pair WHERE role = 'newer') AND o.grader = 'new')
GROUP BY o.answer, o.grader ORDER BY o.answer = (SELECT answer FROM pair WHERE role = 'newer');
