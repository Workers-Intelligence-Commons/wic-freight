from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="ReadFollowChangesBody")


@_attrs_define
class ReadFollowChangesBody:
    """
    Attributes:
        since_seq (int | Unset):  Default: 0.
        limit (int | Unset):  Default: 200.
    """

    since_seq: int | Unset = 0
    limit: int | Unset = 200

    def to_dict(self) -> dict[str, Any]:
        since_seq = self.since_seq

        limit = self.limit

        field_dict: dict[str, Any] = {}

        field_dict.update({})
        if since_seq is not UNSET:
            field_dict["since_seq"] = since_seq
        if limit is not UNSET:
            field_dict["limit"] = limit

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        since_seq = d.pop("since_seq", UNSET)

        limit = d.pop("limit", UNSET)

        read_follow_changes_body = cls(
            since_seq=since_seq,
            limit=limit,
        )

        return read_follow_changes_body
