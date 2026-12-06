-- Identifies this logical storage independently of network addresses. A
-- physical clone retains this identity and is not a distinct transfer target.
CREATE TABLE user_profile_storage_identity (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    storage_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid()
);
INSERT INTO user_profile_storage_identity (singleton) VALUES (true);
