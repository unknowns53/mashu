-- Whether an agent's quote of the user is enough to admit or replace a rule, or the rule waits
-- for the user's review. 0 is off, 1 is on; without a row it is off.
ALTER TABLE setting DROP CONSTRAINT setting_name_check;
ALTER TABLE setting DROP CONSTRAINT setting_value_check;
ALTER TABLE setting ADD CONSTRAINT setting_name_check CHECK (name IN (
    'total_capacity', 'memory_capacity', 'always_capacity', 'topic_capacity',
    'project_capacity', 'card_overflow_capacity', 'task_card_capacity',
    'task_detail_capacity', 'temporary_capacity', 'content_limit',
    'ruling_count', 'ruling_chars', 'ruling_words_chars', 'agent_approval'
));
ALTER TABLE setting ADD CONSTRAINT setting_value_check CHECK (CASE name
    WHEN 'content_limit' THEN value BETWEEN 20 AND 1000
    WHEN 'ruling_count' THEN value BETWEEN 1 AND 50
    WHEN 'ruling_chars' THEN value BETWEEN 20 AND 1000
    WHEN 'ruling_words_chars' THEN value BETWEEN 20 AND 1000
    WHEN 'agent_approval' THEN value IN (0, 1)
    ELSE value BETWEEN 50 AND 20000
END);
