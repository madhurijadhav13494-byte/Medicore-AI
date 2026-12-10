import time

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.core.security import (
    ROLE_PERMISSIONS,
    AuthenticatedUser,
    AuthenticationError,
    Permission,
    Role,
    clear_revoked_tokens_memory,
    create_access_token,
    create_refresh_token,
    create_token_pair,
    decode_token,
    get_current_user,
    has_permission,
    hash_password,
    require_permissions,
    require_roles,
    revoke_token,
    rotate_refresh_token,
    verify_password,
)


@pytest.fixture(autouse=True)
def reset_revocations() -> None:
    clear_revoked_tokens_memory()
    yield
    clear_revoked_tokens_memory()


def test_eight_rbac_roles_and_least_privilege_matrix() -> None:
    assert len(Role) == 8
    expected_roles = {
        "super_admin",
        "hospital_admin",
        "doctor",
        "nurse",
        "receptionist",
        "pharmacist",
        "lab_technician",
        "patient",
    }
    assert {role.value for role in Role} == expected_roles
    assert set(ROLE_PERMISSIONS.keys()) == set(Role)

    assert has_permission(Role.DOCTOR, Permission.MEDICAL_RECORDS_WRITE) is True
    assert has_permission(Role.RECEPTIONIST, Permission.MEDICAL_RECORDS_WRITE) is False
    assert has_permission(Role.PHARMACIST, Permission.PRESCRIPTIONS_DISPENSE) is True
    assert has_permission(Role.LAB_TECHNICIAN, Permission.LAB_RESULTS_WRITE) is True
    assert has_permission(Role.PATIENT, Permission.OWN_RECORDS_READ) is True
    assert has_permission(Role.PATIENT, Permission.USERS_MANAGE) is False


def test_password_hashing_and_constant_time_verification() -> None:
    hashed = hash_password("SecurePass!2026")
    assert hashed.startswith("scrypt$")
    assert verify_password("SecurePass!2026", hashed) is True
    assert verify_password("WrongPass!2026", hashed) is False
    assert verify_password("", hashed) is False
    assert verify_password("SecurePass!2026", "invalid-format") is False


def test_jwt_access_and_refresh_token_lifecycle() -> None:
    pair = create_token_pair("user-1", "hosp-1", Role.DOCTOR)
    assert pair["token_type"] == "bearer"

    access_payload = decode_token(pair["access_token"], expected_type="access")
    assert access_payload.sub == "user-1"
    assert access_payload.hospital_id == "hosp-1"
    assert access_payload.role == Role.DOCTOR

    with pytest.raises(AuthenticationError):
        decode_token(pair["access_token"], expected_type="refresh")

    refresh_payload = decode_token(pair["refresh_token"], expected_type="refresh")
    assert refresh_payload.session_id == access_payload.session_id


def test_expired_or_tampered_token_rejected() -> None:
    token = create_access_token("user-1", "hosp-1", Role.NURSE, expires_minutes=1)
    header, payload, sig = token.split(".")
    tampered = f"{header}.{payload}.{'A' * len(sig)}"
    with pytest.raises(AuthenticationError):
        decode_token(tampered, expected_type="access")

    expired = create_refresh_token("user-1", "hosp-1", Role.NURSE, expires_days=1)
    # Verify normal token works, then test explicit expiration check via monkeypatched time
    assert decode_token(expired, expected_type="refresh").sub == "user-1"

    future_now = int(time.time()) + 2 * 86400
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(time, "time", lambda: future_now)
        with pytest.raises(AuthenticationError, match="expired"):
            decode_token(expired, expected_type="refresh")


@pytest.mark.asyncio
async def test_refresh_token_rotation_revokes_previous_token() -> None:
    pair = create_token_pair("user-9", "hosp-2", Role.HOSPITAL_ADMIN)
    rotated = await rotate_refresh_token(pair["refresh_token"])
    assert rotated["refresh_token"] != pair["refresh_token"]

    with pytest.raises(AuthenticationError, match="revoked"):
        await rotate_refresh_token(pair["refresh_token"])


@pytest.mark.asyncio
async def test_fastapi_rbac_guards_enforce_roles_permissions_and_tenant_isolation() -> None:
    test_app = FastAPI()

    @test_app.get("/me")
    async def me(
        user: AuthenticatedUser = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, str]:
        return {"user_id": user.user_id, "hospital_id": user.hospital_id, "role": user.role.value}

    @test_app.post("/prescribe")
    async def prescribe(
        user: AuthenticatedUser = Depends(require_roles(Role.DOCTOR)),  # noqa: B008
    ) -> dict[str, str]:
        return {"prescribed_by": user.user_id}

    dispense_guard = Depends(require_permissions(Permission.PRESCRIPTIONS_DISPENSE))

    @test_app.post("/dispense")
    async def dispense(
        user: AuthenticatedUser = dispense_guard,
    ) -> dict[str, str]:
        return {"dispensed_by": user.user_id}

    client = TestClient(test_app)
    assert client.get("/me").status_code == 401

    doc_token = create_access_token("doc-1", "hosp-a", Role.DOCTOR)
    nurse_token = create_access_token("nurse-1", "hosp-a", Role.NURSE)
    pharm_token = create_access_token("pharm-1", "hosp-a", Role.PHARMACIST)

    # Cross-tenant header spoofing blocked
    spoof = client.get(
        "/me",
        headers={"Authorization": f"Bearer {doc_token}", "X-Hospital-ID": "hosp-b"},
    )
    assert spoof.status_code == 403

    # Role guard
    assert (
        client.post("/prescribe", headers={"Authorization": f"Bearer {nurse_token}"}).status_code
        == 403
    )
    assert (
        client.post("/prescribe", headers={"Authorization": f"Bearer {doc_token}"}).status_code
        == 200
    )

    # Permission guard
    assert (
        client.post("/dispense", headers={"Authorization": f"Bearer {doc_token}"}).status_code
        == 403
    )
    assert (
        client.post("/dispense", headers={"Authorization": f"Bearer {pharm_token}"}).status_code
        == 200
    )

    # Revoked access token rejected
    payload = decode_token(doc_token, expected_type="access")
    await revoke_token(payload.jti, ttl_seconds=60)
    assert client.get("/me", headers={"Authorization": f"Bearer {doc_token}"}).status_code == 401
