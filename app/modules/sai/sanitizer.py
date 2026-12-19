"""复核队列摘要脱敏与联系方式检测。"""
import re

# 覆盖连续 11 位及带 +86 / 0086 / 86 前缀、空格或短横线分隔的常见中国大陆手机号写法
PHONE = re.compile(r"(?<!\d)(?:(?:\+|00)?86[\s\-]*)?1[3-9](?:[\s\-]?\d){9}(?!\d)")
# 覆盖含点号、加号标签、下划线、短横线和多级子域名的常见邮箱写法
EMAIL = re.compile(r"(?i)(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+(?![\w.-])")


def sanitize_summary(value: str | None, limit: int = 200) -> str:
    text = value or ""
    text = EMAIL.sub("[邮箱已隐藏]", PHONE.sub("[电话已隐藏]", text))
    text = text[:limit]
    # 截断后再次扫描，防止边界截断残留可识别的联系方式
    text = EMAIL.sub("[邮箱已隐藏]", PHONE.sub("[电话已隐藏]", text))
    return text


def contains_contact_data(value: str) -> bool:
    return bool(PHONE.search(value) or EMAIL.search(value))
