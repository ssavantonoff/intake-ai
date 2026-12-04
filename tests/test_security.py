from hashlib import pbkdf2_hmac

import pytest
from sqlalchemy.orm import Session

from app import create_user
from app.config import Settings
from app.repositories.users import UserRepository
from app.security import hash_password, verify_password


def test_password_hash_uses_individual_salt_and_600000_iterations() -> None:
    password = "synthetic-пароль"
    first = hash_password(password)
    second = hash_password(password)
    algorithm, iterations, salt, digest = first.split("$")

    assert algorithm == "pbkdf2_sha256"
    assert iterations == "600000"
    assert first.split("$")[2] != second.split("$")[2]
    assert digest == pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()
    assert verify_password(password, first)
    assert verify_password(password, second)
    assert not verify_password("different-test-password", first)
    assert not verify_password(password, "invalid-hash")


@pytest.mark.parametrize("password", ["a" * 11, "a" * 129])
def test_password_hash_rejects_invalid_lengths(password: str) -> None:
    with pytest.raises(ValueError):
        hash_password(password)


def test_create_user_command_hashes_password_and_handles_duplicates(
    data_session: Session,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    password = "another-synthetic-password"
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)
    monkeypatch.setattr("builtins.input", lambda _prompt: " operator ")
    monkeypatch.setattr(create_user, "getpass", lambda _prompt: password)

    assert create_user.main() == 0
    assert create_user.main() == 1
    output = capsys.readouterr()
    assert "уже существует" in output.err
    assert password not in output.out + output.err

    user = UserRepository(data_session).get_by_username("operator")
    assert user is not None
    assert user.password_hash != password
    assert verify_password(password, user.password_hash)


def test_create_user_command_requires_password_confirmation(
    data_session: Session, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    passwords = iter(("another-synthetic-password", "different-test-password"))
    monkeypatch.setenv("DATABASE_URL", test_settings.database_url)
    monkeypatch.setattr("builtins.input", lambda _prompt: "operator")
    monkeypatch.setattr(create_user, "getpass", lambda _prompt: next(passwords))

    assert create_user.main() == 1
    assert UserRepository(data_session).get_by_username("operator") is None
