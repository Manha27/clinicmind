"""Create a staff login: python -m scripts.add_staff you@clinic.com "Clinic name" """
import getpass, hashlib, os, sys, uuid
from sqlalchemy import select
from app.clinic_tables import logins
from app.db import SessionLocal
from app.models import Org

email, clinic = sys.argv[1].lower(), sys.argv[2]
password = getpass.getpass("Password (12+ characters): ")
assert len(password) >= 12, "Password too short"
salt = os.urandom(16)
digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
with SessionLocal() as db:
    org = db.scalar(select(Org).where(Org.name == clinic))
    if not org:
        org = Org(name=clinic)
        db.add(org)
        db.flush()
    db.execute(logins.insert().values(id=uuid.uuid4(), org_id=org.id, email=email, password_hash=f"{salt.hex()}:{digest.hex()}"))
    db.commit()
print("Created", email)
