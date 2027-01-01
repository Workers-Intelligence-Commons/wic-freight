from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ReadFollowPartsResponse200PartsItem")


@_attrs_define
class ReadFollowPartsResponse200PartsItem:
    """
    Attributes:
        id (str):
        hash_ (str):
        data_b64 (str | Unset):
        missing (bool | Unset):
    """

    id: str
    hash_: str
    data_b64: str | Unset = UNSET
    missing: bool | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        id = self.id

        hash_ = self.hash_

        data_b64 = self.data_b64

        missing = self.missing

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "hash": hash_,
            }
        )
        if data_b64 is not UNSET:
            field_dict["data_b64"] = data_b64
        if missing is not UNSET:
            field_dict["missing"] = missing

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        id = d.pop("id")

        hash_ = d.pop("hash")

        data_b64 = d.pop("data_b64", UNSET)

        missing = d.pop("missing", UNSET)

        read_follow_parts_response_200_parts_item = cls(
            id=id,
            hash_=hash_,
            data_b64=data_b64,
            missing=missing,
        )

        read_follow_parts_response_200_parts_item.additional_properties = d
        return read_follow_parts_response_200_parts_item

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
