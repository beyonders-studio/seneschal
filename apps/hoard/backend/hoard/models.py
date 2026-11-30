"""Every table Hoard's database holds, for Alembic to compare against."""

from sqlmodel import SQLModel

from hoard import records
from seneschal_core.auth import HandoffRedemption
from seneschal_core.jobs import Job
from seneschal_core.organizations import Organization
from seneschal_core.parts import BackupPart
from seneschal_core.search import SearchEntry

metadata = SQLModel.metadata

__all__ = [
    "BackupPart",
    "HandoffRedemption",
    "Job",
    "Organization",
    "SearchEntry",
    "metadata",
    "records",
]
