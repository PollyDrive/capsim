"""Allow posts written by the city (weather, laws, news) and merge the two heads

Revision ID: a1f0c17e0001
Revises: 0007_rename_human_time_to_action_timestamp, 9c3c4e6afa12
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = 'a1f0c17e0001'
down_revision: Union[str, Sequence[str], None] = (
    '0007_rename_human_time_to_action_timestamp',
    '9c3c4e6afa12',
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column('trends', 'originator_id', schema='capsim',
                    existing_type=postgresql.UUID(as_uuid=True), nullable=True)


def downgrade() -> None:
    # Не сработает, пока в таблице есть записи города: удалять их молча нельзя
    op.alter_column('trends', 'originator_id', schema='capsim',
                    existing_type=postgresql.UUID(as_uuid=True), nullable=False)
