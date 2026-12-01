"""The SCIM wire format, pure (issue #717; RFC 7643, RFC 7644)."""

from __future__ import annotations

import pytest
from services.platform import scim_protocol as wire
from services.platform.scim_protocol import ScimError


def test_the_filters_providers_send_are_understood():
    assert wire.parse_filter(None) is None
    assert wire.parse_filter('userName eq "Ann@Acme.test"') == (
        "userName",
        "Ann@Acme.test",
    )
    assert wire.parse_filter('USERNAME EQ "a@b.test"') == ("userName", "a@b.test")
    assert wire.parse_filter(
        'urn:ietf:params:scim:schemas:core:2.0:User:externalId eq "x\\"y"'
    ) == ("externalId", 'x"y')
    for unsupported in (
        'title eq "x"',
        'userName co "a"',
        'userName eq "a" or userName eq "b"',
        "userName eq a",
    ):
        with pytest.raises(ScimError) as caught:
            wire.parse_filter(unsupported)
        assert caught.value.status == 400 and caught.value.scim_type == "invalidFilter"


def test_patch_accepts_entra_and_okta_shapes():
    entra = wire.parse_patch(
        {
            "schemas": [wire.PATCH_SCHEMA],
            "Operations": [{"op": "Replace", "path": "active", "value": "False"}],
        }
    )
    assert entra.active is False
    okta = wire.parse_patch(
        {
            "schemas": [wire.PATCH_SCHEMA],
            "Operations": [{"op": "replace", "value": {"active": True, "title": "x"}}],
        }
    )
    assert okta.active is True and okta.ignored == ["title"]
    removed = wire.parse_patch(
        {
            "schemas": [wire.PATCH_SCHEMA],
            "Operations": [{"op": "remove", "path": "externalId"}],
        }
    )
    assert removed.clear_external_id is True


@pytest.mark.parametrize(
    "body",
    [
        {"Operations": [{"op": "replace", "path": "active", "value": False}]},
        {"schemas": [wire.PATCH_SCHEMA], "Operations": []},
        {"schemas": [wire.PATCH_SCHEMA], "Operations": [{"op": "move"}]},
        {
            "schemas": [wire.PATCH_SCHEMA],
            "Operations": [{"op": "remove", "path": "active"}],
        },
        {
            "schemas": [wire.PATCH_SCHEMA],
            "Operations": [{"op": "replace", "path": "active", "value": "maybe"}],
        },
        {"schemas": [wire.PATCH_SCHEMA], "Operations": [{"op": "replace"}] * 51},
    ],
)
def test_a_malformed_patch_is_refused(body):
    with pytest.raises(ScimError) as caught:
        wire.parse_patch(body)
    assert caught.value.status == 400


def test_a_user_needs_its_schema_and_an_email_user_name():
    ok = wire.parse_user(
        {"schemas": [wire.USER_SCHEMA], "userName": "A@Acme.test", "displayName": "A"}
    )
    assert ok.user_name == "a@acme.test" and ok.active is None
    for bad in (
        {"userName": "a@acme.test"},
        {"schemas": [wire.USER_SCHEMA], "userName": "not-an-address"},
        {"schemas": [wire.USER_SCHEMA]},
    ):
        with pytest.raises(ScimError):
            wire.parse_user(bad)


def test_bodies_are_bounded_and_must_be_objects():
    with pytest.raises(ScimError) as too_big:
        wire.parse_body(b" " * (wire.MAX_BODY_BYTES + 1))
    assert too_big.value.status == 413
    for raw in (b"[1]", b"{", b"\xff"):
        with pytest.raises(ScimError) as caught:
            wire.parse_body(raw)
        assert caught.value.scim_type == "invalidSyntax"


def test_if_match_and_paging():
    current = wire.etag(3, "a@acme.test", "A", None, True)
    assert wire.if_match_holds(None, current) and wire.if_match_holds("*", current)
    assert wire.if_match_holds(f'W/"2-x", {current}', current)
    assert not wire.if_match_holds('W/"3"', current)
    assert wire.page(None, None) == (1, wire.MAX_PAGE)
    assert wire.page(0, 1000) == (1, wire.MAX_PAGE)
    assert wire.page(5, -1) == (5, 0)


def test_the_etag_follows_what_the_resource_shows():
    """Review of #801: a change made outside SCIM (an Owner's removal) moves
    the validator although SCIM's write counter did not."""
    active = wire.etag(3, "a@acme.test", "A", "x", True)
    assert wire.etag(3, "a@acme.test", "A", "x", False) != active
    assert wire.etag(3, "a@acme.test", "B", "x", True) != active
    assert wire.etag(4, "a@acme.test", "A", "x", True) != active


def test_an_invalid_escape_in_a_filter_is_a_client_error():
    with pytest.raises(ScimError) as caught:
        wire.parse_filter('userName eq "a\\q"')
    assert caught.value.status == 400 and caught.value.scim_type == "invalidFilter"


@pytest.mark.parametrize("schemas", [1, wire.USER_SCHEMA, [wire.USER_SCHEMA, 2], None])
def test_schemas_must_be_an_array_of_strings(schemas):
    for parse, schema in (
        (wire.parse_user, wire.USER_SCHEMA),
        (wire.parse_patch, wire.PATCH_SCHEMA),
    ):
        body = {
            "schemas": schemas if schemas != wire.USER_SCHEMA else schema,
            "userName": "a@acme.test",
            "Operations": [{"op": "replace", "path": "active", "value": False}],
        }
        with pytest.raises(ScimError) as caught:
            parse(body)
        assert caught.value.status == 400
        assert caught.value.scim_type == "invalidSyntax"


def test_the_last_external_id_operation_wins():
    changes = wire.parse_patch(
        {
            "schemas": [wire.PATCH_SCHEMA],
            "Operations": [
                {"op": "remove", "path": "externalId"},
                {"op": "add", "path": "externalId", "value": "idp-9"},
            ],
        }
    )
    assert changes.clear_external_id is False and changes.external_id == "idp-9"
    removed = wire.parse_patch(
        {
            "schemas": [wire.PATCH_SCHEMA],
            "Operations": [
                {"op": "replace", "path": "externalId", "value": "idp-9"},
                {"op": "remove", "path": "externalId"},
            ],
        }
    )
    assert removed.clear_external_id is True and removed.external_id is None


def test_errors_use_the_rfc_shape():
    body = ScimError(409, "taken", "uniqueness").body()
    assert body == {
        "schemas": [wire.ERROR_SCHEMA],
        "status": "409",
        "detail": "taken",
        "scimType": "uniqueness",
    }
