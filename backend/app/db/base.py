"""SQLAlchemy 声明式基类。

业务表模型按《数据库设计》在 ``app/models/`` 中定义并继承 ``Base``；
Alembic 通过 ``Base.metadata`` 比对迁移，不在骨架阶段提前建模。
"""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """所有 ORM 模型的公共基类。"""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)
