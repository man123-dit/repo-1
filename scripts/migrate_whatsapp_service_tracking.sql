-- Migration: Add tracking columns & composite service uniqueness to eseba_dit.whatsapp_service
-- Safe to run multiple times (uses IF NOT EXISTS / DROP CONSTRAINT IF EXISTS).
-- Coordinate with Arvind / DB owner before applying to eseba_dit.

BEGIN;

-- 1. app_application: origin flag, source label, and multi-step phase progress
ALTER TABLE whatsapp_service.app_application
    ADD COLUMN IF NOT EXISTS submitted_from SMALLINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS submission_source VARCHAR(20),
    ADD COLUMN IF NOT EXISTS phase_status VARCHAR(50);

-- Optional check constraint for submitted_from (0 = portal/web, 1 = WhatsApp)
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'app_application_submitted_from_check'
          AND connamespace = 'whatsapp_service'::regnamespace
    ) THEN
        ALTER TABLE whatsapp_service.app_application
            ADD CONSTRAINT app_application_submitted_from_check
            CHECK (submitted_from IN (0, 1));
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_application_submitted_from
    ON whatsapp_service.app_application (submitted_from);

-- 2. app_status_history: direct application_no column for querying without joining app_application
--    (Populated strictly from API ApplicationNo; remains NULL until final submit returns it.)
ALTER TABLE whatsapp_service.app_status_history
    ADD COLUMN IF NOT EXISTS application_no VARCHAR(100);

CREATE INDEX IF NOT EXISTS idx_status_history_application_no
    ON whatsapp_service.app_status_history (application_no);

-- 3. config_service: composite unique key (eseba_service_id, department_id)
--    so different departments can share service IDs (e.g., 1, 2) without colliding.
ALTER TABLE whatsapp_service.config_service
    DROP CONSTRAINT IF EXISTS config_service_eseba_service_id_key;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'config_service_eseba_service_id_department_id_key'
          AND connamespace = 'whatsapp_service'::regnamespace
    ) THEN
        ALTER TABLE whatsapp_service.config_service
            ADD CONSTRAINT config_service_eseba_service_id_department_id_key
            UNIQUE (eseba_service_id, department_id);
    END IF;
END $$;

COMMIT;
