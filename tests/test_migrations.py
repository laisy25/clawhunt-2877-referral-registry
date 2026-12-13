"""Alembic 迁移与 ORM 元数据一致性（在独立迁移库上跑 upgrade/downgrade）。

设置 REF_MIGRATION_DSN 时执行；未设置则跳过（本机 CI 与交付验收都带该变量）。
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from app.models import Base

ROOT = Path(__file__).resolve().parents[1]
MIG_DSN = os.environ.get("REF_MIGRATION_DSN", "").strip()

pytestmark = pytest.mark.skipif(not MIG_DSN, reason="未设置 REF_MIGRATION_DSN")


def _config() -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return config


@pytest.fixture(scope="module")
def migrated_engine():
    engine = create_engine(MIG_DSN, future=True)
    command.downgrade(_config(), "base")
    command.upgrade(_config(), "head")
    yield engine
    command.downgrade(_config(), "base")
    engine.dispose()


def test_migration_creates_all_orm_tables(migrated_engine):
    inspector = inspect(migrated_engine)
    tables = set(inspector.get_table_names())
    assert set(Base.metadata.tables).issubset(tables)


def test_migration_columns_match_models(migrated_engine):
    inspector = inspect(migrated_engine)
    for name, table in Base.metadata.tables.items():
        actual = {column["name"] for column in inspector.get_columns(name)}
        expected = {column.name for column in table.columns}
        assert actual == expected, f"{name} 列不一致：{expected ^ actual}"


def test_migration_indexes_match_models(migrated_engine):
    inspector = inspect(migrated_engine)
    for name, table in Base.metadata.tables.items():
        actual = {index["name"] for index in inspector.get_indexes(name)}
        expected = {index.name for index in table.indexes}
        assert expected.issubset(actual), f"{name} 缺索引：{expected - actual}"


def test_partial_unique_index_blocks_duplicate_phone(migrated_engine):
    from sqlalchemy.exc import IntegrityError

    def _insert(name: str) -> None:
        # 迁移库专用：直接一条 SQL 验证部分唯一索引，不走 ORM
        with migrated_engine.begin() as conn:
            conn.exec_driver_sql(
                "insert into ref_referrers (id, org_id, site_id, kind, status, display_name, phone, "
                "real_name_verified, accepted_rule_version, accepted_at) values "
                "(gen_random_uuid(), '6f3a1c62-0c37-4c0e-9d2b-0b7f0d9a1e11', "
                "'6f3a1c62-0c37-4c0e-9d2b-0b7f0d9a1e12', 'external', 'active', "
                f"'{name}', '13800009999', false, 1, now())"
            )

    _insert("虚构甲")
    with pytest.raises(IntegrityError):
        _insert("虚构乙")


def test_downgrade_removes_tables():
    engine = create_engine(MIG_DSN, future=True)
    try:
        command.downgrade(_config(), "base")
        remaining = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert remaining == set()
    finally:
        # 恢复现场：本模块其他用例共用同一个迁移库，且 pytest-randomly 会打乱顺序
        command.upgrade(_config(), "head")
        engine.dispose()
