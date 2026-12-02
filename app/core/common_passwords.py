"""너무 흔해서 금지하는 비밀번호 (소문자 기준). 필요하면 계속 추가해요."""
COMMON_PASSWORDS = frozenset(
    {
        "password1", "password12", "password123", "password1234", "passw0rd1",
        "qwerty123", "qwerty1234", "qwer1234", "qwe12345", "asdf1234", "zxcv1234",
        "abc12345", "abcd1234", "abcd12345", "a1234567", "a12345678", "aa123456",
        "iloveyou1", "iloveyou123", "admin1234", "admin123", "welcome1", "welcome123",
        "letmein123", "dkssud123", "tkfkdgo123", "rlawlgus1", "duksung123", "duksung1234",
        "test1234", "user1234", "1q2w3e4r", "1qaz2wsx", "q1w2e3r4", "123qwe123",
    }
)
