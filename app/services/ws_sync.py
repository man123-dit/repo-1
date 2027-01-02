"""Real-time Stage 2 dual-write adapter for DIT's `eseba_dit.whatsapp_service` schema.

Every write is:
  - Trigger-safe: sets `search_path=whatsapp_service` so `fn_capture_row_audit()` writes to `audit_log`.
  - Metadata-only: never stores raw PDF/image binary blobs (only `storage_uri`, `certificate_uri`, checksums).
  - Non-blocking on failure: logs a warning and never breaks the live citizen/webhook flow.
  - Enabled automatically on PostgreSQL when `WS_DATABASE_URL` is set, or derived by replacing the
    database name in `DATABASE_URL` with `eseba_dit` (disable with `WS_SYNC_ENABLED=false`).
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from urllib.parse import urlparse, urlunparse

from flask import current_app
from sqlalchemy import create_engine, text

DEPARTMENTS = [
    (5, "Revenue Department"),
    (2, "Employment Exchange, Manipur"),
]

SERVICES = [
    (5, 1, "PRC", "Permanent Resident Certificate"),
    (5, 2, "DOM", "Domicile Certificate"),
    (5, 3, "INC", "Income Certificate"),
    (5, 4, "OBC", "OBC Certificate"),
    (5, 12, "SC", "SC Certificate"),
    (5, 13, "ST", "ST Certificate"),
]

_ENGINE = None
_ENGINE_URL = None
_CONFIG_SEEDED = False


def _normalize_pg_url(url: str) -> str:
    if url.startswith(("postgres://", "postgresql://")):
        return "postgresql+psycopg://" + url.split("://", 1)[1]
    return url


def _target_url() -> str | None:
    enabled = current_app.config.get("WS_SYNC_ENABLED")
    if enabled is None:
        enabled = os.getenv("WS_SYNC_ENABLED", "true").lower() == "true"
    if not enabled:
        return None
    explicit = (current_app.config.get("WS_DATABASE_URL") or os.getenv("WS_DATABASE_URL", "")).strip()
    if explicit:
        return _normalize_pg_url(explicit)
    src = (os.getenv("DATABASE_URL", "") or "").strip()
    if not src or not src.startswith(("postgres://", "postgresql://", "postgresql+")):
        return None
    parsed = urlparse(src)
    replaced = parsed._replace(path="/eseba_dit")
    return _normalize_pg_url(urlunparse(replaced))


def get_engine():
    global _ENGINE, _ENGINE_URL
    url = _target_url()
    if not url:
        return None
    if _ENGINE is None or _ENGINE_URL != url:
        _ENGINE = create_engine(
            url,
            pool_pre_ping=True,
            pool_size=3,
            max_overflow=5,
            connect_args={"options": "-c search_path=whatsapp_service"},
        )
        _ENGINE_URL = url
    return _ENGINE


def _wa_hash(wa_id: str) -> str:
    return hashlib.sha256((wa_id or "").strip().encode("utf-8")).hexdigest()


def _mask_mobile(wa_id: str) -> str:
    digits = "".join(ch for ch in (wa_id or "") if ch.isdigit())
    return "******" + digits[-4:] if len(digits) >= 4 else "******"


def _status_upper(status: str | None) -> str:
    mapping = {
        "draft": "DRAFT",
        "under_review": "SUBMITTED",
        "submitted": "SUBMITTED",
        "returned": "RETURNED",
        "issued": "ISSUED",
        "approved": "APPROVED",
        "rejected": "REJECTED",
    }
    raw = (status or "DRAFT").strip().lower()
    return mapping.get(raw, raw.upper())


def _safe_json(val) -> str:
    return json.dumps(val if val is not None else {}, default=str)


def _now():
    return datetime.now(timezone.utc)


def _ensure_config(conn) -> tuple[dict[int, str], dict[str, str]]:
    global _CONFIG_SEEDED
    dept_ids: dict[int, str] = {}
    service_ids: dict[str, str] = {}
    for eseba_dept_id, name in DEPARTMENTS:
        row = conn.execute(
            text(
                """
                INSERT INTO whatsapp_service.config_department
                    (eseba_dept_id, name, created_by, updated_by)
                VALUES (:did, :name, 'REALTIME_SYNC', 'REALTIME_SYNC')
                ON CONFLICT (eseba_dept_id) DO UPDATE
                    SET name = EXCLUDED.name, updated_by = 'REALTIME_SYNC'
                RETURNING id
                """
            ),
            {"did": eseba_dept_id, "name": name},
        ).fetchone()
        dept_ids[eseba_dept_id] = str(row[0])

    for eseba_dept_id, eseba_svc_id, code, name in SERVICES:
        row = conn.execute(
            text(
                """
                INSERT INTO whatsapp_service.config_service
                    (department_id, eseba_service_id, service_code, service_name, created_by, updated_by)
                VALUES (:dept_uuid, :sid, :code, :name, 'REALTIME_SYNC', 'REALTIME_SYNC')
                ON CONFLICT (eseba_service_id, department_id) DO UPDATE
                    SET service_code = EXCLUDED.service_code,
                        service_name = EXCLUDED.service_name,
                        updated_by = 'REALTIME_SYNC'
                RETURNING id
                """
            ),
            {
                "dept_uuid": dept_ids[eseba_dept_id],
                "sid": eseba_svc_id,
                "code": code,
                "name": name,
            },
        ).fetchone()
        service_ids[code] = str(row[0])

    if not _CONFIG_SEEDED:
        from ..assist import catalog

        for code in ("PRC", "DOM", "INC", "OBC"):
            svc_uuid = service_ids.get(code)
            if not svc_uuid:
                continue
            for doc_type in catalog.REQUIRED_DOCS.get(code, []):
                conn.execute(
                    text(
                        """
                        INSERT INTO whatsapp_service.config_service_document
                            (service_id, document_type, document_name, is_mandatory, created_by, updated_by)
                        VALUES (:sid, :dtype, :dname, true, 'REALTIME_SYNC', 'REALTIME_SYNC')
                        ON CONFLICT (service_id, document_type) DO UPDATE
                            SET document_name = EXCLUDED.document_name,
                                is_mandatory = true,
                                updated_by = 'REALTIME_SYNC'
                        """
                    ),
                    {"sid": svc_uuid, "dtype": doc_type, "dname": catalog.DOC_LABELS.get(doc_type, doc_type)},
                )
            for doc_type in catalog.OPTIONAL_DOCS.get(code, []):
                conn.execute(
                    text(
                        """
                        INSERT INTO whatsapp_service.config_service_document
                            (service_id, document_type, document_name, is_mandatory, created_by, updated_by)
                        VALUES (:sid, :dtype, :dname, false, 'REALTIME_SYNC', 'REALTIME_SYNC')
                        ON CONFLICT (service_id, document_type) DO UPDATE
                            SET document_name = EXCLUDED.document_name,
                                is_mandatory = false,
                                updated_by = 'REALTIME_SYNC'
                        """
                    ),
                    {"sid": svc_uuid, "dtype": doc_type, "dname": catalog.DOC_LABELS.get(doc_type, doc_type)},
                )
        _CONFIG_SEEDED = True
    return dept_ids, service_ids


def _parse_int(val) -> int | None:
    try:
        return int(str(val).strip()) if val is not None and str(val).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _ensure_citizen(conn, wa_id: str, eseba_citizen_id=None) -> str:
    h = _wa_hash(wa_id)
    ecid = _parse_int(eseba_citizen_id)
    if ecid is not None:
        taken = conn.execute(
            text("SELECT wa_id_hash FROM whatsapp_service.core_citizen WHERE eseba_citizen_id = :ecid"),
            {"ecid": ecid},
        ).fetchone()
        if taken and taken[0] != h:
            ecid = None
    row = conn.execute(
        text(
            """
            INSERT INTO whatsapp_service.core_citizen
                (wa_id_hash, eseba_citizen_id, mobile_masked, preferred_language, created_by, updated_by)
            VALUES (:h, :ecid, :masked, 'en', 'REALTIME_SYNC', 'REALTIME_SYNC')
            ON CONFLICT (wa_id_hash) DO UPDATE
                SET eseba_citizen_id = COALESCE(:ecid, core_citizen.eseba_citizen_id),
                    mobile_masked = EXCLUDED.mobile_masked,
                    updated_by = 'REALTIME_SYNC'
            RETURNING id
            """
        ),
        {"h": h, "ecid": ecid, "masked": _mask_mobile(wa_id)},
    ).fetchone()
    return str(row[0])


def _safe_run(label: str, fn):
    try:
        eng = get_engine()
        if eng is None:
            return
        with eng.begin() as conn:
            fn(conn)
    except Exception:
        try:
            current_app.logger.warning("ws_sync failed for %s", label, exc_info=True)
        except Exception:
            pass


def _phase_status(form: dict) -> str | None:
    if form.get("eseba_step"):
        return f"STEP_{form['eseba_step']}"[:50]
    progress = form.get("eseba_progress") or []
    if progress:
        done = sum(1 for p in progress if p.get("ok"))
        return f"{done}/{len(progress)}_STEPS"[:50]
    return None


def _upsert_application(conn, service_ids: dict[str, str], app) -> str | None:
    svc_uuid = service_ids.get(app.service_code)
    if not svc_uuid:
        return None
    form = app.form or {}
    cid = _ensure_citizen(conn, app.wa_id or app.citizen_id or "unknown", form.get("eseba_citizen_id"))
    # Strictly use the real API-returned ApplicationNo (NULL until final submit returns it).
    remote_no = (form.get("eseba_application_no") or "").strip() or None
    status = _status_upper(app.status)
    asid = app.es_app_submission_id or form.get("eseba_asid")
    try:
        asid = int(asid) if asid is not None else None
    except (TypeError, ValueError):
        asid = None

    # Do not fabricate app_application rows with no real API identifier (local drafts stay in app_draft).
    if remote_no is None and asid is None:
        return None

    submitted_from = 1  # Originated from our WhatsApp flow (0 = portal/web default)
    submission_source = "WHATSAPP"
    phase_status = _phase_status(form)

    existing = None
    if remote_no is not None:
        existing = conn.execute(
            text("SELECT id FROM whatsapp_service.app_application WHERE application_no = :app_no"),
            {"app_no": remote_no},
        ).fetchone()
    if not existing and asid is not None:
        existing = conn.execute(
            text("SELECT id FROM whatsapp_service.app_application WHERE eseba_app_submission_id = :asid"),
            {"asid": asid},
        ).fetchone()

    if existing:
        app_uuid = str(existing[0])
        conn.execute(
            text(
                """
                UPDATE whatsapp_service.app_application
                SET application_no = COALESCE(:app_no, application_no),
                    eseba_app_submission_id = COALESCE(:asid, eseba_app_submission_id),
                    current_status = :status,
                    submitted_from = :submitted_from,
                    submission_source = COALESCE(submission_source, :submission_source),
                    phase_status = COALESCE(:phase_status, phase_status),
                    submitted_at = COALESCE(:submitted_at, submitted_at),
                    last_status_at = :last_at,
                    updated_by = 'REALTIME_SYNC'
                WHERE id = :id
                """
            ),
            {
                "id": app_uuid,
                "app_no": remote_no,
                "asid": asid,
                "status": status,
                "submitted_from": submitted_from,
                "submission_source": submission_source,
                "phase_status": phase_status,
                "submitted_at": app.submitted_at,
                "last_at": app.decided_at or app.submitted_at or _now(),
            },
        )
    else:
        row = conn.execute(
            text(
                """
                INSERT INTO whatsapp_service.app_application
                    (citizen_id, service_id, eseba_app_submission_id, application_no,
                     current_status, submitted_from, submission_source, phase_status,
                     submitted_at, last_status_at, created_by, updated_by)
                VALUES
                    (:cid, :sid, :asid, :app_no, :status, :submitted_from, :submission_source, :phase_status,
                     :submitted_at, :last_at, 'REALTIME_SYNC', 'REALTIME_SYNC')
                RETURNING id
                """
            ),
            {
                "cid": cid,
                "sid": svc_uuid,
                "asid": asid,
                "app_no": remote_no,
                "status": status,
                "submitted_from": submitted_from,
                "submission_source": submission_source,
                "phase_status": phase_status,
                "submitted_at": app.submitted_at,
                "last_at": app.decided_at or app.submitted_at or _now(),
            },
        ).fetchone()
        app_uuid = str(row[0])
    return app_uuid


# ---------------- Public real-time hooks ----------------
def sync_session(wa_id: str, state: str, context: dict | None = None):
    def _do(conn):
        cid = _ensure_citizen(conn, wa_id)
        conn.execute(
            text(
                """
                INSERT INTO whatsapp_service.msg_session
                    (citizen_id, state, context_data, last_message_at, created_by, updated_by)
                VALUES (:cid, :state, CAST(:ctx AS jsonb), :now, 'REALTIME_SYNC', 'REALTIME_SYNC')
                ON CONFLICT (citizen_id) DO UPDATE
                    SET state = EXCLUDED.state,
                        context_data = EXCLUDED.context_data,
                        last_message_at = EXCLUDED.last_message_at,
                        updated_by = 'REALTIME_SYNC'
                """
            ),
            {"cid": cid, "state": (state or "START")[:100], "ctx": _safe_json(context), "now": _now()},
        )

    _safe_run("msg_session", _do)


def sync_message(wa_id: str, direction: str, kind: str, payload: dict | None, msg_id: str):
    def _do(conn):
        cid = _ensure_citizen(conn, wa_id)
        body = ""
        if isinstance(payload, dict):
            body = str(payload.get("text") or payload.get("body") or payload.get("title") or "")
        if (direction or "").lower() == "in":
            conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.msg_inbound
                        (citizen_id, wa_message_id, message_type, message_text, payload,
                         received_at, created_by, updated_by)
                    VALUES (:cid, :mid, :mtype, :mtext, CAST(:payload AS jsonb), :now, 'REALTIME_SYNC', 'REALTIME_SYNC')
                    ON CONFLICT (wa_message_id) DO NOTHING
                    """
                ),
                {"cid": cid, "mid": msg_id, "mtype": (kind or "TEXT")[:40].upper(),
                 "mtext": body, "payload": _safe_json(payload), "now": _now()},
            )
        else:
            conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.msg_outbound
                        (citizen_id, wa_message_id, message_type, message_text, payload,
                         status, sent_at, created_by, updated_by)
                    VALUES (:cid, :mid, :mtype, :mtext, CAST(:payload AS jsonb), 'SENT', :now, 'REALTIME_SYNC', 'REALTIME_SYNC')
                    ON CONFLICT (wa_message_id) DO NOTHING
                    """
                ),
                {"cid": cid, "mid": msg_id, "mtype": (kind or "TEXT")[:40].upper(),
                 "mtext": body, "payload": _safe_json(payload), "now": _now()},
            )

    _safe_run(f"msg_{direction}", _do)


def sync_draft(app, draft_status: str = "IN_PROGRESS"):
    def _do(conn):
        _, service_ids = _ensure_config(conn)
        svc_uuid = service_ids.get(app.service_code)
        if not svc_uuid:
            return
        cid = _ensure_citizen(conn, app.wa_id or app.citizen_id or "unknown")
        safe_form = dict(app.form or {})
        safe_form["_application_no"] = app.application_no
        existing = conn.execute(
            text(
                """
                SELECT id FROM whatsapp_service.app_draft
                WHERE citizen_id = :cid AND service_id = :sid
                  AND form_data->>'_application_no' = :app_no
                LIMIT 1
                """
            ),
            {"cid": cid, "sid": svc_uuid, "app_no": app.application_no},
        ).fetchone()
        if existing:
            conn.execute(
                text(
                    """
                    UPDATE whatsapp_service.app_draft
                    SET form_data = CAST(:form AS jsonb),
                        draft_status = :dstatus,
                        last_saved_at = :now,
                        updated_by = 'REALTIME_SYNC'
                    WHERE id = :id
                    """
                ),
                {"id": str(existing[0]), "form": _safe_json(safe_form), "dstatus": draft_status, "now": _now()},
            )
        else:
            conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.app_draft
                        (citizen_id, service_id, form_data, draft_status, last_saved_at, created_by, updated_by)
                    VALUES (:cid, :sid, CAST(:form AS jsonb), :dstatus, :now, 'REALTIME_SYNC', 'REALTIME_SYNC')
                    """
                ),
                {"cid": cid, "sid": svc_uuid, "form": _safe_json(safe_form), "dstatus": draft_status, "now": _now()},
            )
        _upsert_application(conn, service_ids, app)

    _safe_run("app_draft", _do)


def sync_document(app, doc_type: str, file_name: str, mimetype: str | None, data: bytes | None, storage_uri: str | None = None):
    def _do(conn):
        _, service_ids = _ensure_config(conn)
        app_uuid = _upsert_application(conn, service_ids, app)
        if not app_uuid:
            return
        checksum = hashlib.sha256(data).hexdigest() if data else None
        exists = conn.execute(
            text(
                """
                SELECT 1 FROM whatsapp_service.app_document
                WHERE application_id = :app_id AND document_type = :dtype AND file_name = :fname
                LIMIT 1
                """
            ),
            {"app_id": app_uuid, "dtype": doc_type, "fname": file_name},
        ).fetchone()
        if not exists:
            conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.app_document
                        (application_id, document_type, file_name, storage_uri, mime_type, file_checksum,
                         uploaded_at, created_by, updated_by)
                    VALUES (:app_id, :dtype, :fname, :uri, :mime, :checksum, :now, 'REALTIME_SYNC', 'REALTIME_SYNC')
                    """
                ),
                {
                    "app_id": app_uuid,
                    "dtype": doc_type,
                    "fname": file_name,
                    "uri": storage_uri,
                    "mime": mimetype,
                    "checksum": checksum,
                    "now": _now(),
                },
            )

    _safe_run("app_document", _do)


def sync_consent(wa_id: str, purpose: str, aadhaar_ref_id: str | None = None,
                 status: str = "GRANTED", version: str = "v1", remarks: str | None = None):
    def _do(conn):
        cid = _ensure_citizen(conn, wa_id)
        now = _now()
        row = conn.execute(
            text(
                """
                INSERT INTO whatsapp_service.core_consent
                    (citizen_id, purpose, aadhaar_ref_id, consent_status, consent_version,
                     consented_at, source, created_by, updated_by)
                VALUES (:cid, :purpose, :ref, :status, :ver, :now, 'WHATSAPP', 'REALTIME_SYNC', 'REALTIME_SYNC')
                RETURNING id
                """
            ),
            {"cid": cid, "purpose": purpose[:200], "ref": aadhaar_ref_id, "status": status, "ver": version, "now": now},
        ).fetchone()
        conn.execute(
            text(
                """
                INSERT INTO whatsapp_service.consent_history
                    (consent_id, citizen_id, action, purpose, consent_version,
                     action_at, action_by, source, remarks, created_by, updated_by)
                VALUES (:consent_id, :cid, :action, :purpose, :ver, :now, 'CITIZEN', 'WHATSAPP', :remarks, 'REALTIME_SYNC', 'REALTIME_SYNC')
                """
            ),
            {
                "consent_id": str(row[0]),
                "cid": cid,
                "action": status,
                "purpose": purpose[:200],
                "ver": version,
                "now": now,
                "remarks": remarks,
            },
        )

    _safe_run("core_consent", _do)


def sync_application_status(app, event_status: str, actor_type: str = "SYSTEM", source: str = "WHATSAPP",
                            remarks: str | None = None, flagged_fields: dict | None = None,
                            certificate_no: str | None = None, certificate_uri: str | None = None):
    def _do(conn):
        _, service_ids = _ensure_config(conn)
        app_uuid = _upsert_application(conn, service_ids, app)
        if not app_uuid:
            return
        actor = actor_type.upper()
        if actor not in ("CITIZEN", "ADMIN", "DEPARTMENT", "SYSTEM", "API"):
            actor = "SYSTEM"
        now = _now()
        remote_no = ((app.form or {}).get("eseba_application_no") or "").strip() or None
        conn.execute(
            text(
                """
                INSERT INTO whatsapp_service.app_status_history
                    (application_id, application_no, status, changed_at, changed_by, actor_type, source, remarks,
                     created_by, updated_by)
                VALUES (:app_id, :app_no, :status, :now, :by, :actor, :source, :remarks, 'REALTIME_SYNC', 'REALTIME_SYNC')
                """
            ),
            {
                "app_id": app_uuid,
                "app_no": remote_no,
                "status": (event_status or "UPDATED")[:50].upper(),
                "now": now,
                "by": actor,
                "actor": actor,
                "source": (source or "WHATSAPP")[:50],
                "remarks": remarks,
            },
        )
        if _status_upper(app.status) == "RETURNED":
            conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.app_return
                        (application_id, flagged_fields, return_reason, returned_by, created_by, updated_by)
                    VALUES (:app_id, CAST(:fields AS jsonb), :reason, :by, 'REALTIME_SYNC', 'REALTIME_SYNC')
                    """
                ),
                {
                    "app_id": app_uuid,
                    "fields": _safe_json(flagged_fields or {"docs": app.returned_docs or [], "fields": app.returned_fields or []}),
                    "reason": remarks or app.officer_remark or "Returned for correction",
                    "by": actor,
                },
            )
        if certificate_no or certificate_uri:
            conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.app_certificate
                        (application_id, certificate_no, certificate_uri, issued_at, created_by, updated_by)
                    VALUES (:app_id, :cert_no, :cert_uri, :now, 'REALTIME_SYNC', 'REALTIME_SYNC')
                    ON CONFLICT (application_id) DO UPDATE
                        SET certificate_no = COALESCE(EXCLUDED.certificate_no, app_certificate.certificate_no),
                            certificate_uri = COALESCE(EXCLUDED.certificate_uri, app_certificate.certificate_uri),
                            issued_at = COALESCE(EXCLUDED.issued_at, app_certificate.issued_at),
                            updated_by = 'REALTIME_SYNC'
                    """
                ),
                {"app_id": app_uuid, "cert_no": certificate_no, "cert_uri": certificate_uri, "now": now},
            )

    _safe_run("app_status", _do)


def sync_api_log(application_no: str | None, service_code: str | None, step: str, method: str,
                 endpoint: str, http_status: int | None, ok: bool,
                 request_payload=None, response_payload=None, wa_id: str | None = None):
    def _do(conn):
        _, service_ids = _ensure_config(conn)
        app_uuid = None
        if application_no:
            row = conn.execute(
                text("SELECT id FROM whatsapp_service.app_application WHERE application_no = :app_no"),
                {"app_no": application_no},
            ).fetchone()
            if row:
                app_uuid = str(row[0])
        cid = _ensure_citizen(conn, wa_id) if wa_id else None
        now = _now()
        conn.execute(
            text(
                """
                INSERT INTO whatsapp_service.api_integration_log
                    (application_id, citizen_id, api_name, endpoint, http_method,
                     request_payload, response_payload, http_status, execution_status,
                     request_at, response_at, created_by, updated_by)
                VALUES
                    (:app_id, :cid, :api_name, :endpoint, :method,
                     CAST(:req AS jsonb), CAST(:resp AS jsonb), :status, :exec_status,
                     :now, :now, 'REALTIME_SYNC', 'REALTIME_SYNC')
                """
            ),
            {
                "app_id": app_uuid,
                "cid": cid,
                "api_name": (step or "eseba_api")[:200],
                "endpoint": endpoint,
                "method": (method or "POST")[:10],
                "req": _safe_json(request_payload),
                "resp": _safe_json(response_payload),
                "status": http_status,
                "exec_status": "SUCCESS" if ok else "FAILED",
                "now": now,
            },
        )

    _safe_run("api_integration_log", _do)

