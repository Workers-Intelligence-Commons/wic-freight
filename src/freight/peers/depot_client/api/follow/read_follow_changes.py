from http import HTTPStatus
from typing import Any

import httpx2

from ...client import AuthenticatedClient, Client
from ...models.problem import Problem
from ...models.read_follow_changes_body import ReadFollowChangesBody
from ...models.read_follow_changes_response_200 import ReadFollowChangesResponse200
from ...types import Response


def _get_kwargs(
    *,
    body: ReadFollowChangesBody,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/v1/follow/changes",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx2.Response
) -> Problem | ReadFollowChangesResponse200:
    if response.status_code == 200:
        response_200 = ReadFollowChangesResponse200.from_dict(response.json())

        return response_200

    response_default = Problem.from_dict(response.json())

    return response_default


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx2.Response
) -> Response[Problem | ReadFollowChangesResponse200]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient | Client,
    body: ReadFollowChangesBody,
) -> Response[Problem | ReadFollowChangesResponse200]:
    """Read sealed changes strictly after since_seq in commit_seq order

     Returns post-erasure state only. Never includes account_links, sessions, or OTP challenges.

    Args:
        body (ReadFollowChangesBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx2.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Problem | ReadFollowChangesResponse200]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient | Client,
    body: ReadFollowChangesBody,
) -> Problem | ReadFollowChangesResponse200 | None:
    """Read sealed changes strictly after since_seq in commit_seq order

     Returns post-erasure state only. Never includes account_links, sessions, or OTP challenges.

    Args:
        body (ReadFollowChangesBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx2.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Problem | ReadFollowChangesResponse200
    """

    return sync_detailed(
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient | Client,
    body: ReadFollowChangesBody,
) -> Response[Problem | ReadFollowChangesResponse200]:
    """Read sealed changes strictly after since_seq in commit_seq order

     Returns post-erasure state only. Never includes account_links, sessions, or OTP challenges.

    Args:
        body (ReadFollowChangesBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx2.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Problem | ReadFollowChangesResponse200]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient | Client,
    body: ReadFollowChangesBody,
) -> Problem | ReadFollowChangesResponse200 | None:
    """Read sealed changes strictly after since_seq in commit_seq order

     Returns post-erasure state only. Never includes account_links, sessions, or OTP challenges.

    Args:
        body (ReadFollowChangesBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx2.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Problem | ReadFollowChangesResponse200
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
        )
    ).parsed
