-- Once a coordinated transfer starts, local serving without the central
-- authority would allow an obsolete owner to be used after cutover or abort.
ALTER TABLE user_profile_transfer_gates
    ADD COLUMN requires_authority boolean NOT NULL DEFAULT false;

-- A transition may already have been reserved and closed before upgrading.
UPDATE user_profile_transfer_gates SET requires_authority=true
    WHERE closure_transition IS NOT NULL;
