"""Turn moderators into ordinary users.

The value stays in the userrole type until step 5.12, because user-management-service still knows it.

Revision ID: a1c2e3f4a5b6
Revises: 90b1d2e3f4a5
"""

from typing import Sequence, Union

from alembic import op

revision: str = "a1c2e3f4a5b6"
down_revision: Union[str, None] = "90b1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE users SET role = 'USER' WHERE role = 'MODERATOR'")


def downgrade() -> None:
    """The former moderators are not known any more, and they must not get the rights back."""
