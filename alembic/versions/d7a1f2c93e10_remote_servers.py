"""remote servers (ftp/sftp) and remote task fields

Revision ID: d7a1f2c93e10
Revises: c3e5a71d4b28
Create Date: 2026-11-30 01:10:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'd7a1f2c93e10'
down_revision = 'c3e5a71d4b28'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'remote_servers',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('protocol', sa.String(length=8), nullable=False),
        sa.Column('name', sa.String(length=64), nullable=False),
        sa.Column('host', sa.String(length=255), nullable=False),
        sa.Column('port', sa.Integer(), nullable=False),
        sa.Column('username', sa.String(length=128), nullable=False),
        sa.Column('credential', sa.Text(), nullable=False),
        sa.Column('base_path', sa.Text(), nullable=False),
        sa.Column('tls', sa.Boolean(), nullable=False),
        sa.Column('passive', sa.Boolean(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('last_error', sa.Text(), nullable=False),
        sa.Column('last_latency', sa.Integer(), nullable=False),
        sa.Column('checked_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'),
                  nullable=True),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'),
                  nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_remote_servers_protocol'), 'remote_servers', ['protocol'],
                    unique=False)

    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('remote_server_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('remote_path', sa.Text(), nullable=False,
                                      server_default=''))
        batch_op.create_index(batch_op.f('ix_tasks_remote_server_id'),
                              ['remote_server_id'], unique=False)

    # 模型里只有 Python 侧默认值；留着 server_default 会让
    # "模型和迁移是否一致"的检查一直报差异
    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.alter_column('remote_path', server_default=None)


def downgrade() -> None:
    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_tasks_remote_server_id'))
        batch_op.drop_column('remote_path')
        batch_op.drop_column('remote_server_id')

    op.drop_index(op.f('ix_remote_servers_protocol'), table_name='remote_servers')
    op.drop_table('remote_servers')
