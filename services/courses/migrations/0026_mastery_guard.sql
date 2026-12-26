CREATE TABLE learning_mastery_guards (
    binding text PRIMARY KEY REFERENCES learning_mastery_bindings(id),
    identity text NOT NULL,
    grants jsonb NOT NULL,
    token_limit bigint NOT NULL CHECK(token_limit > 0)
);
CREATE TABLE learning_mastery_spend (
    binding text NOT NULL REFERENCES learning_mastery_guards(binding),
    request text NOT NULL,
    reserved bigint NOT NULL CHECK(reserved > 0),
    used bigint CHECK(used >= 0 AND used <= reserved),
    created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(binding,request)
);
