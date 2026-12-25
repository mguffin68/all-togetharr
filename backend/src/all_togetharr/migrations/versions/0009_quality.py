"""Add quality_definitions and quality_profiles tables.

Revision ID: 0009_quality
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_quality"
down_revision: str | None = "0008_root_folders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_QUALITY_SEED = [
    {"name": "SDTV", "rank": 0, "min_mb_per_min": 2, "max_mb_per_min": 100},
    {"name": "DVD", "rank": 1, "min_mb_per_min": 2, "max_mb_per_min": 100},
    {"name": "WEBDL-480p", "rank": 2, "min_mb_per_min": 2, "max_mb_per_min": 100},
    {"name": "WEBRip-480p", "rank": 3, "min_mb_per_min": 2, "max_mb_per_min": 100},
    {"name": "Bluray-480p", "rank": 4, "min_mb_per_min": 2, "max_mb_per_min": 100},
    {"name": "HDTV-720p", "rank": 5, "min_mb_per_min": 3, "max_mb_per_min": 130},
    {"name": "WEBDL-720p", "rank": 6, "min_mb_per_min": 3, "max_mb_per_min": 130},
    {"name": "WEBRip-720p", "rank": 7, "min_mb_per_min": 3, "max_mb_per_min": 130},
    {"name": "Bluray-720p", "rank": 8, "min_mb_per_min": 4, "max_mb_per_min": 130},
    {"name": "HDTV-1080p", "rank": 9, "min_mb_per_min": 4, "max_mb_per_min": 155},
    {"name": "WEBDL-1080p", "rank": 10, "min_mb_per_min": 4, "max_mb_per_min": 155},
    {"name": "WEBRip-1080p", "rank": 11, "min_mb_per_min": 4, "max_mb_per_min": 155},
    {"name": "Bluray-1080p", "rank": 12, "min_mb_per_min": 4, "max_mb_per_min": 155},
    {"name": "Remux-1080p", "rank": 13, "min_mb_per_min": 15, "max_mb_per_min": None},
    {"name": "HDTV-2160p", "rank": 14, "min_mb_per_min": 15, "max_mb_per_min": 350},
    {"name": "WEBDL-2160p", "rank": 15, "min_mb_per_min": 15, "max_mb_per_min": 350},
    {"name": "WEBRip-2160p", "rank": 16, "min_mb_per_min": 15, "max_mb_per_min": 350},
    {"name": "Bluray-2160p", "rank": 17, "min_mb_per_min": 15, "max_mb_per_min": 350},
    {"name": "Remux-2160p", "rank": 18, "min_mb_per_min": 35, "max_mb_per_min": None},
]

_DEFAULT_PROFILE = {
    "name": "HD-1080p",
    "qualities": [
        "Bluray-1080p",
        "WEBDL-1080p",
        "WEBRip-1080p",
        "HDTV-1080p",
        "Bluray-720p",
        "WEBDL-720p",
        "WEBRip-720p",
        "HDTV-720p",
    ],
    "cutoff": "Bluray-1080p",
    "is_default": True,
}


def upgrade() -> None:
    op.create_table(
        "quality_definitions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("min_mb_per_min", sa.Float(), nullable=False),
        sa.Column("max_mb_per_min", sa.Float(), nullable=True),
        sa.CheckConstraint("rank >= 0", name="ck_quality_definitions_rank"),
        sa.UniqueConstraint("name", name="uq_quality_definitions_name"),
        sa.UniqueConstraint("rank", name="uq_quality_definitions_rank"),
    )

    op.create_table(
        "quality_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("qualities", sa.JSON(), nullable=False),
        sa.Column("cutoff", sa.String(length=50), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("name", name="uq_quality_profiles_name"),
    )

    op.bulk_insert(
        sa.Table(
            "quality_definitions",
            sa.MetaData(),
            sa.Column("id", sa.Integer()),
            sa.Column("name", sa.String(length=50)),
            sa.Column("rank", sa.Integer()),
            sa.Column("min_mb_per_min", sa.Float()),
            sa.Column("max_mb_per_min", sa.Float()),
        ),
        _QUALITY_SEED,
    )
    op.bulk_insert(
        sa.Table(
            "quality_profiles",
            sa.MetaData(),
            sa.Column("id", sa.Integer()),
            sa.Column("name", sa.String(length=100)),
            sa.Column("qualities", sa.JSON()),
            sa.Column("cutoff", sa.String(length=50)),
            sa.Column("is_default", sa.Boolean()),
        ),
        [_DEFAULT_PROFILE],
    )


def downgrade() -> None:
    op.drop_table("quality_profiles")
    op.drop_table("quality_definitions")
