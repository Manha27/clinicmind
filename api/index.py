"""Clinic app: every data route needs a staff login and is limited to that clinic."""
import hashlib, hmac, os, sys, time, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.clinic_tables import audit, logins
from app.db import get_db
from app.llm import LLMUnavailable, generate_full
from app.memory.retrieve import hybrid_search
from app.memory.service import extract_pending
from app.models import Lead, Memory, MemoryEvent, Message, Thread
from evals.fixtures import SCENARIOS, when

SECRET = os.environ["SESSION_SECRET"].encode()
assert len(SECRET) >= 32, "SESSION_SECRET must be 32+ characters"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def headers(request, call_next):
    r = await call_next(request)
    r.headers.update({"Cache-Control": "no-store", "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff"})
    return r


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class Patient(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    phone: str = Field(max_length=30)
    consent: bool


class Text(BaseModel):
    text: str = Field(min_length=2, max_length=1500)
    direction: str = Field(default='in', pattern='^(in|out|internal)


def sign(value: str) -> str:
    return hmac.new(SECRET, value.encode(), "sha256").hexdigest()


def log(db, email, action, lead_id=None):
    db.execute(audit.insert().values(email=email, action=action, lead_id=lead_id))
    db.commit()


def staff(request: Request, db: Session = Depends(get_db)):
    uid, _, rest = request.cookies.get("cm", "").partition(".")
    expires, _, signature = rest.partition(".")
    if not hmac.compare_digest(signature.encode(), sign(f"{uid}.{expires}").encode()) or int(expires) < time.time():
        raise HTTPException(401, "Please sign in")
    user = db.execute(select(logins).where(logins.c.id == uuid.UUID(uid))).first()
    if not user:
        raise HTTPException(401, "Please sign in")
    return user


def patient(pid: uuid.UUID, user=Depends(staff), db: Session = Depends(get_db)) -> Lead:
    lead = db.get(Lead, pid)
    if not lead or lead.org_id != user.org_id:
        raise HTTPException(404, "Patient not found")
    return lead


@app.get("/")
def page():
    return FileResponse(ROOT / "web" / "index.html")


@app.post("/api/login")
def login(body: Login, response: Response, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    since = datetime.now(timezone.utc) - timedelta(minutes=15)
    failed = db.scalar(select(func.count()).select_from(audit).where(
        audit.c.email == email, audit.c.action == "login_failed", audit.c.at > since))
    if failed >= 5:
        raise HTTPException(429, "Too many attempts. Wait 15 minutes.")
    user = db.execute(select(logins).where(logins.c.email == email)).first()
    salt, digest = user.password_hash.split(":") if user else ("00" * 16, "")
    given = hashlib.scrypt(body.password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()
    if not hmac.compare_digest(given, digest):
        log(db, email, "login_failed")
        raise HTTPException(401, "Wrong email or password")
    value = f"{user.id}.{int(time.time()) + 8 * 3600}"
    response.set_cookie("cm", f"{value}.{sign(value)}", httponly=True, secure=True, samesite="strict", max_age=8 * 3600)
    log(db, email, "login")
    return {}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("cm")
    return {}


@app.get("/api/patients")
def patients(user=Depends(staff), db: Session = Depends(get_db)):
    rows = db.scalars(select(Lead).where(Lead.org_id == user.org_id).order_by(Lead.created_at.desc()))
    return [{"id": str(p.id), "name": p.full_name, "phone": p.phone} for p in rows]


@app.post("/api/demo/seed")
def seed_demo(user=Depends(staff), db: Session = Depends(get_db)):
    """Idempotently add three synthetic conversations only to an empty staff workspace."""
    selected = [s for s in SCENARIOS if s["id"] in {"priya", "rahul", "meera"}]
    created = []
    for scenario in selected:
        demo_email = f"demo-{scenario['id']}@example.com"
        if db.scalar(select(Lead.id).where(Lead.org_id == user.org_id, Lead.email == demo_email)):
            continue
        lead = Lead(
            org_id=user.org_id,
            full_name=scenario["name"],
            email=demo_email,
            source="demo",
            status="new",
            profile={"demo": True},
        )
        db.add(lead)
        db.flush()
        thread = Thread(lead_id=lead.id, channel="whatsapp")
        db.add(thread)
        db.flush()
        for stamp, direction, message_text in scenario["messages"]:
            db.add(Message(
                thread_id=thread.id,
                lead_id=lead.id,
                direction=direction,
                body=message_text,
                sent_at=when(stamp),
            ))
        created.append(lead)
    if not created:
        return {"seeded": 0, "extracted": 0, "pending": 0, "message": "Demo patients are already present; no duplicate records were created."}
    db.commit()

    extracted = 0
    pending = 0
    for lead in created:
        try:
            extracted += len(extract_pending(db, lead))
        except (LLMUnavailable, ValueError):
            db.rollback()
            pending += 1

    return {
        "seeded": len(created),
        "extracted": extracted,
        "pending": pending,
        "message": "Synthetic demo conversations are ready. Facts are generated from those conversations.",
    }


@app.post("/api/patients/{pid}/extract")
def extract_patient_facts(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    try:
        facts = extract_pending(db, lead)
    except (LLMUnavailable, ValueError) as exc:
        raise HTTPException(503, "Conversation is saved, but AI extraction is unavailable. Please retry.") from exc
    log(db, user.email, "patient_facts_extracted", lead.id)
    return {"extracted": len(facts)}


@app.post("/api/patients")
def add_patient(body: Patient, user=Depends(staff), db: Session = Depends(get_db)):
    if not body.consent:
        raise HTTPException(400, "Record the patient's consent first")
    lead = Lead(org_id=user.org_id, full_name=body.name, phone=body.phone, source="manual")
    db.add(lead)
    db.flush()
    log(db, user.email, "patient_added_with_consent", lead.id)
    return {"id": str(lead.id)}


@app.get("/api/patients/{pid}")
def record(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    log(db, user.email, "record_viewed", lead.id)
    notes = db.scalars(select(Message).where(Message.lead_id == lead.id).order_by(Message.sent_at))
    facts = db.scalars(select(Memory).where(Memory.scope_id == lead.id).order_by(Memory.status, Memory.created_at.desc()))
    return {"name": lead.full_name, "phone": lead.phone,
            "notes": [{"text": n.body, "direction": n.direction, "at": n.sent_at, "pending": n.extracted_at is None} for n in notes],
            "facts": [{"id": str(f.id), "text": f.content, "status": f.status} for f in facts]}


@app.post("/api/patients/{pid}/notes")
def add_note(body: Text, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    thread = db.scalar(select(Thread).where(Thread.lead_id == lead.id))
    if not thread:
        thread = Thread(lead_id=lead.id, channel="whatsapp")
        db.add(thread)
        db.flush()
    db.add(Message(thread_id=thread.id, lead_id=lead.id, direction=body.direction, body=body.text, sent_at=datetime.now(timezone.utc)))
    log(db, user.email, "note_added", lead.id)
    try:
        extract_pending(db, lead)
    except (LLMUnavailable, ValueError):
        raise HTTPException(503, "Note saved, but the AI is busy. It will be processed with your next note.")
    return {}


@app.post("/api/patients/{pid}/facts/{fid}/reject")
def reject(fid: uuid.UUID, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    db.execute(update(Memory).where(Memory.id == fid, Memory.scope_id == lead.id).values(status="rejected"))
    log(db, user.email, f"fact_rejected:{fid}", lead.id)
    return {}


@app.post("/api/patients/{pid}/ask")
def ask(body: Text, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    log(db, user.email, "assistant_asked", lead.id)
    try:
        hits = hybrid_search(db, lead, body.text, k=6)
        facts = "\n".join(f"- {h.memory.content}" for h in hits)
        result = generate_full(f"Recorded facts:\n{facts}\n\nStaff question: {body.text}", purpose="answer",
                               system="Answer briefly using only the recorded facts. If they do not say, say so. Never give medical advice.")
    except LLMUnavailable:
        raise HTTPException(503, "The AI is busy. Try again in a minute.")
    return {"answer": result.text, "sources": [h.memory.content for h in hits]}


@app.delete("/api/patients/{pid}")
def erase(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    ids = db.scalars(select(Memory.id).where(Memory.scope_id == lead.id)).all()
    db.execute(delete(MemoryEvent).where(MemoryEvent.memory_id.in_(ids)))
    db.execute(update(Memory).where(Memory.id.in_(ids)).values(superseded_by=None))
    db.execute(delete(Memory).where(Memory.id.in_(ids)))
    db.execute(delete(Lead).where(Lead.id == lead.id))
    log(db, user.email, "patient_erased", lead.id)
    return {}
)


def sign(value: str) -> str:
    return hmac.new(SECRET, value.encode(), "sha256").hexdigest()


def log(db, email, action, lead_id=None):
    db.execute(audit.insert().values(email=email, action=action, lead_id=lead_id))
    db.commit()


def staff(request: Request, db: Session = Depends(get_db)):
    uid, _, rest = request.cookies.get("cm", "").partition(".")
    expires, _, signature = rest.partition(".")
    if not hmac.compare_digest(signature.encode(), sign(f"{uid}.{expires}").encode()) or int(expires) < time.time():
        raise HTTPException(401, "Please sign in")
    user = db.execute(select(logins).where(logins.c.id == uuid.UUID(uid))).first()
    if not user:
        raise HTTPException(401, "Please sign in")
    return user


def patient(pid: uuid.UUID, user=Depends(staff), db: Session = Depends(get_db)) -> Lead:
    lead = db.get(Lead, pid)
    if not lead or lead.org_id != user.org_id:
        raise HTTPException(404, "Patient not found")
    return lead


@app.get("/")
def page():
    return FileResponse(ROOT / "web" / "index.html")


@app.post("/api/login")
def login(body: Login, response: Response, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    since = datetime.now(timezone.utc) - timedelta(minutes=15)
    failed = db.scalar(select(func.count()).select_from(audit).where(
        audit.c.email == email, audit.c.action == "login_failed", audit.c.at > since))
    if failed >= 5:
        raise HTTPException(429, "Too many attempts. Wait 15 minutes.")
    user = db.execute(select(logins).where(logins.c.email == email)).first()
    salt, digest = user.password_hash.split(":") if user else ("00" * 16, "")
    given = hashlib.scrypt(body.password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()
    if not hmac.compare_digest(given, digest):
        log(db, email, "login_failed")
        raise HTTPException(401, "Wrong email or password")
    value = f"{user.id}.{int(time.time()) + 8 * 3600}"
    response.set_cookie("cm", f"{value}.{sign(value)}", httponly=True, secure=True, samesite="strict", max_age=8 * 3600)
    log(db, email, "login")
    return {}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("cm")
    return {}


@app.get("/api/patients")
def patients(user=Depends(staff), db: Session = Depends(get_db)):
    rows = db.scalars(select(Lead).where(Lead.org_id == user.org_id).order_by(Lead.created_at.desc()))
    return [{"id": str(p.id), "name": p.full_name, "phone": p.phone} for p in rows]


@app.post("/api/demo/seed")
def seed_demo(user=Depends(staff), db: Session = Depends(get_db)):
    """Idempotently add three synthetic conversations only to an empty staff workspace."""
    existing = db.scalar(select(func.count()).select_from(Lead).where(Lead.org_id == user.org_id))
    if existing:
        return {"seeded": 0, "reason": "workspace_not_empty", "message": "Existing patient records were left untouched."}

    selected = [s for s in SCENARIOS if s["id"] in {"priya", "rahul", "meera"}]
    created = []
    for scenario in selected:
        lead = Lead(
            org_id=user.org_id,
            full_name=scenario["name"],
            email=f"demo-{scenario['id']}@example.com",
            source="demo",
            status="new",
            profile={"demo": True},
        )
        db.add(lead)
        db.flush()
        thread = Thread(lead_id=lead.id, channel="whatsapp")
        db.add(thread)
        db.flush()
        for stamp, direction, message_text in scenario["messages"]:
            db.add(Message(
                thread_id=thread.id,
                lead_id=lead.id,
                direction=direction,
                body=message_text,
                sent_at=when(stamp),
            ))
        created.append(lead)
    db.commit()

    extracted = 0
    pending = 0
    for lead in created:
        try:
            extracted += len(extract_pending(db, lead))
        except (LLMUnavailable, ValueError):
            db.rollback()
            pending += 1

    return {
        "seeded": len(created),
        "extracted": extracted,
        "pending": pending,
        "message": "Synthetic demo conversations are ready. Facts are generated from those conversations.",
    }


@app.post("/api/patients/{pid}/extract")
def extract_patient_facts(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    try:
        facts = extract_pending(db, lead)
    except (LLMUnavailable, ValueError) as exc:
        raise HTTPException(503, "Conversation is saved, but AI extraction is unavailable. Please retry.") from exc
    log(db, user.email, "patient_facts_extracted", lead.id)
    return {"extracted": len(facts)}


@app.post("/api/patients")
def add_patient(body: Patient, user=Depends(staff), db: Session = Depends(get_db)):
    if not body.consent:
        raise HTTPException(400, "Record the patient's consent first")
    lead = Lead(org_id=user.org_id, full_name=body.name, phone=body.phone, source="manual")
    db.add(lead)
    db.flush()
    log(db, user.email, "patient_added_with_consent", lead.id)
    return {"id": str(lead.id)}


@app.get("/api/patients/{pid}")
def record(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    log(db, user.email, "record_viewed", lead.id)
    notes = db.scalars(select(Message).where(Message.lead_id == lead.id).order_by(Message.sent_at))
    facts = db.scalars(select(Memory).where(Memory.scope_id == lead.id).order_by(Memory.status, Memory.created_at.desc()))
    return {"name": lead.full_name, "phone": lead.phone,
            "notes": [{"text": n.body, "at": n.sent_at, "pending": n.extracted_at is None} for n in notes],
            "facts": [{"id": str(f.id), "text": f.content, "status": f.status} for f in facts]}


@app.post("/api/patients/{pid}/notes")
def add_note(body: Text, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    thread = db.scalar(select(Thread).where(Thread.lead_id == lead.id))
    if not thread:
        thread = Thread(lead_id=lead.id, channel="whatsapp")
        db.add(thread)
        db.flush()
    db.add(Message(thread_id=thread.id, lead_id=lead.id, direction="in", body=body.text, sent_at=datetime.now(timezone.utc)))
    log(db, user.email, "note_added", lead.id)
    try:
        extract_pending(db, lead)
    except (LLMUnavailable, ValueError):
        raise HTTPException(503, "Note saved, but the AI is busy. It will be processed with your next note.")
    return {}


@app.post("/api/patients/{pid}/facts/{fid}/reject")
def reject(fid: uuid.UUID, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    db.execute(update(Memory).where(Memory.id == fid, Memory.scope_id == lead.id).values(status="rejected"))
    log(db, user.email, f"fact_rejected:{fid}", lead.id)
    return {}


@app.post("/api/patients/{pid}/ask")
def ask(body: Text, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    log(db, user.email, "assistant_asked", lead.id)
    try:
        hits = hybrid_search(db, lead, body.text, k=6)
        facts = "\n".join(f"- {h.memory.content}" for h in hits)
        result = generate_full(f"Recorded facts:\n{facts}\n\nStaff question: {body.text}", purpose="answer",
                               system="Answer briefly using only the recorded facts. If they do not say, say so. Never give medical advice.")
    except LLMUnavailable:
        raise HTTPException(503, "The AI is busy. Try again in a minute.")
    return {"answer": result.text, "sources": [h.memory.content for h in hits]}


@app.delete("/api/patients/{pid}")
def erase(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    ids = db.scalars(select(Memory.id).where(Memory.scope_id == lead.id)).all()
    db.execute(delete(MemoryEvent).where(MemoryEvent.memory_id.in_(ids)))
    db.execute(update(Memory).where(Memory.id.in_(ids)).values(superseded_by=None))
    db.execute(delete(Memory).where(Memory.id.in_(ids)))
    db.execute(delete(Lead).where(Lead.id == lead.id))
    log(db, user.email, "patient_erased", lead.id)
    return {}
)


def sign(value: str) -> str:
    return hmac.new(SECRET, value.encode(), "sha256").hexdigest()


def log(db, email, action, lead_id=None):
    db.execute(audit.insert().values(email=email, action=action, lead_id=lead_id))
    db.commit()


def staff(request: Request, db: Session = Depends(get_db)):
    uid, _, rest = request.cookies.get("cm", "").partition(".")
    expires, _, signature = rest.partition(".")
    if not hmac.compare_digest(signature.encode(), sign(f"{uid}.{expires}").encode()) or int(expires) < time.time():
        raise HTTPException(401, "Please sign in")
    user = db.execute(select(logins).where(logins.c.id == uuid.UUID(uid))).first()
    if not user:
        raise HTTPException(401, "Please sign in")
    return user


def patient(pid: uuid.UUID, user=Depends(staff), db: Session = Depends(get_db)) -> Lead:
    lead = db.get(Lead, pid)
    if not lead or lead.org_id != user.org_id:
        raise HTTPException(404, "Patient not found")
    return lead


@app.get("/")
def page():
    return FileResponse(ROOT / "web" / "index.html")


@app.post("/api/login")
def login(body: Login, response: Response, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    since = datetime.now(timezone.utc) - timedelta(minutes=15)
    failed = db.scalar(select(func.count()).select_from(audit).where(
        audit.c.email == email, audit.c.action == "login_failed", audit.c.at > since))
    if failed >= 5:
        raise HTTPException(429, "Too many attempts. Wait 15 minutes.")
    user = db.execute(select(logins).where(logins.c.email == email)).first()
    salt, digest = user.password_hash.split(":") if user else ("00" * 16, "")
    given = hashlib.scrypt(body.password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()
    if not hmac.compare_digest(given, digest):
        log(db, email, "login_failed")
        raise HTTPException(401, "Wrong email or password")
    value = f"{user.id}.{int(time.time()) + 8 * 3600}"
    response.set_cookie("cm", f"{value}.{sign(value)}", httponly=True, secure=True, samesite="strict", max_age=8 * 3600)
    log(db, email, "login")
    return {}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("cm")
    return {}


@app.get("/api/patients")
def patients(user=Depends(staff), db: Session = Depends(get_db)):
    rows = db.scalars(select(Lead).where(Lead.org_id == user.org_id).order_by(Lead.created_at.desc()))
    return [{"id": str(p.id), "name": p.full_name, "phone": p.phone} for p in rows]


@app.post("/api/demo/seed")
def seed_demo(user=Depends(staff), db: Session = Depends(get_db)):
    """Idempotently add three synthetic conversations only to an empty staff workspace."""
    selected = [s for s in SCENARIOS if s["id"] in {"priya", "rahul", "meera"}]
    created = []
    for scenario in selected:
        demo_email = f"demo-{scenario['id']}@example.com"
        if db.scalar(select(Lead.id).where(Lead.org_id == user.org_id, Lead.email == demo_email)):
            continue
        lead = Lead(
            org_id=user.org_id,
            full_name=scenario["name"],
            email=demo_email,
            source="demo",
            status="new",
            profile={"demo": True},
        )
        db.add(lead)
        db.flush()
        thread = Thread(lead_id=lead.id, channel="whatsapp")
        db.add(thread)
        db.flush()
        for stamp, direction, message_text in scenario["messages"]:
            db.add(Message(
                thread_id=thread.id,
                lead_id=lead.id,
                direction=direction,
                body=message_text,
                sent_at=when(stamp),
            ))
        created.append(lead)
    if not created:
        return {"seeded": 0, "extracted": 0, "pending": 0, "message": "Demo patients are already present; no duplicate records were created."}
    db.commit()

    extracted = 0
    pending = 0
    for lead in created:
        try:
            extracted += len(extract_pending(db, lead))
        except (LLMUnavailable, ValueError):
            db.rollback()
            pending += 1

    return {
        "seeded": len(created),
        "extracted": extracted,
        "pending": pending,
        "message": "Synthetic demo conversations are ready. Facts are generated from those conversations.",
    }


@app.post("/api/patients/{pid}/extract")
def extract_patient_facts(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    try:
        facts = extract_pending(db, lead)
    except (LLMUnavailable, ValueError) as exc:
        raise HTTPException(503, "Conversation is saved, but AI extraction is unavailable. Please retry.") from exc
    log(db, user.email, "patient_facts_extracted", lead.id)
    return {"extracted": len(facts)}


@app.post("/api/patients")
def add_patient(body: Patient, user=Depends(staff), db: Session = Depends(get_db)):
    if not body.consent:
        raise HTTPException(400, "Record the patient's consent first")
    lead = Lead(org_id=user.org_id, full_name=body.name, phone=body.phone, source="manual")
    db.add(lead)
    db.flush()
    log(db, user.email, "patient_added_with_consent", lead.id)
    return {"id": str(lead.id)}


@app.get("/api/patients/{pid}")
def record(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    log(db, user.email, "record_viewed", lead.id)
    notes = db.scalars(select(Message).where(Message.lead_id == lead.id).order_by(Message.sent_at))
    facts = db.scalars(select(Memory).where(Memory.scope_id == lead.id).order_by(Memory.status, Memory.created_at.desc()))
    return {"name": lead.full_name, "phone": lead.phone,
            "notes": [{"text": n.body, "direction": n.direction, "at": n.sent_at, "pending": n.extracted_at is None} for n in notes],
            "facts": [{"id": str(f.id), "text": f.content, "status": f.status} for f in facts]}


@app.post("/api/patients/{pid}/notes")
def add_note(body: Text, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    thread = db.scalar(select(Thread).where(Thread.lead_id == lead.id))
    if not thread:
        thread = Thread(lead_id=lead.id, channel="whatsapp")
        db.add(thread)
        db.flush()
    db.add(Message(thread_id=thread.id, lead_id=lead.id, direction=body.direction, body=body.text, sent_at=datetime.now(timezone.utc)))
    log(db, user.email, "note_added", lead.id)
    try:
        extract_pending(db, lead)
    except (LLMUnavailable, ValueError):
        raise HTTPException(503, "Note saved, but the AI is busy. It will be processed with your next note.")
    return {}


@app.post("/api/patients/{pid}/facts/{fid}/reject")
def reject(fid: uuid.UUID, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    db.execute(update(Memory).where(Memory.id == fid, Memory.scope_id == lead.id).values(status="rejected"))
    log(db, user.email, f"fact_rejected:{fid}", lead.id)
    return {}


@app.post("/api/patients/{pid}/ask")
def ask(body: Text, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    log(db, user.email, "assistant_asked", lead.id)
    try:
        hits = hybrid_search(db, lead, body.text, k=6)
        facts = "\n".join(f"- {h.memory.content}" for h in hits)
        result = generate_full(f"Recorded facts:\n{facts}\n\nStaff question: {body.text}", purpose="answer",
                               system="Answer briefly using only the recorded facts. If they do not say, say so. Never give medical advice.")
    except LLMUnavailable:
        raise HTTPException(503, "The AI is busy. Try again in a minute.")
    return {"answer": result.text, "sources": [h.memory.content for h in hits]}


@app.delete("/api/patients/{pid}")
def erase(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    ids = db.scalars(select(Memory.id).where(Memory.scope_id == lead.id)).all()
    db.execute(delete(MemoryEvent).where(MemoryEvent.memory_id.in_(ids)))
    db.execute(update(Memory).where(Memory.id.in_(ids)).values(superseded_by=None))
    db.execute(delete(Memory).where(Memory.id.in_(ids)))
    db.execute(delete(Lead).where(Lead.id == lead.id))
    log(db, user.email, "patient_erased", lead.id)
    return {}
)


def sign(value: str) -> str:
    return hmac.new(SECRET, value.encode(), "sha256").hexdigest()


def log(db, email, action, lead_id=None):
    db.execute(audit.insert().values(email=email, action=action, lead_id=lead_id))
    db.commit()


def staff(request: Request, db: Session = Depends(get_db)):
    uid, _, rest = request.cookies.get("cm", "").partition(".")
    expires, _, signature = rest.partition(".")
    if not hmac.compare_digest(signature.encode(), sign(f"{uid}.{expires}").encode()) or int(expires) < time.time():
        raise HTTPException(401, "Please sign in")
    user = db.execute(select(logins).where(logins.c.id == uuid.UUID(uid))).first()
    if not user:
        raise HTTPException(401, "Please sign in")
    return user


def patient(pid: uuid.UUID, user=Depends(staff), db: Session = Depends(get_db)) -> Lead:
    lead = db.get(Lead, pid)
    if not lead or lead.org_id != user.org_id:
        raise HTTPException(404, "Patient not found")
    return lead


@app.get("/")
def page():
    return FileResponse(ROOT / "web" / "index.html")


@app.post("/api/login")
def login(body: Login, response: Response, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    since = datetime.now(timezone.utc) - timedelta(minutes=15)
    failed = db.scalar(select(func.count()).select_from(audit).where(
        audit.c.email == email, audit.c.action == "login_failed", audit.c.at > since))
    if failed >= 5:
        raise HTTPException(429, "Too many attempts. Wait 15 minutes.")
    user = db.execute(select(logins).where(logins.c.email == email)).first()
    salt, digest = user.password_hash.split(":") if user else ("00" * 16, "")
    given = hashlib.scrypt(body.password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()
    if not hmac.compare_digest(given, digest):
        log(db, email, "login_failed")
        raise HTTPException(401, "Wrong email or password")
    value = f"{user.id}.{int(time.time()) + 8 * 3600}"
    response.set_cookie("cm", f"{value}.{sign(value)}", httponly=True, secure=True, samesite="strict", max_age=8 * 3600)
    log(db, email, "login")
    return {}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("cm")
    return {}


@app.get("/api/patients")
def patients(user=Depends(staff), db: Session = Depends(get_db)):
    rows = db.scalars(select(Lead).where(Lead.org_id == user.org_id).order_by(Lead.created_at.desc()))
    return [{"id": str(p.id), "name": p.full_name, "phone": p.phone} for p in rows]


@app.post("/api/demo/seed")
def seed_demo(user=Depends(staff), db: Session = Depends(get_db)):
    """Idempotently add three synthetic conversations only to an empty staff workspace."""
    existing = db.scalar(select(func.count()).select_from(Lead).where(Lead.org_id == user.org_id))
    if existing:
        return {"seeded": 0, "reason": "workspace_not_empty", "message": "Existing patient records were left untouched."}

    selected = [s for s in SCENARIOS if s["id"] in {"priya", "rahul", "meera"}]
    created = []
    for scenario in selected:
        lead = Lead(
            org_id=user.org_id,
            full_name=scenario["name"],
            email=f"demo-{scenario['id']}@example.com",
            source="demo",
            status="new",
            profile={"demo": True},
        )
        db.add(lead)
        db.flush()
        thread = Thread(lead_id=lead.id, channel="whatsapp")
        db.add(thread)
        db.flush()
        for stamp, direction, message_text in scenario["messages"]:
            db.add(Message(
                thread_id=thread.id,
                lead_id=lead.id,
                direction=direction,
                body=message_text,
                sent_at=when(stamp),
            ))
        created.append(lead)
    db.commit()

    extracted = 0
    pending = 0
    for lead in created:
        try:
            extracted += len(extract_pending(db, lead))
        except (LLMUnavailable, ValueError):
            db.rollback()
            pending += 1

    return {
        "seeded": len(created),
        "extracted": extracted,
        "pending": pending,
        "message": "Synthetic demo conversations are ready. Facts are generated from those conversations.",
    }


@app.post("/api/patients/{pid}/extract")
def extract_patient_facts(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    try:
        facts = extract_pending(db, lead)
    except (LLMUnavailable, ValueError) as exc:
        raise HTTPException(503, "Conversation is saved, but AI extraction is unavailable. Please retry.") from exc
    log(db, user.email, "patient_facts_extracted", lead.id)
    return {"extracted": len(facts)}


@app.post("/api/patients")
def add_patient(body: Patient, user=Depends(staff), db: Session = Depends(get_db)):
    if not body.consent:
        raise HTTPException(400, "Record the patient's consent first")
    lead = Lead(org_id=user.org_id, full_name=body.name, phone=body.phone, source="manual")
    db.add(lead)
    db.flush()
    log(db, user.email, "patient_added_with_consent", lead.id)
    return {"id": str(lead.id)}


@app.get("/api/patients/{pid}")
def record(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    log(db, user.email, "record_viewed", lead.id)
    notes = db.scalars(select(Message).where(Message.lead_id == lead.id).order_by(Message.sent_at))
    facts = db.scalars(select(Memory).where(Memory.scope_id == lead.id).order_by(Memory.status, Memory.created_at.desc()))
    return {"name": lead.full_name, "phone": lead.phone,
            "notes": [{"text": n.body, "at": n.sent_at, "pending": n.extracted_at is None} for n in notes],
            "facts": [{"id": str(f.id), "text": f.content, "status": f.status} for f in facts]}


@app.post("/api/patients/{pid}/notes")
def add_note(body: Text, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    thread = db.scalar(select(Thread).where(Thread.lead_id == lead.id))
    if not thread:
        thread = Thread(lead_id=lead.id, channel="whatsapp")
        db.add(thread)
        db.flush()
    db.add(Message(thread_id=thread.id, lead_id=lead.id, direction="in", body=body.text, sent_at=datetime.now(timezone.utc)))
    log(db, user.email, "note_added", lead.id)
    try:
        extract_pending(db, lead)
    except (LLMUnavailable, ValueError):
        raise HTTPException(503, "Note saved, but the AI is busy. It will be processed with your next note.")
    return {}


@app.post("/api/patients/{pid}/facts/{fid}/reject")
def reject(fid: uuid.UUID, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    db.execute(update(Memory).where(Memory.id == fid, Memory.scope_id == lead.id).values(status="rejected"))
    log(db, user.email, f"fact_rejected:{fid}", lead.id)
    return {}


@app.post("/api/patients/{pid}/ask")
def ask(body: Text, lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    log(db, user.email, "assistant_asked", lead.id)
    try:
        hits = hybrid_search(db, lead, body.text, k=6)
        facts = "\n".join(f"- {h.memory.content}" for h in hits)
        result = generate_full(f"Recorded facts:\n{facts}\n\nStaff question: {body.text}", purpose="answer",
                               system="Answer briefly using only the recorded facts. If they do not say, say so. Never give medical advice.")
    except LLMUnavailable:
        raise HTTPException(503, "The AI is busy. Try again in a minute.")
    return {"answer": result.text, "sources": [h.memory.content for h in hits]}


@app.delete("/api/patients/{pid}")
def erase(lead: Lead = Depends(patient), user=Depends(staff), db: Session = Depends(get_db)):
    ids = db.scalars(select(Memory.id).where(Memory.scope_id == lead.id)).all()
    db.execute(delete(MemoryEvent).where(MemoryEvent.memory_id.in_(ids)))
    db.execute(update(Memory).where(Memory.id.in_(ids)).values(superseded_by=None))
    db.execute(delete(Memory).where(Memory.id.in_(ids)))
    db.execute(delete(Lead).where(Lead.id == lead.id))
    log(db, user.email, "patient_erased", lead.id)
    return {}
