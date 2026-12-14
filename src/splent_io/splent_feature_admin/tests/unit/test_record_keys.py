"""How the generic screens name a record in a URL, whatever its key.

The list linked every row by record.id, so a model keyed otherwise (a
booking's session, keyed by its booking; a cached model, by machine and
name) answered 500 as soon as it had a row.
"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import DeclarativeBase, mapped_column

from splent_io.splent_feature_admin.services import AdminService


class _Base(DeclarativeBase):
    pass


class ById(_Base):
    __tablename__ = "by_id"
    id = mapped_column(Integer, primary_key=True)


class ByBooking(_Base):
    __tablename__ = "by_booking"
    reservation_id = mapped_column(Integer, primary_key=True)


class ByMachineAndName(_Base):
    __tablename__ = "by_machine_and_name"
    node = mapped_column(Integer, primary_key=True)
    name = mapped_column(String(200), primary_key=True)
    first = mapped_column(Boolean, primary_key=True)


class ByTime(_Base):
    __tablename__ = "by_time"
    at = mapped_column(DateTime, primary_key=True)


def test_an_integer_key_keeps_its_plain_url():
    assert AdminService.url_args(ById(id=7)) == {"id": 7}
    assert AdminService.url_args(ByBooking(reservation_id=36)) == {"id": 36}


def test_any_other_key_travels_encoded_and_comes_back_in_its_types():
    record = ByMachineAndName(node=1, name="org/Model-GGUF:Q4_K_M", first=True)
    args = AdminService.url_args(record)
    assert set(args) == {"key"}
    # Nothing in it a URL segment would split or need to escape.
    assert all(c.isalnum() or c in "-_" for c in args["key"])
    assert AdminService.parse_key(ByMachineAndName, args["key"]) == (
        1,
        "org/Model-GGUF:Q4_K_M",
        True,
    )


def test_a_time_key_comes_back_as_a_time():
    at = datetime(2026, 12, 6, 8, 26)
    args = AdminService.url_args(ByTime(at=at))
    assert AdminService.parse_key(ByTime, args["key"]) == at


def test_a_key_that_names_nothing_is_none():
    good = AdminService.url_args(ByMachineAndName(node=1, name="a", first=False))
    assert AdminService.parse_key(ByMachineAndName, "not base64!") is None
    # Values for another model: too few, or of the wrong kinds.
    assert AdminService.parse_key(ById, good["key"]) is None
    wrong = AdminService.url_args(ByMachineAndName(node=1, name="a", first=False))
    assert AdminService.parse_key(ByTime, wrong["key"]) is None
