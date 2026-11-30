"""Filename exclusions explicitly requested by the library owner."""
import re

EXCLUDED_RELEASE_ASSETS = {
    ('2024', '9201504a019f1cb8427876075912a91588de9712174743d20806c0dc6601d3f1.pdf'),
    ('2026', '0673f1add30c92d2c32901d2b91a31d7f589367160988df8f6cd02ca6325fda7.docx'),
}


def is_excluded(name):
    normalized = re.sub(r'[\W_]+', ' ', name.lower(), flags=re.UNICODE)
    return bool(re.search(
        r'\bраспределени[еяию]\s+(?:(?:по|на)\s+(?:команд\w*|групп\w*)|групп\w*\s+для\s+курс\w*)\b',
        normalized))
