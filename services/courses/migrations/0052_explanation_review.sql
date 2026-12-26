-- Explanation complaints and their resolutions never modify assessment decisions.
CREATE TABLE learning_explanation_reports (
    id text PRIMARY KEY,
    binding text NOT NULL REFERENCES learning_mastery_bindings,
    message text NOT NULL,
    category text NOT NULL CHECK(category IN ('fact','delivery','recognition','insufficient','other')),
    reason text NOT NULL,
    reporter text NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    UNIQUE(binding,message)
);
CREATE TABLE learning_explanation_resolutions (
    report text PRIMARY KEY REFERENCES learning_explanation_reports,
    reviewer text NOT NULL,
    resolution text NOT NULL CHECK(resolution IN ('correct','dismiss')),
    correction text NOT NULL,
    reason text NOT NULL,
    created timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER immutable_explanation_report BEFORE UPDATE OR DELETE ON learning_explanation_reports
    FOR EACH ROW EXECUTE FUNCTION immutable_edition();
CREATE TRIGGER immutable_explanation_resolution BEFORE UPDATE OR DELETE ON learning_explanation_resolutions
    FOR EACH ROW EXECUTE FUNCTION immutable_edition();
