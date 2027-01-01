from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.read_follow_changes_response_200_accounts_item import (
        ReadFollowChangesResponse200AccountsItem,
    )
    from ..models.read_follow_changes_response_200_content_versions_item import (
        ReadFollowChangesResponse200ContentVersionsItem,
    )
    from ..models.read_follow_changes_response_200_decisions_item import (
        ReadFollowChangesResponse200DecisionsItem,
    )
    from ..models.read_follow_changes_response_200_erasures_item import (
        ReadFollowChangesResponse200ErasuresItem,
    )
    from ..models.read_follow_changes_response_200_events_item import (
        ReadFollowChangesResponse200EventsItem,
    )
    from ..models.read_follow_changes_response_200_kinds_item import (
        ReadFollowChangesResponse200KindsItem,
    )
    from ..models.read_follow_changes_response_200_licenses_item import (
        ReadFollowChangesResponse200LicensesItem,
    )
    from ..models.read_follow_changes_response_200_notices_item import (
        ReadFollowChangesResponse200NoticesItem,
    )
    from ..models.read_follow_changes_response_200_snapshots_item import (
        ReadFollowChangesResponse200SnapshotsItem,
    )
    from ..models.read_follow_changes_response_200_texts_item import (
        ReadFollowChangesResponse200TextsItem,
    )


T = TypeVar("T", bound="ReadFollowChangesResponse200")


@_attrs_define
class ReadFollowChangesResponse200:
    """
    Attributes:
        events (list[ReadFollowChangesResponse200EventsItem]):
        next_seq (int):
        has_more (bool):
        licenses (list[ReadFollowChangesResponse200LicensesItem] | Unset):
        kinds (list[ReadFollowChangesResponse200KindsItem] | Unset):
        accounts (list[ReadFollowChangesResponse200AccountsItem] | Unset):
        notices (list[ReadFollowChangesResponse200NoticesItem] | Unset):
        decisions (list[ReadFollowChangesResponse200DecisionsItem] | Unset):
        texts (list[ReadFollowChangesResponse200TextsItem] | Unset):
        content_versions (list[ReadFollowChangesResponse200ContentVersionsItem] | Unset):
        erasures (list[ReadFollowChangesResponse200ErasuresItem] | Unset):
        snapshots (list[ReadFollowChangesResponse200SnapshotsItem] | Unset):
    """

    events: list[ReadFollowChangesResponse200EventsItem]
    next_seq: int
    has_more: bool
    licenses: list[ReadFollowChangesResponse200LicensesItem] | Unset = UNSET
    kinds: list[ReadFollowChangesResponse200KindsItem] | Unset = UNSET
    accounts: list[ReadFollowChangesResponse200AccountsItem] | Unset = UNSET
    notices: list[ReadFollowChangesResponse200NoticesItem] | Unset = UNSET
    decisions: list[ReadFollowChangesResponse200DecisionsItem] | Unset = UNSET
    texts: list[ReadFollowChangesResponse200TextsItem] | Unset = UNSET
    content_versions: list[ReadFollowChangesResponse200ContentVersionsItem] | Unset = (
        UNSET
    )
    erasures: list[ReadFollowChangesResponse200ErasuresItem] | Unset = UNSET
    snapshots: list[ReadFollowChangesResponse200SnapshotsItem] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        events = []
        for events_item_data in self.events:
            events_item = events_item_data.to_dict()
            events.append(events_item)

        next_seq = self.next_seq

        has_more = self.has_more

        licenses: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.licenses, Unset):
            licenses = []
            for licenses_item_data in self.licenses:
                licenses_item = licenses_item_data.to_dict()
                licenses.append(licenses_item)

        kinds: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.kinds, Unset):
            kinds = []
            for kinds_item_data in self.kinds:
                kinds_item = kinds_item_data.to_dict()
                kinds.append(kinds_item)

        accounts: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.accounts, Unset):
            accounts = []
            for accounts_item_data in self.accounts:
                accounts_item = accounts_item_data.to_dict()
                accounts.append(accounts_item)

        notices: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.notices, Unset):
            notices = []
            for notices_item_data in self.notices:
                notices_item = notices_item_data.to_dict()
                notices.append(notices_item)

        decisions: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.decisions, Unset):
            decisions = []
            for decisions_item_data in self.decisions:
                decisions_item = decisions_item_data.to_dict()
                decisions.append(decisions_item)

        texts: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.texts, Unset):
            texts = []
            for texts_item_data in self.texts:
                texts_item = texts_item_data.to_dict()
                texts.append(texts_item)

        content_versions: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.content_versions, Unset):
            content_versions = []
            for content_versions_item_data in self.content_versions:
                content_versions_item = content_versions_item_data.to_dict()
                content_versions.append(content_versions_item)

        erasures: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.erasures, Unset):
            erasures = []
            for erasures_item_data in self.erasures:
                erasures_item = erasures_item_data.to_dict()
                erasures.append(erasures_item)

        snapshots: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.snapshots, Unset):
            snapshots = []
            for snapshots_item_data in self.snapshots:
                snapshots_item = snapshots_item_data.to_dict()
                snapshots.append(snapshots_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "events": events,
                "next_seq": next_seq,
                "has_more": has_more,
            }
        )
        if licenses is not UNSET:
            field_dict["licenses"] = licenses
        if kinds is not UNSET:
            field_dict["kinds"] = kinds
        if accounts is not UNSET:
            field_dict["accounts"] = accounts
        if notices is not UNSET:
            field_dict["notices"] = notices
        if decisions is not UNSET:
            field_dict["decisions"] = decisions
        if texts is not UNSET:
            field_dict["texts"] = texts
        if content_versions is not UNSET:
            field_dict["content_versions"] = content_versions
        if erasures is not UNSET:
            field_dict["erasures"] = erasures
        if snapshots is not UNSET:
            field_dict["snapshots"] = snapshots

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        from ..models.read_follow_changes_response_200_accounts_item import (
            ReadFollowChangesResponse200AccountsItem,
        )
        from ..models.read_follow_changes_response_200_content_versions_item import (
            ReadFollowChangesResponse200ContentVersionsItem,
        )
        from ..models.read_follow_changes_response_200_decisions_item import (
            ReadFollowChangesResponse200DecisionsItem,
        )
        from ..models.read_follow_changes_response_200_erasures_item import (
            ReadFollowChangesResponse200ErasuresItem,
        )
        from ..models.read_follow_changes_response_200_events_item import (
            ReadFollowChangesResponse200EventsItem,
        )
        from ..models.read_follow_changes_response_200_kinds_item import (
            ReadFollowChangesResponse200KindsItem,
        )
        from ..models.read_follow_changes_response_200_licenses_item import (
            ReadFollowChangesResponse200LicensesItem,
        )
        from ..models.read_follow_changes_response_200_notices_item import (
            ReadFollowChangesResponse200NoticesItem,
        )
        from ..models.read_follow_changes_response_200_snapshots_item import (
            ReadFollowChangesResponse200SnapshotsItem,
        )
        from ..models.read_follow_changes_response_200_texts_item import (
            ReadFollowChangesResponse200TextsItem,
        )

        d = dict(src_dict)
        events = []
        _events = d.pop("events")
        for events_item_data in _events:
            events_item = ReadFollowChangesResponse200EventsItem.from_dict(
                events_item_data
            )

            events.append(events_item)

        next_seq = d.pop("next_seq")

        has_more = d.pop("has_more")

        _licenses = d.pop("licenses", UNSET)
        licenses: list[ReadFollowChangesResponse200LicensesItem] | Unset = UNSET
        if _licenses is not UNSET:
            licenses = []
            for licenses_item_data in _licenses:
                licenses_item = ReadFollowChangesResponse200LicensesItem.from_dict(
                    licenses_item_data
                )

                licenses.append(licenses_item)

        _kinds = d.pop("kinds", UNSET)
        kinds: list[ReadFollowChangesResponse200KindsItem] | Unset = UNSET
        if _kinds is not UNSET:
            kinds = []
            for kinds_item_data in _kinds:
                kinds_item = ReadFollowChangesResponse200KindsItem.from_dict(
                    kinds_item_data
                )

                kinds.append(kinds_item)

        _accounts = d.pop("accounts", UNSET)
        accounts: list[ReadFollowChangesResponse200AccountsItem] | Unset = UNSET
        if _accounts is not UNSET:
            accounts = []
            for accounts_item_data in _accounts:
                accounts_item = ReadFollowChangesResponse200AccountsItem.from_dict(
                    accounts_item_data
                )

                accounts.append(accounts_item)

        _notices = d.pop("notices", UNSET)
        notices: list[ReadFollowChangesResponse200NoticesItem] | Unset = UNSET
        if _notices is not UNSET:
            notices = []
            for notices_item_data in _notices:
                notices_item = ReadFollowChangesResponse200NoticesItem.from_dict(
                    notices_item_data
                )

                notices.append(notices_item)

        _decisions = d.pop("decisions", UNSET)
        decisions: list[ReadFollowChangesResponse200DecisionsItem] | Unset = UNSET
        if _decisions is not UNSET:
            decisions = []
            for decisions_item_data in _decisions:
                decisions_item = ReadFollowChangesResponse200DecisionsItem.from_dict(
                    decisions_item_data
                )

                decisions.append(decisions_item)

        _texts = d.pop("texts", UNSET)
        texts: list[ReadFollowChangesResponse200TextsItem] | Unset = UNSET
        if _texts is not UNSET:
            texts = []
            for texts_item_data in _texts:
                texts_item = ReadFollowChangesResponse200TextsItem.from_dict(
                    texts_item_data
                )

                texts.append(texts_item)

        _content_versions = d.pop("content_versions", UNSET)
        content_versions: (
            list[ReadFollowChangesResponse200ContentVersionsItem] | Unset
        ) = UNSET
        if _content_versions is not UNSET:
            content_versions = []
            for content_versions_item_data in _content_versions:
                content_versions_item = (
                    ReadFollowChangesResponse200ContentVersionsItem.from_dict(
                        content_versions_item_data
                    )
                )

                content_versions.append(content_versions_item)

        _erasures = d.pop("erasures", UNSET)
        erasures: list[ReadFollowChangesResponse200ErasuresItem] | Unset = UNSET
        if _erasures is not UNSET:
            erasures = []
            for erasures_item_data in _erasures:
                erasures_item = ReadFollowChangesResponse200ErasuresItem.from_dict(
                    erasures_item_data
                )

                erasures.append(erasures_item)

        _snapshots = d.pop("snapshots", UNSET)
        snapshots: list[ReadFollowChangesResponse200SnapshotsItem] | Unset = UNSET
        if _snapshots is not UNSET:
            snapshots = []
            for snapshots_item_data in _snapshots:
                snapshots_item = ReadFollowChangesResponse200SnapshotsItem.from_dict(
                    snapshots_item_data
                )

                snapshots.append(snapshots_item)

        read_follow_changes_response_200 = cls(
            events=events,
            next_seq=next_seq,
            has_more=has_more,
            licenses=licenses,
            kinds=kinds,
            accounts=accounts,
            notices=notices,
            decisions=decisions,
            texts=texts,
            content_versions=content_versions,
            erasures=erasures,
            snapshots=snapshots,
        )

        read_follow_changes_response_200.additional_properties = d
        return read_follow_changes_response_200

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
