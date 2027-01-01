from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar, cast

from attrs import define as _attrs_define

T = TypeVar("T", bound="ReadFollowPartsBody")


@_attrs_define
class ReadFollowPartsBody:
    """
    Attributes:
        keys (list[list[str]]):
    """

    keys: list[list[str]]

    def to_dict(self) -> dict[str, Any]:
        keys = []
        for keys_item_data in self.keys:
            keys_item = keys_item_data

            keys.append(keys_item)

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "keys": keys,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        keys = []
        _keys = d.pop("keys")
        for keys_item_data in _keys:
            keys_item = cast(list[str], keys_item_data)

            keys.append(keys_item)

        read_follow_parts_body = cls(
            keys=keys,
        )

        return read_follow_parts_body
