import re

PHONE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
EMAIL = re.compile(r"(?i)(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+(?![\w.-])")


def sanitize_summary(value: str | None, limit: int = 200) -> str:
    text = value or ""
    text = EMAIL.sub("[邮箱已隐藏]", PHONE.sub("[电话已隐藏]", text))
    text = text[:limit]
    # Truncation can expose a partial address, so scan the final payload too.
    text = EMAIL.sub("[邮箱已隐藏]", PHONE.sub("[电话已隐藏]", text))
    return text


def contains_contact_data(value: str) -> bool:
    return bool(PHONE.search(value) or EMAIL.search(value))
