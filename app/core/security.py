"""비밀번호 해시. 원문 비밀번호는 저장도, 로그에 남기지도 않아요."""
from pwdlib import PasswordHash

# argon2: 일부러 느리고 메모리를 많이 써서, 해시가 새도 무차별 대입이 어려워요.
_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _hasher.verify(password, password_hash)
