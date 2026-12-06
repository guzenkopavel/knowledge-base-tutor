-- Dependencies close transitively when their underlying source is forgotten.
CREATE TABLE memory_source_dependencies (
    derived_id text NOT NULL REFERENCES memory_event_sources(service_id),
    basis_id text NOT NULL REFERENCES memory_event_sources(service_id),
    basis_rev integer NOT NULL CHECK (basis_rev > 0),
    PRIMARY KEY (derived_id,basis_id,basis_rev),
    CHECK (derived_id <> basis_id)
);
CREATE INDEX memory_source_dependencies_basis ON memory_source_dependencies(basis_id);
