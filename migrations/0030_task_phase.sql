-- The stage a task's work is in (project-state 5.3). It is independent of the lifecycle, a
-- close proposal, and blockers, and NULL means no one has said; states written before this
-- column carry NULL rather than a guess. Checkpoints frozen at close keep their own columns.
ALTER TABLE task_state
    ADD COLUMN phase TEXT
        CHECK (phase IN ('planned', 'working', 'verifying', 'waiting_user',
                         'waiting_external', 'blocked'));
