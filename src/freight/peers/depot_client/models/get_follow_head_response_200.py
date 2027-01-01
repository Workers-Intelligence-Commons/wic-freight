from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="GetFollowHeadResponse200")


@_attrs_define
class GetFollowHeadResponse200:
    """
    Attributes:
        name (str):
        format_ (int):
        commit_seq (int):
        latest_change_id (int):
    """

    name: str
    format_: int
    commit_seq: int
    latest_change_id: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        name = self.name

        format_ = self.format_

        commit_seq = self.commit_seq

        latest_change_id = self.latest_change_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
                "format": format_,
                "commit_seq": commit_seq,
                "latest_change_id": latest_change_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        name = d.pop("name")

        format_ = d.pop("format")

        commit_seq = d.pop("commit_seq")

        latest_change_id = d.pop("latest_change_id")

        get_follow_head_response_200 = cls(
            name=name,
            format_=format_,
            commit_seq=commit_seq,
            latest_change_id=latest_change_id,
        )

        get_follow_head_response_200.additional_properties = d
        return get_follow_head_response_200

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
