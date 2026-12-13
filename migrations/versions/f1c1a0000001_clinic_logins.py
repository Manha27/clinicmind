"""staff logins and audit log"""
from alembic import op
from app.clinic_tables import meta

revision = "f1c1a0000001"
down_revision = "c19e74ac8eaa"
branch_labels = depends_on = None


def upgrade():
    meta.create_all(op.get_bind())


def downgrade():
    meta.drop_all(op.get_bind())
