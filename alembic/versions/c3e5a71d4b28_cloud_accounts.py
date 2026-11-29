"""cloud accounts and cloud task fields

Revision ID: c3e5a71d4b28
Revises: b9b9d9859f3c
Create Date: 2026-11-29 20:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'c3e5a71d4b28'
down_revision = 'b9b9d9859f3c'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'cloud_accounts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('provider', sa.String(length=16), nullable=False),
        sa.Column('name', sa.String(length=64), nullable=False),
        sa.Column('credential', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=32), nullable=False),
        sa.Column('checked_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'),
                  nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'),
                  nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_cloud_accounts_provider'), 'cloud_accounts', ['provider'],
                    unique=False)

    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('cloud_account_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('cloud_file_id', sa.Text(), nullable=False,
                                      server_default=''))
        batch_op.add_column(sa.Column('cloud_path', sa.Text(), nullable=False,
                                      server_default=''))
        batch_op.create_index(batch_op.f('ix_tasks_cloud_account_id'),
                              ['cloud_account_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_tasks_cloud_account_id'))
        batch_op.drop_column('cloud_path')
        batch_op.drop_column('cloud_file_id')
        batch_op.drop_column('cloud_account_id')

    op.drop_index(op.f('ix_cloud_accounts_provider'), table_name='cloud_accounts')
    op.drop_table('cloud_accounts')
