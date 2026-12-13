from sqlalchemy import Column, DateTime, Integer, MetaData, String, Table, Uuid, func

meta = MetaData()
logins = Table("staff_logins", meta, Column("id", Uuid, primary_key=True), Column("org_id", Uuid, nullable=False),
               Column("email", String, unique=True, nullable=False), Column("password_hash", String, nullable=False))
audit = Table("audit_log", meta, Column("id", Integer, primary_key=True), Column("at", DateTime(timezone=True), server_default=func.now()),
              Column("email", String, nullable=False), Column("action", String, nullable=False), Column("lead_id", Uuid))
