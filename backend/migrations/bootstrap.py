from sqlalchemy import inspect, text

from src.config.database import Base, engine
from src.models import account, audit, correction, dataset, review, run  # noqa: F401

# 早于更正工作流的数据库需要补齐列；全新建库由 create_all 直接生成。
_ADDED_COLUMNS = {
    'analysis_runs': {
        'parent_run_id': 'INTEGER NULL',
        'correction_signature': 'VARCHAR(64) NULL',
        'suspended_features': 'JSON NULL',
        'stale': 'BOOLEAN DEFAULT 0 NOT NULL',
    },
    'reviews': {
        'reviewer_id': 'INTEGER NULL',
        'source': "VARCHAR(24) DEFAULT 'manual' NOT NULL",
    },
}


def _ensure_columns():
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table, columns in _ADDED_COLUMNS.items():
            if table not in existing_tables:
                continue
            present = {column['name'] for column in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name not in present:
                    connection.execute(text(f'ALTER TABLE {table} ADD COLUMN {name} {ddl}'))


def bootstrap():
    Base.metadata.create_all(engine)
    _ensure_columns()
