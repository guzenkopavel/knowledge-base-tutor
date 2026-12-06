-- A profile spans personas, so the extraction scheduler must efficiently
-- find all in-flight windows for the same application, tenant and user.
CREATE INDEX memory_engine_windows_profile_subject
  ON memory_engine_windows(app_id,tenant_id,user_id,window_id);
