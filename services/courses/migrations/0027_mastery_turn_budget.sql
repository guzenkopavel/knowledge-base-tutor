CREATE TABLE learning_mastery_turns (
    id text PRIMARY KEY,
    binding text NOT NULL REFERENCES learning_mastery_bindings(id),
    token_limit bigint NOT NULL CHECK(token_limit > 0)
);
ALTER TABLE learning_mastery_commands ADD COLUMN root_turn text REFERENCES learning_mastery_turns(id);
-- Existing reply commands belong to the preceding turn, not a fresh budget.
WITH ordered AS (
    SELECT id,binding,created,
      count(*) FILTER (WHERE payload->>'purpose' IS DISTINCT FROM 'reply')
      OVER (PARTITION BY binding ORDER BY created,id) AS grp
    FROM learning_mastery_commands WHERE kind='turn'
), roots AS (
    SELECT DISTINCT ON (binding,grp) id,binding,grp FROM ordered ORDER BY binding,grp,created,id
)
INSERT INTO learning_mastery_turns(id,binding,token_limit)
SELECT r.id,r.binding,coalesce(g.token_limit,250000)
FROM roots r LEFT JOIN learning_mastery_guards g ON g.binding=r.binding;
WITH ordered AS (
    SELECT id,binding,created,
      count(*) FILTER (WHERE payload->>'purpose' IS DISTINCT FROM 'reply')
      OVER (PARTITION BY binding ORDER BY created,id) AS grp
    FROM learning_mastery_commands WHERE kind='turn'
), roots AS (
    SELECT DISTINCT ON (binding,grp) id,binding,grp FROM ordered ORDER BY binding,grp,created,id
)
UPDATE learning_mastery_commands c SET root_turn=r.id FROM ordered o
JOIN roots r ON (r.binding,r.grp)=(o.binding,o.grp) WHERE c.id=o.id;
ALTER TABLE learning_mastery_spend
    ADD COLUMN root_turn text REFERENCES learning_mastery_turns(id),
    ADD COLUMN command text REFERENCES learning_mastery_commands(id);
CREATE INDEX mastery_turn_spend ON learning_mastery_spend(binding,root_turn);
