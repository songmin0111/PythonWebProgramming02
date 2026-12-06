"""비밀번호 해시 (원문 저장·로그 기록 금지)"""
from pwdlib import PasswordHash

# argon2: 느리고 메모리 소모가 커서 해시 유출 시에도 무차별 대입이 어려움
_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _hasher.verify(password, password_hash)
