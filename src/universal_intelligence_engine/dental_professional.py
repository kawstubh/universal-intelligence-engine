"""Oralyn Professional staff identity, RBAC, attendance and clinic chat API.

All queries are scoped to an organisation and active clinic membership. Staff
sessions are distinct from doctor sessions; staff identities never receive UIE
or clinical-authoring privileges.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .dental_auth import hash_password, require_doctor, verify_password
from .dental_store import get_dental_store

router = APIRouter(prefix="/professional", tags=["oralyn-professional"])
STAFF_SESSION_TTL = 60 * 60 * 24 * 14
ROLE_PERMISSIONS = {
    "receptionist": {"patients.read", "appointments.read", "appointments.write", "billing.read", "attendance.self", "chat.use"},
    "assistant": {"patients.read", "appointments.read", "clinical.read", "attendance.self", "chat.use"},
    "accountant": {"patients.read", "billing.read", "billing.write", "expenses.read", "expenses.write", "reports.finance", "attendance.self", "chat.use"},
    "manager": {"patients.read", "appointments.read", "appointments.write", "billing.read", "billing.write", "inventory.read", "inventory.write", "lab.read", "lab.write", "staff.read", "attendance.read", "attendance.self", "reports.read", "chat.use"},
    "inventory": {"inventory.read", "inventory.write", "procurement.read", "procurement.write", "attendance.self", "chat.use"},
    "lab_technician": {"lab.read", "lab.write", "attendance.self", "chat.use"},
    "custom": {"chat.use"},
}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _is_pg(store) -> bool:
    return bool(store.database_url)


def _q(store, sql: str) -> str:
    return sql.replace("?", "%s") if _is_pg(store) else sql


def _org_for_clinic(store, clinic_id: str) -> str:
    rows = store._execute(
        _q(store, "SELECT organisation_id FROM dental_clinics WHERE id=? AND active=true"),
        (clinic_id,),
    )
    if not rows:
        raise HTTPException(404, "Clinic workspace not found")
    return str(rows[0]["organisation_id"])


def _doctor(actor: dict) -> bool:
    return actor.get("actor_type") == "doctor"


def _permissions(actor: dict) -> set[str]:
    if _doctor(actor):
        return {"*"}
    return set(actor.get("permissions") or [])


def _require_permission(actor: dict, permission: str) -> None:
    if "*" in _permissions(actor) or permission in _permissions(actor):
        return
    raise HTTPException(403, detail={"code": "PROFESSIONAL_PERMISSION_DENIED", "permission": permission})


async def require_professional_actor(
    request: Request, authorization: str | None = Header(default=None)
) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Bearer access token required")
    try:
        doctor = await require_doctor(request, authorization)
        return {**doctor, "actor_type": "doctor", "actor_id": str(doctor.get("id") or doctor.get("user_id"))}
    except HTTPException:
        token = authorization[7:].strip()
        if len(token) < 20:
            raise HTTPException(401, "Invalid or expired professional session")
        store = get_dental_store()
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        rows = store._execute(
            _q(store,
               "SELECT s.staff_id,s.clinic_id,s.expires_at,s.revoked,u.organisation_id,u.email,"
               "u.display_name,u.role,u.permissions_json,u.active "
               "FROM dental_staff_sessions s JOIN dental_staff u ON u.id=s.staff_id "
               "JOIN dental_staff_clinic_memberships m ON m.staff_id=u.id AND m.clinic_id=s.clinic_id "
               "JOIN dental_clinics c ON c.id=s.clinic_id "
               "WHERE s.token_hash=? AND m.active=true AND c.active=true"),
            (token_hash,),
        )
        if not rows:
            raise HTTPException(401, "Invalid or expired professional session")
        row = rows[0]
        if row["revoked"] or not row["active"] or int(row["expires_at"]) < int(time.time()):
            raise HTTPException(401, "Professional session expired")
        try:
            permissions = json.loads(row["permissions_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            permissions = {}
        return {
            "actor_type": "staff",
            "actor_id": str(row["staff_id"]),
            "id": str(row["staff_id"]),
            "clinic_id": str(row["clinic_id"]),
            "organisation_id": str(row["organisation_id"]),
            "email": row["email"],
            "display_name": row["display_name"],
            "role": row["role"],
            "permissions": permissions.get("allow", sorted(ROLE_PERMISSIONS.get(row["role"], set()))),
        }


class StaffCreateIn(BaseModel):
    email: str = Field(min_length=6, max_length=320)
    display_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=12, max_length=256)
    role: str = Field(pattern=r"^(receptionist|assistant|accountant|manager|inventory|lab_technician|custom)$")
    clinic_ids: list[str] = Field(default_factory=list, max_length=30)
    permissions: list[str] = Field(default_factory=list, max_length=50)


class StaffLoginIn(BaseModel):
    email: str = Field(min_length=6, max_length=320)
    password: str = Field(min_length=1, max_length=256)
    clinic_id: str | None = None


class AttendanceNoteIn(BaseModel):
    note: str = Field(default="", max_length=500)


class ChatMessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class InventoryItemIn(BaseModel):
    sku: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    unit: str = Field(default="unit", max_length=32)
    reorder_level: float = Field(default=0, ge=0)
    unit_cost_paise: int = Field(default=0, ge=0)


class InventoryMovementIn(BaseModel):
    movement_type: str = Field(pattern=r"^(receipt|consumption|adjustment|return)$")
    quantity: float = Field(gt=0)
    note: str = Field(default="", max_length=500)
    reference_type: str = Field(default="manual", max_length=40)
    reference_id: str | None = Field(default=None, max_length=64)


class LabOrderIn(BaseModel):
    patient_id: str
    lab_name: str = Field(min_length=1, max_length=200)
    work_type: str = Field(min_length=1, max_length=120)
    shade: str = Field(default="", max_length=40)
    due_at: int | None = None
    cost_paise: int = Field(default=0, ge=0)
    notes: str = Field(default="", max_length=4000)


class LabStatusIn(BaseModel):
    status: str = Field(pattern=r"^(requested|sent|in_progress|ready|received|cancelled)$")
    notes: str | None = Field(default=None, max_length=4000)


@router.post("/auth/login")
async def staff_login(body: StaffLoginIn):
    store = get_dental_store()
    email = body.email.strip().lower()
    rows = store._execute(
        _q(store, "SELECT * FROM dental_staff WHERE email=? AND active=true"),
        (email,),
    )
    if not rows or not verify_password(body.password, str(rows[0].get("password_hash") or "")):
        raise HTTPException(401, detail={"code": "INVALID_CREDENTIALS", "message": "Email or password is incorrect"})
    staff = rows[0]
    memberships = store._execute(
        _q(store,
           "SELECT m.clinic_id,c.name FROM dental_staff_clinic_memberships m "
           "JOIN dental_clinics c ON c.id=m.clinic_id "
           "WHERE m.staff_id=? AND m.active=true AND c.active=true ORDER BY c.name"),
        (staff["id"],),
    )
    if body.clinic_id:
        memberships = [m for m in memberships if str(m["clinic_id"]) == body.clinic_id]
    if not memberships:
        raise HTTPException(403, "No active clinic workspace is assigned to this staff account")
    clinic_id = str(memberships[0]["clinic_id"])
    token = secrets.token_urlsafe(48)
    now = _now()
    store._execute(
        _q(store, "INSERT INTO dental_staff_sessions(token_hash,staff_id,clinic_id,expires_at,revoked,created_at) VALUES (?,?,?,?,?,?)"),
        (hashlib.sha256(token.encode()).hexdigest(), staff["id"], clinic_id, int(time.time()) + STAFF_SESSION_TTL, False, now),
    )
    permissions = json.loads(staff.get("permissions_json") or "{}")
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": STAFF_SESSION_TTL,
        "user": {"id": staff["id"], "email": email, "display_name": staff["display_name"], "role": staff["role"], "clinic_id": clinic_id, "actor_type": "staff", "permissions": permissions.get("allow", sorted(ROLE_PERMISSIONS.get(staff["role"], set())))},
        "workspaces": memberships,
    }


@router.get("/staff")
async def list_staff(actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "staff.read")
    if (_doctor(actor) and actor.get("role") not in {"owner", "admin"}) or (not _doctor(actor) and actor.get("role") != "manager"):
        raise HTTPException(403, "Only an organisation owner, administrator or clinic manager can view staff")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    return store._execute(
        _q(store,
           "SELECT u.id,u.email,u.display_name,u.role,u.active,u.created_at "
           "FROM dental_staff u JOIN dental_staff_clinic_memberships m ON m.staff_id=u.id "
           "WHERE u.organisation_id=? AND m.clinic_id=? AND m.active=true ORDER BY u.display_name"),
        (org_id, clinic_id),
    )


@router.post("/staff", status_code=201)
async def create_staff(body: StaffCreateIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    if not _doctor(actor) or actor.get("role") not in {"owner", "admin"}:
        raise HTTPException(403, "Only an organisation owner or administrator can create staff accounts")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    email = body.email.strip().lower()
    if store._execute(_q(store, "SELECT id FROM dental_staff WHERE email=?"), (email,)):
        raise HTTPException(409, "A staff account already uses this email")
    subscription = store._execute(
        _q(store,
           "SELECT s.additional_staff_seats,p.included_staff FROM dental_professional_subscriptions s "
           "JOIN dental_professional_plans p ON p.id=s.plan_id WHERE s.organisation_id=? AND s.status='active'"),
        (org_id,),
    )
    included = int(subscription[0]["included_staff"]) if subscription else 6
    extra = int(subscription[0]["additional_staff_seats"]) if subscription else 0
    current = store._execute(_q(store, "SELECT COUNT(*) AS n FROM dental_staff WHERE organisation_id=? AND active=true"), (org_id,))
    if int(current[0]["n"]) >= included + extra:
        raise HTTPException(402, detail={"code": "STAFF_SEAT_LIMIT_REACHED", "included_staff": included, "additional_seats": extra})
    clinic_ids = list(dict.fromkeys(body.clinic_ids or [clinic_id]))
    for target in clinic_ids:
        if _org_for_clinic(store, target) != org_id:
            raise HTTPException(403, "Staff can only be assigned to workspaces in this organisation")
    valid_permissions = set().union(*ROLE_PERMISSIONS.values()) - {"*"}
    requested_permissions = set(body.permissions)
    if body.role == "custom" and (not requested_permissions.issubset(valid_permissions) or "*" in requested_permissions):
        raise HTTPException(422, "Custom role contains an unsupported permission")
    allow = sorted(requested_permissions if body.role == "custom" else ROLE_PERMISSIONS[body.role])
    staff_id = uuid.uuid4().hex
    now = _now()
    with store.transaction() as connection:
        store._execute(
            _q(store, "INSERT INTO dental_staff(id,organisation_id,home_clinic_id,email,display_name,password_hash,role,permissions_json,active,created_by_doctor_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"),
            (staff_id, org_id, clinic_id, email, body.display_name.strip(), hash_password(body.password), body.role, json.dumps({"allow": allow}), True, str(actor.get("id") or actor.get("actor_id")), now, now),
            connection=connection,
        )
        for target in clinic_ids:
            store._execute(
                _q(store, "INSERT INTO dental_staff_clinic_memberships(staff_id,clinic_id,active,created_at) VALUES (?,?,?,?)"),
                (staff_id, target, True, now),
                connection=connection,
            )
    store.audit(str(actor.get("id") or actor.get("actor_id")), "create", "staff", staff_id, clinic_id=clinic_id)
    return {"id": staff_id, "email": email, "display_name": body.display_name, "role": body.role, "active": True, "clinic_ids": clinic_ids, "permissions": allow}


@router.post("/attendance/check-in")
async def attendance_check_in(body: AttendanceNoteIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "attendance.self")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    actor_id = str(actor["actor_id"])
    open_rows = store._execute(
        _q(store, "SELECT id FROM dental_staff_attendance WHERE staff_id=? AND clinic_id=? AND check_out_at IS NULL"),
        (actor_id, clinic_id),
    )
    if open_rows:
        raise HTTPException(409, "An attendance session is already open")
    attendance_id = uuid.uuid4().hex
    now = int(time.time())
    store._execute(
        _q(store, "INSERT INTO dental_staff_attendance(id,organisation_id,clinic_id,staff_id,check_in_at,check_out_at,note,created_at) VALUES (?,?,?,?,?,NULL,?,?)"),
        (attendance_id, org_id, clinic_id, actor_id, now, body.note, _now()),
    )
    return {"id": attendance_id, "check_in_at": now, "status": "checked_in"}


@router.post("/attendance/check-out")
async def attendance_check_out(actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "attendance.self")
    store = get_dental_store()
    rows = store._execute(
        _q(store, "SELECT id,check_in_at FROM dental_staff_attendance WHERE staff_id=? AND clinic_id=? AND check_out_at IS NULL ORDER BY check_in_at DESC LIMIT 1"),
        (str(actor["actor_id"]), str(actor["clinic_id"])),
    )
    if not rows:
        raise HTTPException(409, "No open attendance session")
    now = int(time.time())
    store._execute(_q(store, "UPDATE dental_staff_attendance SET check_out_at=? WHERE id=?"), (now, rows[0]["id"]))
    return {"id": rows[0]["id"], "check_in_at": rows[0]["check_in_at"], "check_out_at": now, "status": "checked_out"}


@router.get("/attendance")
async def attendance_report(actor: Annotated[dict, Depends(require_professional_actor)], since: int | None = None):
    _require_permission(actor, "attendance.read")
    store = get_dental_store()
    org_id = _org_for_clinic(store, str(actor["clinic_id"]))
    query = "SELECT a.id,a.staff_id,s.display_name,a.clinic_id,a.check_in_at,a.check_out_at,a.note FROM dental_staff_attendance a JOIN dental_staff s ON s.id=a.staff_id WHERE a.organisation_id=?"
    params: list[Any] = [org_id]
    if since is not None:
        query += " AND a.check_in_at>=?"
        params.append(since)
    query += " ORDER BY a.check_in_at DESC LIMIT 500"
    return store._execute(_q(store, query), tuple(params))


@router.get("/chat")
async def list_chat(actor: Annotated[dict, Depends(require_professional_actor)], before: str | None = None):
    _require_permission(actor, "chat.use")
    store = get_dental_store()
    query = "SELECT id,sender_type,sender_id,body,created_at FROM dental_staff_chat_messages WHERE clinic_id=?"
    params: list[Any] = [str(actor["clinic_id"])]
    if before:
        query += " AND created_at<?"
        params.append(before)
    query += " ORDER BY created_at DESC LIMIT 100"
    return list(reversed(store._execute(_q(store, query), tuple(params))))


@router.post("/chat", status_code=201)
async def send_chat(body: ChatMessageIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "chat.use")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    item = {"id": uuid.uuid4().hex, "organisation_id": org_id, "clinic_id": clinic_id, "sender_type": actor["actor_type"], "sender_id": str(actor["actor_id"]), "body": body.body.strip(), "created_at": _now()}
    store._execute(
        _q(store, "INSERT INTO dental_staff_chat_messages(id,organisation_id,clinic_id,sender_type,sender_id,body,created_at) VALUES (?,?,?,?,?,?,?)"),
        tuple(item[k] for k in ("id","organisation_id","clinic_id","sender_type","sender_id","body","created_at")),
    )
    return item


@router.get("/inventory")
async def list_inventory(actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "inventory.read")
    store = get_dental_store()
    rows = store._execute(_q(store, "SELECT * FROM dental_inventory_items WHERE clinic_id=? AND active=true ORDER BY name"), (str(actor["clinic_id"]),))
    return [{"id":r["id"],"sku":r["sku"],"name":r["name"],"unit":r["unit"],"quantity_on_hand":float(r["quantity_on_hand"]),"reorder_level":float(r["reorder_level"]),"unit_cost_paise":r["unit_cost_paise"],"low_stock":float(r["quantity_on_hand"])<=float(r["reorder_level"])} for r in rows]


@router.post("/inventory", status_code=201)
async def create_inventory_item(body: InventoryItemIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "inventory.write")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    item_id, now = uuid.uuid4().hex, _now()
    store._execute(_q(store, "INSERT INTO dental_inventory_items(id,organisation_id,clinic_id,sku,name,unit,quantity_on_hand,reorder_level,unit_cost_paise,active,created_at,updated_at) VALUES (?,?,?,?,?,?,0,?,?,true,?,?)"),
        (item_id,org_id,clinic_id,body.sku.strip(),body.name.strip(),body.unit,body.reorder_level,body.unit_cost_paise,now,now))
    return {"id":item_id,**body.model_dump(),"quantity_on_hand":0,"low_stock":True}


@router.post("/inventory/{item_id}/movements", status_code=201)
async def move_inventory(item_id: str, body: InventoryMovementIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "inventory.write")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    item = store._execute(_q(store, "SELECT quantity_on_hand FROM dental_inventory_items WHERE id=? AND clinic_id=? AND active=true"), (item_id,clinic_id))
    if not item:
        raise HTTPException(404, "Inventory item not found")
    old = float(item[0]["quantity_on_hand"])
    delta = -body.quantity if body.movement_type == "consumption" else body.quantity
    new = old + delta
    if new < 0:
        raise HTTPException(409, "Insufficient stock for this movement")
    org_id = _org_for_clinic(store, clinic_id)
    movement_id, now = uuid.uuid4().hex, _now()
    with store.transaction() as connection:
        store._execute(_q(store, "UPDATE dental_inventory_items SET quantity_on_hand=?,updated_at=? WHERE id=? AND clinic_id=?"), (new,now,item_id,clinic_id), connection=connection)
        store._execute(_q(store, "INSERT INTO dental_inventory_movements(id,organisation_id,clinic_id,item_id,movement_type,quantity_delta,reference_type,reference_id,note,actor_type,actor_id,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"),
            (movement_id,org_id,clinic_id,item_id,body.movement_type,delta,body.reference_type,body.reference_id,body.note,actor["actor_type"],actor["actor_id"],now), connection=connection)
    return {"id":movement_id,"item_id":item_id,"quantity_delta":delta,"quantity_on_hand":new,"low_stock":new<=float(item[0]["quantity_on_hand"])}


@router.get("/lab-orders")
async def list_lab_orders(actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "lab.read")
    return get_dental_store()._execute(_q(get_dental_store(), "SELECT * FROM dental_lab_orders WHERE clinic_id=? ORDER BY created_at DESC LIMIT 500"), (str(actor["clinic_id"]),))


@router.post("/lab-orders", status_code=201)
async def create_lab_order(body: LabOrderIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "lab.write")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    if not store.get_patient(body.patient_id, clinic_id):
        raise HTTPException(404, "Patient not found in this clinic")
    item = {"id":uuid.uuid4().hex,"organisation_id":org_id,"clinic_id":clinic_id,"patient_id":body.patient_id,"lab_name":body.lab_name,"work_type":body.work_type,"shade":body.shade,"status":"requested","sent_at":None,"due_at":body.due_at,"received_at":None,"cost_paise":body.cost_paise,"notes":body.notes,"created_by":actor["actor_id"],"created_at":_now(),"updated_at":_now()}
    store._execute(_q(store, "INSERT INTO dental_lab_orders(id,organisation_id,clinic_id,patient_id,lab_name,work_type,shade,status,sent_at,due_at,received_at,cost_paise,notes,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"), tuple(item[k] for k in ("id","organisation_id","clinic_id","patient_id","lab_name","work_type","shade","status","sent_at","due_at","received_at","cost_paise","notes","created_by","created_at","updated_at")))
    return item


@router.patch("/lab-orders/{order_id}")
async def update_lab_order(order_id: str, body: LabStatusIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "lab.write")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    rows = store._execute(_q(store, "SELECT id,status FROM dental_lab_orders WHERE id=? AND clinic_id=?"), (order_id,clinic_id))
    if not rows:
        raise HTTPException(404, "Lab order not found")
    now = int(time.time())
    if body.status == "received" and rows[0]["status"] not in {"ready","sent","in_progress"}:
        raise HTTPException(409, "A lab order must be in progress or ready before receipt")
    fields = {"status":body.status,"updated_at":_now()}
    if body.notes is not None:
        fields["notes"] = body.notes
    if body.status == "sent":
        fields["sent_at"] = now
    if body.status == "received":
        fields["received_at"] = now
    assignments = ",".join(f"{key}=?" for key in fields)
    store._execute(_q(store, f"UPDATE dental_lab_orders SET {assignments} WHERE id=? AND clinic_id=?"), tuple(fields.values())+(order_id,clinic_id))
    return {"id":order_id,**fields}


@router.get("/storage")
async def storage_usage(actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "patients.read")
    store = get_dental_store()
    org_id = _org_for_clinic(store, str(actor["clinic_id"]))
    rows = store._execute(_q(store, "SELECT used_bytes,quota_bytes FROM dental_storage_usage WHERE organisation_id=?"), (org_id,))
    used, quota = (int(rows[0]["used_bytes"]),int(rows[0]["quota_bytes"])) if rows else (0,5*1024*1024*1024)
    return {"used_bytes":used,"quota_bytes":quota,"remaining_bytes":max(0,quota-used),"usage_percent":round(used/quota*100,2) if quota else 0,"quota_gb":round(quota/(1024**3),2)}


class SupplierIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=320)
    gstin: str = Field(default="", max_length=15)
    address: str = Field(default="", max_length=2000)


class PurchaseOrderItemIn(BaseModel):
    inventory_item_id: str
    quantity: float = Field(gt=0)
    unit_cost_paise: int = Field(ge=0)


class PurchaseOrderIn(BaseModel):
    supplier_id: str
    order_number: str = Field(min_length=1, max_length=80)
    items: list[PurchaseOrderItemIn] = Field(min_length=1, max_length=100)
    tax_paise: int = Field(default=0, ge=0)
    expected_at: int | None = None


class PurchaseOrderReceiptItemIn(BaseModel):
    inventory_item_id: str
    quantity: float = Field(gt=0)


class PurchaseOrderReceiptIn(BaseModel):
    items: list[PurchaseOrderReceiptItemIn] = Field(min_length=1, max_length=100)


class QuotationItemIn(BaseModel):
    description: str = Field(min_length=1, max_length=200)
    quantity: float = Field(gt=0)
    unit_price_paise: int = Field(ge=0)
    tax_rate_bps: int = Field(default=0, ge=0, le=10000)


class QuotationIn(BaseModel):
    patient_id: str
    quote_number: str = Field(min_length=1, max_length=80)
    items: list[QuotationItemIn] = Field(min_length=1, max_length=100)


class QuotationStatusIn(BaseModel):
    status: str = Field(pattern=r"^(accepted|rejected|expired)$")


class ExpenseIn(BaseModel):
    category: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=500)
    amount_paise: int = Field(ge=0)
    tax_paise: int = Field(default=0, ge=0)
    expense_date: int
    supplier_id: str | None = None
    invoice_reference: str = Field(default="", max_length=100)


class ConsentIn(BaseModel):
    patient_id: str
    treatment_name: str = Field(min_length=1, max_length=200)
    form_version: str = Field(min_length=1, max_length=40)
    content_hash: str = Field(pattern=r"^[a-fA-F0-9]{64}$")
    acknowledgement_method: str = Field(pattern=r"^(in_person|otp|digital_signature)$")


class ConsentAcknowledgeIn(BaseModel):
    acknowledged_at: int | None = None


class PrescriptionIn(BaseModel):
    patient_id: str
    items: list[dict[str, Any]] = Field(min_length=1, max_length=50)
    instructions: str = Field(default="", max_length=4000)


@router.get("/suppliers")
async def list_suppliers(actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "procurement.read")
    store = get_dental_store()
    org_id = _org_for_clinic(store, str(actor["clinic_id"]))
    return store._execute(_q(store, "SELECT id,name,phone,email,gstin,address,active,created_at FROM dental_suppliers WHERE organisation_id=? AND active=true ORDER BY name"), (org_id,))


@router.post("/suppliers", status_code=201)
async def create_supplier(body: SupplierIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "procurement.write")
    store = get_dental_store()
    org_id = _org_for_clinic(store, str(actor["clinic_id"]))
    item = {"id":uuid.uuid4().hex,"organisation_id":org_id,"name":body.name.strip(),"phone":body.phone.strip(),"email":body.email.strip().lower(),"gstin":body.gstin.strip().upper(),"address":body.address.strip(),"active":True,"created_at":_now()}
    store._execute(_q(store, "INSERT INTO dental_suppliers(id,organisation_id,name,phone,email,gstin,address,active,created_at) VALUES (?,?,?,?,?,?,?,?,?)"), tuple(item[k] for k in ("id","organisation_id","name","phone","email","gstin","address","active","created_at")))
    return item


@router.post("/purchase-orders", status_code=201)
async def create_purchase_order(body: PurchaseOrderIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "procurement.write")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    supplier = store._execute(_q(store, "SELECT id FROM dental_suppliers WHERE id=? AND organisation_id=? AND active=true"), (body.supplier_id,org_id))
    if not supplier:
        raise HTTPException(404, "Supplier not found in this organisation")
    subtotal = 0
    validated_items = []
    for line in body.items:
        found = store._execute(_q(store, "SELECT id FROM dental_inventory_items WHERE id=? AND clinic_id=? AND active=true"), (line.inventory_item_id,clinic_id))
        if not found:
            raise HTTPException(404, "A purchase-order item is not in this clinic")
        line_total = round(line.quantity * line.unit_cost_paise)
        subtotal += line_total
        validated_items.append((line.inventory_item_id,line.quantity,line.unit_cost_paise))
    total = subtotal + body.tax_paise
    po_id, now = uuid.uuid4().hex, _now()
    with store.transaction() as connection:
        store._execute(_q(store, "INSERT INTO dental_purchase_orders(id,organisation_id,clinic_id,supplier_id,order_number,status,subtotal_paise,tax_paise,total_paise,expected_at,received_at,created_by,created_at,updated_at) VALUES (?,?,?,?,?,'draft',?,?,?,?,NULL,?,?,?)"),
            (po_id,org_id,clinic_id,body.supplier_id,body.order_number,subtotal,body.tax_paise,total,body.expected_at,str(actor["actor_id"]),now,now),connection=connection)
        for item_id,qty,cost in validated_items:
            store._execute(_q(store, "INSERT INTO dental_purchase_order_items(id,purchase_order_id,inventory_item_id,quantity,unit_cost_paise,created_at) VALUES (?,?,?,?,?,?)"), (uuid.uuid4().hex,po_id,item_id,qty,cost,now),connection=connection)
    return {"id":po_id,"order_number":body.order_number,"status":"draft","subtotal_paise":subtotal,"tax_paise":body.tax_paise,"total_paise":total,"item_count":len(validated_items)}


@router.post("/purchase-orders/{order_id}/receive")
async def receive_purchase_order(
    order_id: str,
    actor: Annotated[dict, Depends(require_professional_actor)],
    body: PurchaseOrderReceiptIn | None = None,
):
    _require_permission(actor, "procurement.write")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    rows = store._execute(
        _q(store, "SELECT id,status FROM dental_purchase_orders WHERE id=? AND clinic_id=?"),
        (order_id, clinic_id),
    )
    if not rows:
        raise HTTPException(404, "Purchase order not found")
    if rows[0]["status"] in {"received", "cancelled"}:
        raise HTTPException(409, "This purchase order cannot receive further items")
    items = store._execute(
        _q(store, "SELECT inventory_item_id,quantity,received_quantity FROM dental_purchase_order_items WHERE purchase_order_id=?"),
        (order_id,),
    )
    if not items:
        raise HTTPException(409, "Purchase order has no line items")
    remaining = {
        str(line["inventory_item_id"]): float(line["quantity"]) - float(line["received_quantity"] or 0)
        for line in items
    }
    if body is None:
        receipt = {item_id: qty for item_id, qty in remaining.items() if qty > 0}
    else:
        receipt = {}
        for line in body.items:
            if line.inventory_item_id in receipt:
                raise HTTPException(422, "A purchase-order item can appear only once per receipt")
            if line.inventory_item_id not in remaining:
                raise HTTPException(422, "Receipt contains an item not present on this purchase order")
            if line.quantity > remaining[line.inventory_item_id] + 1e-9:
                raise HTTPException(422, "Received quantity exceeds the outstanding purchase-order quantity")
            receipt[line.inventory_item_id] = line.quantity
    if not receipt:
        raise HTTPException(409, "No outstanding quantities remain to receive")
    now = int(time.time())
    received_total = 0
    all_received = True
    org_id = _org_for_clinic(store, clinic_id)
    with store.transaction() as connection:
        for line in items:
            item_id = str(line["inventory_item_id"])
            received_now = receipt.get(item_id, 0)
            cumulative = float(line["received_quantity"] or 0) + received_now
            if cumulative + 1e-9 < float(line["quantity"]):
                all_received = False
            if received_now <= 0:
                continue
            store._execute(
                _q(store, "UPDATE dental_purchase_order_items SET received_quantity=? WHERE purchase_order_id=? AND inventory_item_id=?"),
                (cumulative, order_id, item_id), connection=connection,
            )
            store._execute(
                _q(store, "UPDATE dental_inventory_items SET quantity_on_hand=quantity_on_hand+?,updated_at=? WHERE id=? AND clinic_id=?"),
                (received_now, _now(), item_id, clinic_id), connection=connection,
            )
            store._execute(
                _q(store, "INSERT INTO dental_inventory_movements(id,organisation_id,clinic_id,item_id,movement_type,quantity_delta,reference_type,reference_id,note,actor_type,actor_id,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"),
                (uuid.uuid4().hex, org_id, clinic_id, item_id, "receipt", received_now,
                 "purchase_order", order_id, "Purchase order goods received",
                 actor["actor_type"], actor["actor_id"], _now()), connection=connection,
            )
            received_total += 1
        status = "received" if all_received else "partially_received"
        store._execute(
            _q(store, "UPDATE dental_purchase_orders SET status=?,received_at=?,updated_at=? WHERE id=? AND clinic_id=?"),
            (status, now if all_received else None, _now(), order_id, clinic_id), connection=connection,
        )
    return {
        "id": order_id, "status": status, "received_at": now if all_received else None,
        "line_items_updated": received_total,
        "received_quantities": receipt,
        "outstanding_quantities": {
            item_id: max(0, qty - receipt.get(item_id, 0))
            for item_id, qty in remaining.items()
        },
    }


@router.get("/purchase-orders")
async def list_purchase_orders(actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "procurement.read")
    store = get_dental_store()
    return store._execute(_q(store, "SELECT * FROM dental_purchase_orders WHERE clinic_id=? ORDER BY created_at DESC LIMIT 300"), (str(actor["clinic_id"]),))


@router.post("/quotations", status_code=201)
async def create_quotation(body: QuotationIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "billing.write")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    if not store.get_patient(body.patient_id, clinic_id):
        raise HTTPException(404, "Patient not found in this clinic")
    subtotal = sum(round(line.quantity * line.unit_price_paise) for line in body.items)
    tax = sum(round(line.quantity * line.unit_price_paise * line.tax_rate_bps / 10000) for line in body.items)
    quote_id, now = uuid.uuid4().hex, _now()
    item = {"id":quote_id,"organisation_id":org_id,"clinic_id":clinic_id,"patient_id":body.patient_id,"quote_number":body.quote_number,"items_json":json.dumps([line.model_dump() for line in body.items]),"subtotal_paise":subtotal,"tax_paise":tax,"total_paise":subtotal+tax,"status":"draft","accepted_at":None,"created_by":actor["actor_id"],"created_at":now,"updated_at":now}
    store._execute(_q(store, "INSERT INTO dental_quotations(id,organisation_id,clinic_id,patient_id,quote_number,items_json,subtotal_paise,tax_paise,total_paise,status,accepted_at,created_by,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,'draft',NULL,?,?,?)"), tuple(item[k] for k in ("id","organisation_id","clinic_id","patient_id","quote_number","items_json","subtotal_paise","tax_paise","total_paise","created_by","created_at","updated_at")))
    return {k:v for k,v in item.items() if k != "items_json"} | {"items":[line.model_dump() for line in body.items]}


@router.get("/quotations")
async def list_quotations(actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "billing.read")
    store = get_dental_store()
    rows = store._execute(_q(store, "SELECT * FROM dental_quotations WHERE clinic_id=? ORDER BY created_at DESC LIMIT 500"), (str(actor["clinic_id"]),))
    for row in rows:
        row["items"] = json.loads(row.pop("items_json") or "[]")
    return rows


@router.patch("/quotations/{quote_id}")
async def update_quotation_status(quote_id: str, body: QuotationStatusIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "billing.write")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    rows = store._execute(_q(store, "SELECT status FROM dental_quotations WHERE id=? AND clinic_id=?"), (quote_id,clinic_id))
    if not rows:
        raise HTTPException(404, "Quotation not found")
    if rows[0]["status"] != "draft":
        raise HTTPException(409, "Only draft quotations can be decided")
    accepted_at = int(time.time()) if body.status == "accepted" else None
    store._execute(_q(store, "UPDATE dental_quotations SET status=?,accepted_at=?,updated_at=? WHERE id=? AND clinic_id=?"), (body.status,accepted_at,_now(),quote_id,clinic_id))
    return {"id":quote_id,"status":body.status,"accepted_at":accepted_at}


@router.get("/expenses")
async def list_expenses(actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "expenses.read")
    store = get_dental_store()
    return store._execute(_q(store, "SELECT * FROM dental_expenses WHERE clinic_id=? ORDER BY expense_date DESC LIMIT 500"), (str(actor["clinic_id"]),))


@router.post("/expenses", status_code=201)
async def create_expense(body: ExpenseIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "expenses.write")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    if body.supplier_id:
        supplier = store._execute(_q(store, "SELECT id FROM dental_suppliers WHERE id=? AND organisation_id=?"), (body.supplier_id,org_id))
        if not supplier:
            raise HTTPException(404, "Supplier not found")
    item = {"id":uuid.uuid4().hex,"organisation_id":org_id,"clinic_id":clinic_id,"supplier_id":body.supplier_id,"category":body.category,"description":body.description,"amount_paise":body.amount_paise,"tax_paise":body.tax_paise,"expense_date":body.expense_date,"invoice_reference":body.invoice_reference,"created_by":actor["actor_id"],"created_at":_now()}
    store._execute(_q(store, "INSERT INTO dental_expenses(id,organisation_id,clinic_id,supplier_id,category,description,amount_paise,tax_paise,expense_date,invoice_reference,created_by,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"), tuple(item[k] for k in ("id","organisation_id","clinic_id","supplier_id","category","description","amount_paise","tax_paise","expense_date","invoice_reference","created_by","created_at")))
    return item


@router.post("/consents", status_code=201)
async def create_consent(body: ConsentIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    if not _doctor(actor):
        raise HTTPException(403, "Only an authorised doctor can issue clinical consent forms")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    if not store.get_patient(body.patient_id, clinic_id):
        raise HTTPException(404, "Patient not found in this clinic")
    consent_id, now = uuid.uuid4().hex, _now()
    store._execute(_q(store, "INSERT INTO dental_consent_forms(id,organisation_id,clinic_id,patient_id,treatment_name,form_version,content_hash,acknowledgement_method,acknowledged_at,document_id,created_by_doctor_id,created_at) VALUES (?,?,?,?,?,?,?,?,NULL,NULL,?,?)"), (consent_id,org_id,clinic_id,body.patient_id,body.treatment_name,body.form_version,body.content_hash,body.acknowledgement_method,actor["actor_id"],now))
    return {"id":consent_id,"patient_id":body.patient_id,"treatment_name":body.treatment_name,"status":"awaiting_acknowledgement","created_at":now}


@router.post("/consents/{consent_id}/acknowledge")
async def acknowledge_consent(consent_id: str, body: ConsentAcknowledgeIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    if not _doctor(actor):
        raise HTTPException(403, "Clinical consent acknowledgement must be recorded by the doctor")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    rows = store._execute(_q(store, "SELECT id,acknowledged_at FROM dental_consent_forms WHERE id=? AND clinic_id=?"), (consent_id,clinic_id))
    if not rows:
        raise HTTPException(404, "Consent form not found")
    if rows[0]["acknowledged_at"] is not None:
        raise HTTPException(409, "Consent has already been acknowledged")
    acknowledged_at = body.acknowledged_at or int(time.time())
    store._execute(_q(store, "UPDATE dental_consent_forms SET acknowledged_at=? WHERE id=? AND clinic_id=?"), (acknowledged_at,consent_id,clinic_id))
    return {"id":consent_id,"status":"acknowledged","acknowledged_at":acknowledged_at}


@router.get("/consents")
async def list_consents(actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "clinical.read")
    store = get_dental_store()
    return store._execute(_q(store, "SELECT id,patient_id,treatment_name,form_version,acknowledgement_method,acknowledged_at,created_at FROM dental_consent_forms WHERE clinic_id=? ORDER BY created_at DESC LIMIT 500"), (str(actor["clinic_id"]),))


@router.post("/prescriptions", status_code=201)
async def create_prescription(body: PrescriptionIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    if not _doctor(actor):
        raise HTTPException(403, "Only an authorised doctor can create prescriptions")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    if not store.get_patient(body.patient_id, clinic_id):
        raise HTTPException(404, "Patient not found in this clinic")
    prescription_id, now = uuid.uuid4().hex, _now()
    store._execute(_q(store, "INSERT INTO dental_prescriptions(id,organisation_id,clinic_id,patient_id,items_json,instructions,status,created_by_doctor_id,created_at,updated_at) VALUES (?,?,?,?,?,?,'issued',?,?,?)"), (prescription_id,org_id,clinic_id,body.patient_id,json.dumps(body.items),body.instructions,actor["actor_id"],now,now))
    return {"id":prescription_id,"patient_id":body.patient_id,"items":body.items,"instructions":body.instructions,"status":"issued","created_at":now}


class StaffActiveIn(BaseModel):
    active: bool


@router.patch("/staff/{staff_id}/active")
async def set_staff_active(staff_id: str, body: StaffActiveIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    if not _doctor(actor) or actor.get("role") not in {"owner", "admin"}:
        raise HTTPException(403, "Only an organisation owner or administrator can manage staff access")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    rows = store._execute(_q(store, "SELECT id,active FROM dental_staff WHERE id=? AND organisation_id=?"), (staff_id,org_id))
    if not rows:
        raise HTTPException(404, "Staff account not found in this organisation")
    now = _now()
    with store.transaction() as connection:
        store._execute(_q(store, "UPDATE dental_staff SET active=?,updated_at=? WHERE id=? AND organisation_id=?"), (body.active,now,staff_id,org_id),connection=connection)
        if not body.active:
            store._execute(_q(store, "UPDATE dental_staff_sessions SET revoked=true WHERE staff_id=?"), (staff_id,),connection=connection)
        store._execute(_q(store, "UPDATE dental_staff_clinic_memberships SET active=? WHERE staff_id=?"), (body.active,staff_id),connection=connection)
    store.audit(str(actor["actor_id"]), "deactivate" if not body.active else "reactivate", "staff", staff_id, clinic_id=clinic_id)
    return {"id":staff_id,"active":body.active}


@router.get("/subscription")
async def professional_subscription(actor: Annotated[dict, Depends(require_professional_actor)]):
    if not _doctor(actor) or actor.get("role") not in {"owner", "admin"}:
        raise HTTPException(403, "Only an organisation owner or administrator can view subscription usage")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    subscription = store._execute(_q(store,
        "SELECT s.status,s.additional_staff_seats,s.additional_branches,s.storage_bytes_override,"
        "p.id AS plan_id,p.name AS plan_name,p.included_doctors,p.included_staff,p.included_storage_bytes,p.included_branches "
        "FROM dental_professional_subscriptions s JOIN dental_professional_plans p ON p.id=s.plan_id "
        "WHERE s.organisation_id=?"), (org_id,))
    plan = subscription[0] if subscription else {
        "status":"not_configured","plan_id":"professional","plan_name":"Oralyn Professional",
        "included_doctors":1,"included_staff":6,"included_storage_bytes":5*1024*1024*1024,
        "included_branches":1,"additional_staff_seats":0,"additional_branches":0,"storage_bytes_override":None
    }
    staff_count = store._execute(_q(store, "SELECT COUNT(*) AS n FROM dental_staff WHERE organisation_id=? AND active=true"), (org_id,))
    doctor_count = store._execute(_q(store,
        "SELECT COUNT(DISTINCT m.doctor_id) AS n FROM dental_doctor_memberships m "
        "JOIN dental_clinics c ON c.id=m.clinic_id WHERE c.organisation_id=? AND m.active=true"), (org_id,))
    branch_count = store._execute(_q(store, "SELECT COUNT(*) AS n FROM dental_clinics WHERE organisation_id=? AND active=true"), (org_id,))
    storage = store._execute(_q(store, "SELECT used_bytes,quota_bytes FROM dental_storage_usage WHERE organisation_id=?"), (org_id,))
    used_bytes = int(storage[0]["used_bytes"]) if storage else 0
    quota_bytes = int(plan["storage_bytes_override"] or plan["included_storage_bytes"])
    return {
        "plan_id":plan["plan_id"],"plan_name":plan["plan_name"],"status":plan["status"],
        "included_doctors":int(plan["included_doctors"]),"active_doctors":int(doctor_count[0]["n"]),
        "included_staff":int(plan["included_staff"]),"additional_staff_seats":int(plan["additional_staff_seats"]),
        "active_staff":int(staff_count[0]["n"]),"staff_limit":int(plan["included_staff"])+int(plan["additional_staff_seats"]),
        "included_branches":int(plan["included_branches"]),"additional_branches":int(plan["additional_branches"]),
        "active_branches":int(branch_count[0]["n"]),"branch_limit":int(plan["included_branches"])+int(plan["additional_branches"]),
        "storage_used_bytes":used_bytes,"storage_quota_bytes":quota_bytes,
        "storage_remaining_bytes":max(0,quota_bytes-used_bytes)
    }


class SupportCaseIn(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=8000)
    priority: str = Field(default="normal", pattern=r"^(normal|high|urgent)$")


class OutboxMessageIn(BaseModel):
    channel: str = Field(pattern=r"^(whatsapp|sms)$")
    recipient: str = Field(min_length=7, max_length=320)
    template_key: str = Field(min_length=1, max_length=120)
    payload: dict[str, Any] = Field(default_factory=dict)
    scheduled_at: int | None = None


@router.post("/support-cases", status_code=201)
async def create_support_case(body: SupportCaseIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    if not _doctor(actor):
        raise HTTPException(403, "Priority support cases can only be opened by the clinic doctor")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    case_id, now = uuid.uuid4().hex, _now()
    store._execute(_q(store, "INSERT INTO dental_priority_support_cases(id,organisation_id,clinic_id,created_by_doctor_id,subject,description,priority,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,'open',?,?)"), (case_id,org_id,clinic_id,actor["actor_id"],body.subject.strip(),body.description.strip(),body.priority,now,now))
    return {"id":case_id,"subject":body.subject,"priority":body.priority,"status":"open","created_at":now}


@router.get("/support-cases")
async def list_support_cases(actor: Annotated[dict, Depends(require_professional_actor)]):
    if not _doctor(actor):
        raise HTTPException(403, "Priority support history is doctor-only")
    store = get_dental_store()
    return store._execute(_q(store, "SELECT id,subject,priority,status,created_at,updated_at FROM dental_priority_support_cases WHERE organisation_id=? ORDER BY created_at DESC LIMIT 100"), (_org_for_clinic(store,str(actor["clinic_id"])),))


@router.post("/messages/outbox", status_code=202)
async def enqueue_patient_message(body: OutboxMessageIn, actor: Annotated[dict, Depends(require_professional_actor)]):
    _require_permission(actor, "appointments.write")
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    org_id = _org_for_clinic(store, clinic_id)
    message_id, now = uuid.uuid4().hex, _now()
    store._execute(_q(store, "INSERT INTO dental_message_outbox(id,organisation_id,clinic_id,channel,recipient,template_key,payload_json,status,provider_message_id,attempts,last_error,scheduled_at,sent_at,created_at) VALUES (?,?,?,?,?,?,?,'queued',NULL,0,NULL,?,NULL,?)"),
        (message_id,org_id,clinic_id,body.channel,body.recipient.strip(),body.template_key,json.dumps(body.payload),body.scheduled_at if body.scheduled_at is not None else int(time.time()),now))
    return {"id":message_id,"channel":body.channel,"status":"queued","scheduled_at":body.scheduled_at}


@router.get("/analytics/overview")
async def professional_analytics(actor: Annotated[dict, Depends(require_professional_actor)], since: str | None = None):
    if not _doctor(actor) and not ({"reports.read", "reports.finance"} & _permissions(actor)):
        raise HTTPException(403, detail={"code": "PROFESSIONAL_PERMISSION_DENIED", "permission": "reports.read or reports.finance"})
    store = get_dental_store()
    clinic_id = str(actor["clinic_id"])
    predicate = " AND created_at>=?" if since else ""
    params = (clinic_id,since) if since else (clinic_id,)
    invoice_rows = store._execute(_q(store,
        "SELECT COUNT(*) AS invoice_count,COALESCE(SUM(total_paise),0) AS invoiced_paise,"
        "COALESCE(SUM(paid_paise),0) AS collected_paise,"
        "COALESCE(SUM(total_paise-paid_paise),0) AS outstanding_paise "
        "FROM dental_invoices WHERE clinic_id=? AND status<>'void'"+predicate), params)
    appointment_predicate = " AND created_at>=?" if since else ""
    appointment_rows = store._execute(_q(store,
        "SELECT COUNT(*) AS appointment_count,"
        "SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed_count,"
        "SUM(CASE WHEN status='cancelled' THEN 1 ELSE 0 END) AS cancelled_count "
        "FROM dental_appointments WHERE clinic_id=?"+appointment_predicate), params)
    treatment_rows = store._execute(_q(store,
        "SELECT treatment_type,COUNT(*) AS appointment_count FROM dental_appointments "
        "WHERE clinic_id=?"+appointment_predicate+" GROUP BY treatment_type ORDER BY appointment_count DESC LIMIT 20"), params)
    expense_predicate = " AND created_at>=?" if since else ""
    expense_rows = store._execute(_q(store,
        "SELECT COALESCE(SUM(amount_paise+tax_paise),0) AS expenses_paise FROM dental_expenses WHERE clinic_id=?"+expense_predicate), params)
    return {
        "clinic_id":clinic_id,
        "period_start":since,
        "invoices":{"count":int(invoice_rows[0]["invoice_count"] or 0),"invoiced_paise":int(invoice_rows[0]["invoiced_paise"] or 0),"collected_paise":int(invoice_rows[0]["collected_paise"] or 0),"outstanding_paise":int(invoice_rows[0]["outstanding_paise"] or 0)},
        "appointments":{"count":int(appointment_rows[0]["appointment_count"] or 0),"completed":int(appointment_rows[0]["completed_count"] or 0),"cancelled":int(appointment_rows[0]["cancelled_count"] or 0)},
        "expenses_paise":int(expense_rows[0]["expenses_paise"] or 0),
        "treatment_mix":treatment_rows
    }
