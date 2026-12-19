"""认证请求/响应模型校验测试（P3-02）。"""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas.auth import (
    BuyerRegisterRequest,
    InheritorRegisterRequest,
    LoginRequest,
    RegisterRequest,
    RegisterVerificationCodeRequest,
)

_register_adapter = TypeAdapter(RegisterRequest)


def _buyer_payload(**overrides) -> dict:
    payload = {
        "role": "buyer",
        "username": "buyer_01",
        "password": "Craft2026",
        "email": "Buyer01@Example.com",
        "challenge_id": 1,
        "verification_code": "246810",
        "buyer_type": "collector",
        "interested_crafts": ["ceramic"],
        "company_name": "青瓷研究所",
        "budget_range": "5000-12000",
        "bio": None,
    }
    payload.update(overrides)
    return payload


def _inheritor_payload(**overrides) -> dict:
    payload = {
        "role": "inheritor",
        "username": "artist_01",
        "password": "Craft2026",
        "phone": "13800138000",
        "challenge_id": 2,
        "verification_code": "246810",
        "real_name": "张三",
        "craft_types": ["ceramic", "embroidery"],
        "sub_types": ["blue_and_white", "su_xiu"],
        "region": "江西景德镇",
        "studio_name": None,
        "years_exp": 12,
        "bio": None,
        "awards": ["省级非遗传承人"],
    }
    payload.update(overrides)
    return payload


def test_buyer_register_payload_valid_and_email_normalized() -> None:
    parsed = _register_adapter.validate_python(_buyer_payload())
    assert isinstance(parsed, BuyerRegisterRequest)
    assert parsed.email == "buyer01@example.com"
    assert parsed.budget_range == "5000-12000"


def test_buyer_register_phone_and_email_mutually_exclusive() -> None:
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_buyer_payload(phone="13800138000"))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_buyer_payload(email=None))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_buyer_payload(email=None, phone="12345"))
    parsed = _register_adapter.validate_python(_buyer_payload(email=None, phone="13800138000"))
    assert parsed.phone == "13800138000"


def test_inheritor_register_requires_phone_and_valid_sub_types() -> None:
    parsed = _register_adapter.validate_python(_inheritor_payload())
    assert isinstance(parsed, InheritorRegisterRequest)
    assert parsed.phone == "13800138000"
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_inheritor_payload(phone=None, email="a@example.com"))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_inheritor_payload(phone=None, email=None))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_inheritor_payload(craft_types=["ceramic"], sub_types=["su_xiu"]))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_inheritor_payload(sub_types=["blue_and_white", "blue_and_white"]))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_inheritor_payload(role="admin"))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_inheritor_payload(awards=["重复奖", "重复奖"]))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_inheritor_payload(extra_field="x"))


def test_password_username_and_code_constraints() -> None:
    for bad_password in ("short1a", "allletters", "12345678", "Craft 2026", "a" * 65):
        with pytest.raises(ValidationError):
            _register_adapter.validate_python(_buyer_payload(password=bad_password))
    for bad_username in ("ab", "has space", "中文用户", "user-name", "a" * 51):
        with pytest.raises(ValidationError):
            _register_adapter.validate_python(_buyer_payload(username=bad_username))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_buyer_payload(verification_code="12345"))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_buyer_payload(challenge_id=0))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_buyer_payload(interested_crafts=[]))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_buyer_payload(interested_crafts=["ceramic", "ceramic"]))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_buyer_payload(interested_crafts=["ceramic", "embroidery", "ceramic"]))


def test_optional_text_fields_reject_empty_string() -> None:
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_buyer_payload(company_name="   "))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_buyer_payload(buyer_type="unknown"))
    with pytest.raises(ValidationError):
        _register_adapter.validate_python(_inheritor_payload(years_exp=81))


def test_login_and_verification_code_requests() -> None:
    login = LoginRequest(identifier=" 13800138000 ", password="Craft2026")
    assert login.identifier == "13800138000"
    with pytest.raises(ValidationError):
        LoginRequest(identifier="", password="Craft2026")
    with pytest.raises(ValidationError):
        LoginRequest(identifier="user01", password="short")
    with pytest.raises(ValidationError):
        LoginRequest(identifier="user01", password="has space 1")
    with pytest.raises(ValidationError):
        LoginRequest(identifier="user01", password="Craft2026", extra="x")

    phone = RegisterVerificationCodeRequest(target_type="phone", target="13800138000", purpose="register")
    assert phone.target == "13800138000"
    email = RegisterVerificationCodeRequest(target_type="email", target="User@Example.COM", purpose="register")
    assert email.target == "user@example.com"
    with pytest.raises(ValidationError):
        RegisterVerificationCodeRequest(target_type="phone", target="23800138000", purpose="register")
    with pytest.raises(ValidationError):
        RegisterVerificationCodeRequest(target_type="email", target="not-an-email", purpose="register")
    with pytest.raises(ValidationError):
        RegisterVerificationCodeRequest(target_type="phone", target="13800138000", purpose="reset")
