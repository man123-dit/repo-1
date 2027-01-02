"""Sync PoC WhatsApp/e-Seba records into DIT's official `eseba_dit.whatsapp_service` schema.

Usage on staging Linux server (122.161.162.3):
    cd /opt/whatsapp-bot/source
    source /opt/whatsapp-bot/venv/bin/activate
    python scripts/sync_to_whatsapp_service.py

Target DB URL resolution:
    1. --target-url argument
    2. WS_DATABASE_URL env var
    3. DATABASE_URL env var with database name replaced by `eseba_dit`

Important: Sets `search_path=whatsapp_service` on the target PostgreSQL connection
because `whatsapp_service.fn_capture_row_audit()` inserts into unqualified `audit_log`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse, urlunparse

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import create_app  # noqa: E402
from app.assist.models import (  # noqa: E402
    AssistApplication,
    AssistConversation,
    AssistDocument,
    AssistEvent,
    AssistMessage,
    EsebaApiLog,
)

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


def _normalize_pg_url(url: str) -> str:
    if url.startswith(("postgres://", "postgresql://")):
        return "postgresql+psycopg://" + url.split("://", 1)[1]
    return url


def _derive_target_url(explicit: str | None) -> str:
    if explicit:
        return _normalize_pg_url(explicit)
    env_target = os.getenv("WS_DATABASE_URL", "").strip()
    if env_target:
        return _normalize_pg_url(env_target)
    src = os.getenv("DATABASE_URL", "").strip()
    if not src:
        raise SystemExit("Set WS_DATABASE_URL or pass --target-url pointing to eseba_dit.")
    parsed = urlparse(src)
    replaced = parsed._replace(path="/eseba_dit")
    return _normalize_pg_url(urlunparse(replaced))


def _wa_hash(wa_id: str) -> str:
    return hashlib.sha256((wa_id or "").strip().encode("utf-8")).hexdigest()


def _mask_mobile(wa_id: str) -> str:
    digits = "".join(ch for ch in (wa_id or "") if ch.isdigit())
    if len(digits) >= 4:
        return "******" + digits[-4:]
    return "******"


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


def sync(target_url: str, dry_run: bool = False) -> None:
    app = create_app()
    with app.app_context():
        convs = AssistConversation.query.all()
        msgs = AssistMessage.query.order_by(AssistMessage.id.asc()).all()
        apps = AssistApplication.query.order_by(AssistApplication.created_at.asc()).all()
        docs = AssistDocument.query.order_by(AssistDocument.id.asc()).all()
        events = AssistEvent.query.order_by(AssistEvent.id.asc()).all()
        api_logs = EsebaApiLog.query.order_by(EsebaApiLog.id.asc()).all()

    print(
        f"Source counts -> conversations={len(convs)}, messages={len(msgs)}, "
        f"applications={len(apps)}, documents={len(docs)}, events={len(events)}, api_logs={len(api_logs)}"
    )
    if dry_run:
        print("Dry run complete (no writes executed).")
        return

    engine = create_engine(
        target_url,
        pool_pre_ping=True,
        connect_args={"options": "-c search_path=whatsapp_service"},
    )

    dept_ids: dict[int, str] = {}
    service_ids: dict[str, str] = {}
    citizen_ids: dict[str, str] = {}
    app_uuids: dict[str, str] = {}

    with engine.begin() as conn:
        # 1. Seed departments
        for eseba_dept_id, name in DEPARTMENTS:
            row = conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.config_department
                        (eseba_dept_id, name, created_by, updated_by)
                    VALUES (:did, :name, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                    ON CONFLICT (eseba_dept_id) DO UPDATE
                        SET name = EXCLUDED.name, updated_by = 'SYNC_SCRIPT'
                    RETURNING id
                    """
                ),
                {"did": eseba_dept_id, "name": name},
            ).fetchone()
            dept_ids[eseba_dept_id] = str(row[0])

        # 2. Seed services
        for eseba_dept_id, eseba_svc_id, code, name in SERVICES:
            row = conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.config_service
                        (department_id, eseba_service_id, service_code, service_name, created_by, updated_by)
                    VALUES (:dept_uuid, :sid, :code, :name, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                    ON CONFLICT (eseba_service_id, department_id) DO UPDATE
                        SET service_code = EXCLUDED.service_code,
                            service_name = EXCLUDED.service_name,
                            updated_by = 'SYNC_SCRIPT'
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

        # Helper to upsert citizen by wa_id hash (also recording real eseba_citizen_id when known)
        def ensure_citizen(wa_id: str, eseba_citizen_id=None) -> str:
            h = _wa_hash(wa_id)
            ecid = None
            try:
                if eseba_citizen_id is not None and str(eseba_citizen_id).strip() != "":
                    ecid = int(str(eseba_citizen_id).strip())
            except (TypeError, ValueError):
                ecid = None
            if ecid is not None:
                taken = conn.execute(
                    text("SELECT wa_id_hash FROM whatsapp_service.core_citizen WHERE eseba_citizen_id = :ecid"),
                    {"ecid": ecid},
                ).fetchone()
                if taken and taken[0] != h:
                    ecid = None
            if h in citizen_ids and ecid is None:
                return citizen_ids[h]
            row = conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.core_citizen
                        (wa_id_hash, eseba_citizen_id, mobile_masked, preferred_language, created_by, updated_by)
                    VALUES (:h, :ecid, :masked, 'en', 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                    ON CONFLICT (wa_id_hash) DO UPDATE
                        SET eseba_citizen_id = COALESCE(:ecid, core_citizen.eseba_citizen_id),
                            mobile_masked = EXCLUDED.mobile_masked,
                            updated_by = 'SYNC_SCRIPT'
                    RETURNING id
                    """
                ),
                {"h": h, "ecid": ecid, "masked": _mask_mobile(wa_id)},
            ).fetchone()
            citizen_ids[h] = str(row[0])
            return citizen_ids[h]

        # Build map of real manipurCitizenId values received in webhook API logs
        citizen_id_by_app: dict[str, str] = {}
        for lg in api_logs:
            if lg.step == "webhook" and isinstance(lg.request_payload, dict):
                mcid = lg.request_payload.get("manipurCitizenId")
                if mcid and lg.application_no:
                    citizen_id_by_app[lg.application_no] = str(mcid).strip()

        # 3. Sync conversations -> msg_session
        for c in convs:
            cid = ensure_citizen(c.wa_id)
            conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.msg_session
                        (citizen_id, state, context_data, last_message_at, created_by, updated_by)
                    VALUES (:cid, :state, CAST(:ctx AS jsonb), :last_at, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                    ON CONFLICT (citizen_id) DO UPDATE
                        SET state = EXCLUDED.state,
                            context_data = EXCLUDED.context_data,
                            last_message_at = EXCLUDED.last_message_at,
                            updated_by = 'SYNC_SCRIPT'
                    """
                ),
                {
                    "cid": cid,
                    "state": (c.state or "START")[:100],
                    "ctx": _safe_json(c.context),
                    "last_at": c.updated_at,
                },
            )

        # 4. Sync applications -> app_application (+ app_certificate / app_return)
        for a in apps:
            cid = ensure_citizen(
                a.wa_id or a.citizen_id or "unknown",
                (a.form or {}).get("eseba_citizen_id") or citizen_id_by_app.get(a.application_no),
            )
            svc_uuid = service_ids.get(a.service_code)
            if not svc_uuid:
                continue
            status = _status_upper(a.status)
            form = a.form or {}
            # Strictly use the real API-returned ApplicationNo (NULL until final submit returns it).
            remote_app_no = (form.get("eseba_application_no") or "").strip() or None
            eseba_asid = a.es_app_submission_id or form.get("eseba_asid")
            try:
                eseba_asid = int(eseba_asid) if eseba_asid is not None else None
            except (TypeError, ValueError):
                eseba_asid = None

            if remote_app_no is None and eseba_asid is None:
                continue

            phase_status = None
            if form.get("eseba_step"):
                phase_status = f"STEP_{form['eseba_step']}"[:50]
            elif form.get("eseba_progress"):
                prog = form["eseba_progress"]
                phase_status = f"{sum(1 for p in prog if p.get('ok'))}/{len(prog)}_STEPS"[:50]

            existing = None
            if remote_app_no is not None:
                existing = conn.execute(
                    text(
                        "SELECT id FROM whatsapp_service.app_application WHERE application_no = :app_no"
                    ),
                    {"app_no": remote_app_no},
                ).fetchone()
            if not existing and eseba_asid is not None:
                existing = conn.execute(
                    text(
                        "SELECT id FROM whatsapp_service.app_application WHERE eseba_app_submission_id = :asid"
                    ),
                    {"asid": eseba_asid},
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
                            submitted_from = 1,
                            submission_source = COALESCE(submission_source, 'WHATSAPP'),
                            phase_status = COALESCE(:phase_status, phase_status),
                            submitted_at = COALESCE(:submitted_at, submitted_at),
                            last_status_at = :last_at,
                            updated_by = 'SYNC_SCRIPT'
                        WHERE id = :id
                        """
                    ),
                    {
                        "id": app_uuid,
                        "app_no": remote_app_no,
                        "asid": eseba_asid,
                        "status": status,
                        "phase_status": phase_status,
                        "submitted_at": a.submitted_at,
                        "last_at": a.decided_at or a.submitted_at or a.created_at,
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
                            (:cid, :sid, :asid, :app_no, :status, 1, 'WHATSAPP', :phase_status,
                             :submitted_at, :last_at, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                        RETURNING id
                        """
                    ),
                    {
                        "cid": cid,
                        "sid": svc_uuid,
                        "asid": eseba_asid,
                        "app_no": remote_app_no,
                        "status": status,
                        "phase_status": phase_status,
                        "submitted_at": a.submitted_at,
                        "last_at": a.decided_at or a.submitted_at or a.created_at,
                    },
                ).fetchone()
                app_uuid = str(row[0])

            app_uuids[a.application_no] = app_uuid

            if a.certificate_no:
                conn.execute(
                    text(
                        """
                        INSERT INTO whatsapp_service.app_certificate
                            (application_id, certificate_no, issued_at, created_by, updated_by)
                        VALUES (:app_id, :cert_no, :issued_at, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                        ON CONFLICT (application_id) DO UPDATE
                            SET certificate_no = EXCLUDED.certificate_no,
                                issued_at = EXCLUDED.issued_at,
                                updated_by = 'SYNC_SCRIPT'
                        """
                    ),
                    {
                        "app_id": app_uuid,
                        "cert_no": a.certificate_no,
                        "issued_at": a.decided_at,
                    },
                )

            if status == "RETURNED":
                already_ret = conn.execute(
                    text(
                        "SELECT 1 FROM whatsapp_service.app_return WHERE application_id = :app_id LIMIT 1"
                    ),
                    {"app_id": app_uuid},
                ).fetchone()
                if not already_ret:
                    conn.execute(
                        text(
                            """
                            INSERT INTO whatsapp_service.app_return
                                (application_id, flagged_fields, return_reason, returned_by, created_by, updated_by)
                            VALUES (:app_id, CAST(:fields AS jsonb), :reason, 'OFFICER', 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                            """
                        ),
                        {
                            "app_id": app_uuid,
                            "fields": _safe_json(
                                {"docs": a.returned_docs or [], "fields": a.returned_fields or []}
                            ),
                            "reason": a.officer_remark or "Returned for correction",
                        },
                    )

        # 5. Sync documents -> app_document
        for d in docs:
            app_uuid = app_uuids.get(d.application_no)
            if not app_uuid:
                continue
            exists = conn.execute(
                text(
                    """
                    SELECT 1 FROM whatsapp_service.app_document
                    WHERE application_id = :app_id AND document_type = :dtype AND file_name = :fname
                    LIMIT 1
                    """
                ),
                {"app_id": app_uuid, "dtype": d.doc_type, "fname": d.file_name},
            ).fetchone()
            if exists:
                continue
            checksum = hashlib.sha256(d.data).hexdigest() if d.data else None
            conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.app_document
                        (application_id, document_type, file_name, mime_type, file_checksum,
                         uploaded_at, created_by, updated_by)
                    VALUES (:app_id, :dtype, :fname, :mime, :checksum, :at, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                    """
                ),
                {
                    "app_id": app_uuid,
                    "dtype": d.doc_type,
                    "fname": d.file_name,
                    "mime": d.mimetype,
                    "checksum": checksum,
                    "at": d.uploaded_at,
                },
            )

        # 6. Sync events -> app_status_history (idempotent by remark + event + app)
        for ev in events:
            app_uuid = app_uuids.get(ev.application_no)
            if not app_uuid:
                continue
            remark = f"{ev.event}: {ev.note or ''}".strip()
            exists = conn.execute(
                text(
                    """
                    SELECT 1 FROM whatsapp_service.app_status_history
                    WHERE application_id = :app_id AND remarks = :remark
                    LIMIT 1
                    """
                ),
                {"app_id": app_uuid, "remark": remark},
            ).fetchone()
            if exists:
                continue
            actor = (ev.actor or "SYSTEM").upper()
            if actor not in ("CITIZEN", "ADMIN", "DEPARTMENT", "SYSTEM", "API"):
                actor = "SYSTEM"
            remote_no = None
            src_app = next((x for x in apps if x.application_no == ev.application_no), None)
            if src_app:
                remote_no = ((src_app.form or {}).get("eseba_application_no") or "").strip() or None
            conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.app_status_history
                        (application_id, application_no, status, changed_at, changed_by, actor_type, source, remarks,
                         created_by, updated_by)
                    VALUES (:app_id, :app_no, :status, :at, :by, :actor, 'POC_SYNC', :remark, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                    """
                ),
                {
                    "app_id": app_uuid,
                    "app_no": remote_no,
                    "status": (ev.event or "EVENT")[:50].upper(),
                    "at": ev.at,
                    "by": (ev.actor or "SYSTEM")[:100],
                    "actor": actor,
                    "remark": remark,
                },
            )

        # 7. Sync messages -> msg_inbound / msg_outbound (deterministic wa_message_id)
        for m in msgs:
            cid = ensure_citizen(m.wa_id)
            synthetic_id = f"poc-msg-{m.id}"
            body_text = ""
            if isinstance(m.payload, dict):
                body_text = str(m.payload.get("text") or m.payload.get("body") or m.payload.get("title") or "")
            if (m.direction or "").lower() == "in":
                conn.execute(
                    text(
                        """
                        INSERT INTO whatsapp_service.msg_inbound
                            (citizen_id, wa_message_id, message_type, message_text, payload,
                             received_at, created_by, updated_by)
                        VALUES
                            (:cid, :mid, :mtype, :mtext, CAST(:payload AS jsonb),
                             :at, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                        ON CONFLICT (wa_message_id) DO NOTHING
                        """
                    ),
                    {
                        "cid": cid,
                        "mid": synthetic_id,
                        "mtype": (m.kind or "TEXT")[:40].upper(),
                        "mtext": body_text,
                        "payload": _safe_json(m.payload),
                        "at": m.created_at,
                    },
                )
            else:
                conn.execute(
                    text(
                        """
                        INSERT INTO whatsapp_service.msg_outbound
                            (citizen_id, wa_message_id, message_type, message_text, payload,
                             status, sent_at, created_by, updated_by)
                        VALUES
                            (:cid, :mid, :mtype, :mtext, CAST(:payload AS jsonb),
                             'SENT', :at, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                        ON CONFLICT (wa_message_id) DO NOTHING
                        """
                    ),
                    {
                        "cid": cid,
                        "mid": synthetic_id,
                        "mtype": (m.kind or "TEXT")[:40].upper(),
                        "mtext": body_text,
                        "payload": _safe_json(m.payload),
                        "at": m.created_at,
                    },
                )

        # 8. Sync API logs -> api_integration_log (idempotent via request_id)
        for lg in api_logs:
            req_id = f"poc-api-{lg.id}"
            exists = conn.execute(
                text(
                    "SELECT 1 FROM whatsapp_service.api_integration_log WHERE request_id = :rid LIMIT 1"
                ),
                {"rid": req_id},
            ).fetchone()
            if exists:
                continue
            app_uuid = app_uuids.get(lg.application_no)
            exec_status = "SUCCESS" if lg.ok else "FAILED"
            conn.execute(
                text(
                    """
                    INSERT INTO whatsapp_service.api_integration_log
                        (application_id, api_name, endpoint, http_method, request_id,
                         request_payload, response_payload, http_status, execution_status,
                         request_at, response_at, created_by, updated_by)
                    VALUES
                        (:app_id, :api_name, :endpoint, :method, :rid,
                         CAST(:req AS jsonb), CAST(:resp AS jsonb), :status, :exec_status,
                         :at, :at, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                    """
                ),
                {
                    "app_id": app_uuid,
                    "api_name": (lg.step or "eseba_api")[:200],
                    "endpoint": lg.endpoint,
                    "method": (lg.method or "POST")[:10],
                    "rid": req_id,
                    "req": _safe_json(lg.request_payload),
                    "resp": _safe_json(lg.response_payload),
                    "status": lg.http_status,
                    "exec_status": exec_status,
                    "at": lg.created_at,
                },
            )

        # 2b. Seed config_service_document from catalog.py
        from app.assist import catalog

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
                        VALUES (:sid, :dtype, :dname, true, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                        ON CONFLICT (service_id, document_type) DO UPDATE
                            SET document_name = EXCLUDED.document_name,
                                is_mandatory = true,
                                updated_by = 'SYNC_SCRIPT'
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
                        VALUES (:sid, :dtype, :dname, false, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                        ON CONFLICT (service_id, document_type) DO UPDATE
                            SET document_name = EXCLUDED.document_name,
                                is_mandatory = false,
                                updated_by = 'SYNC_SCRIPT'
                        """
                    ),
                    {"sid": svc_uuid, "dtype": doc_type, "dname": catalog.DOC_LABELS.get(doc_type, doc_type)},
                )

        # 8b. Backfill app_draft, core_consent & consent_history from AssistApplication
        for a in apps:
            cid = ensure_citizen(
                a.wa_id or a.citizen_id or "unknown",
                (a.form or {}).get("eseba_citizen_id") or citizen_id_by_app.get(a.application_no),
            )
            svc_uuid = service_ids.get(a.service_code)
            if not svc_uuid:
                continue
            safe_form = dict(a.form or {})
            safe_form["_application_no"] = a.application_no
            dstatus = "IN_PROGRESS" if (a.status or "").lower() == "draft" else "SUBMITTED"
            exists_draft = conn.execute(
                text(
                    """
                    SELECT 1 FROM whatsapp_service.app_draft
                    WHERE citizen_id = :cid AND service_id = :sid
                      AND form_data->>'_application_no' = :app_no
                    LIMIT 1
                    """
                ),
                {"cid": cid, "sid": svc_uuid, "app_no": a.application_no},
            ).fetchone()
            if not exists_draft:
                conn.execute(
                    text(
                        """
                        INSERT INTO whatsapp_service.app_draft
                            (citizen_id, service_id, form_data, draft_status, last_saved_at, created_by, updated_by)
                        VALUES (:cid, :sid, CAST(:form AS jsonb), :dstatus, :at, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                        """
                    ),
                    {
                        "cid": cid,
                        "sid": svc_uuid,
                        "form": _safe_json(safe_form),
                        "dstatus": dstatus,
                        "at": a.submitted_at or a.created_at,
                    },
                )

            if a.submitted_at:
                purpose = f"APPLICATION_DECLARATION_{a.service_code}"
                ref_app = (a.form or {}).get("eseba_application_no") or a.application_no
                remark = f"Declaration accepted on submission of {ref_app}"
                exists_consent = conn.execute(
                    text(
                        """
                        SELECT 1 FROM whatsapp_service.consent_history
                        WHERE citizen_id = :cid AND remarks = :remark
                        LIMIT 1
                        """
                    ),
                    {"cid": cid, "remark": remark},
                ).fetchone()
                if not exists_consent:
                    crow = conn.execute(
                        text(
                            """
                            INSERT INTO whatsapp_service.core_consent
                                (citizen_id, purpose, consent_status, consent_version, consented_at,
                                 source, created_by, updated_by)
                            VALUES (:cid, :purpose, 'GRANTED', 'v1', :at, 'WHATSAPP', 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                            RETURNING id
                            """
                        ),
                        {"cid": cid, "purpose": purpose, "at": a.submitted_at},
                    ).fetchone()
                    conn.execute(
                        text(
                            """
                            INSERT INTO whatsapp_service.consent_history
                                (consent_id, citizen_id, action, purpose, consent_version, action_at,
                                 action_by, source, remarks, created_by, updated_by)
                            VALUES (:consent_id, :cid, 'GRANTED', :purpose, 'v1', :at,
                                    'CITIZEN', 'WHATSAPP', :remark, 'SYNC_SCRIPT', 'SYNC_SCRIPT')
                            """
                        ),
                        {"consent_id": str(crow[0]), "cid": cid, "purpose": purpose, "at": a.submitted_at, "remark": remark},
                    )

        # Print resulting row counts
        print("\n=== eseba_dit.whatsapp_service row counts ===")
        tables = [
            "config_department",
            "config_service",
            "config_service_document",
            "core_citizen",
            "core_consent",
            "consent_history",
            "msg_session",
            "msg_inbound",
            "msg_outbound",
            "app_draft",
            "app_application",
            "app_document",
            "app_status_history",
            "app_return",
            "app_certificate",
            "api_integration_log",
            "audit_log",
        ]
        for tbl in tables:
            cnt = conn.execute(text(f"SELECT COUNT(*) FROM whatsapp_service.{tbl}")).scalar()
            print(f"  {tbl:24s}: {cnt}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync PoC DB records to eseba_dit.whatsapp_service")
    parser.add_argument("--target-url", default=None, help="Target PostgreSQL URL for eseba_dit")
    parser.add_argument("--dry-run", action="store_true", help="Only print source counts")
    args = parser.parse_args()
    target = _derive_target_url(args.target_url) if not args.dry_run else ""
    sync(target, dry_run=args.dry_run)


if __name__ == "__main__":
    main()

