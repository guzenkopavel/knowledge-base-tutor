-- NULL identifies older/internal decisions that did not verify a destination
-- gate and therefore cannot authorize opening it.
ALTER TABLE user_profile_ownership_decisions ADD COLUMN destination_gate_epoch bigint
    CHECK (destination_gate_epoch IS NULL OR
           destination_gate_epoch BETWEEN 0 AND 9223372036854775806);
