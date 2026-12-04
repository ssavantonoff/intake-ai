from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
from secrets import token_bytes, token_urlsafe

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
PASSWORD_ITERATIONS = 600_000
PASSWORD_ALGORITHM = "pbkdf2_sha256"
SALT_LENGTH = 16
DIGEST_LENGTH = 32


def hash_password(password: str) -> str:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError("Пароль должен содержать от 12 до 128 символов")
    salt = token_bytes(SALT_LENGTH)
    digest = pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"{PASSWORD_ALGORITHM}${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, iterations, salt_hex, digest_hex = stored_hash.split("$")
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
        if (
            algorithm != PASSWORD_ALGORITHM
            or iterations != str(PASSWORD_ITERATIONS)
            or len(salt) != SALT_LENGTH
            or len(expected) != DIGEST_LENGTH
        ):
            return False
        actual = pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    except ValueError:
        return False
    return compare_digest(expected, actual)


def generate_token() -> str:
    return token_urlsafe(DIGEST_LENGTH)


def hash_session_token(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()
