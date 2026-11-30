"""Filename exclusions explicitly requested by the library owner."""
import re
import html
import subprocess
import zipfile

EXCLUDED_RELEASE_ASSETS = {
    ('2024', '3f85e023faeaa7cde53b9c4a4f1774e2e6f8b1fef4275c4298b5f35eec680bbb.docx'),
    ('2024', 'b25337e753fded29a0e1e3d8acb9b488ef669b2b5eb230e60f7daed76ceb1654.docx'),
    ('2024', '07085d926d94a856136e29dbf7111f31b1e7059f7a62edbc465d12f4f8f6437a.docx'),
    ('2026', 'b2705b5f46f85e98ae0997be80faef564a5173b4e0f01af70c166baa315f1b47.pdf'),
    ('2026', '6e9f5f312e4a03527ebd453e73fe4839a251cdf5d4c45b899135f67835029a31.xlsx'),
    ('2026', '123dabccf52d3d95c1b9d731cb00e6abe68942e55b23360e00c39b3d7e611f26.xlsx'),
    ('2026', '9377609cd7249a80d5029b6b03f57b2222a8d9cbceafa202cceec5018d78c06e.py'),
    ('2026', '6694bf087853f4901a9a411f11388a0d7cc3b8123476434818a27c11a5693134.py'),
    ('2026', 'c2896d29563b964c14175905e4c149d1e79d6834c1202d0f7906aa2f43f7bdca.py'),
    ('2026', '1ec88f5e44cc076e56d494c03bc31eba993da50559e1dbe21a665cd47cc3ddd4.py'),
    ('2024', '9201504a019f1cb8427876075912a91588de9712174743d20806c0dc6601d3f1.pdf'),
    ('2026', '0673f1add30c92d2c32901d2b91a31d7f589367160988df8f6cd02ca6325fda7.docx'),
}


def is_excluded(name):
    if has_personal_name(name):
        return True
    normalized = re.sub(r'[\W_]+', ' ', name.lower(), flags=re.UNICODE)
    return bool(re.search(
        r'\bраспределени[еяию]\s+(?:(?:по|на)\s+(?:команд\w*|групп\w*)|групп\w*\s+для\s+курс\w*)\b',
        normalized))


def has_personal_name(text):
    return bool(re.search(r'калошкин|kaloshkin', text, re.I))


def inspect_content(path):
    """Return (surname_found, inspection_error); never silently pass unreadable files."""
    try:
        with path.open('rb') as stream:
            header = stream.read(1024)
        if b'%PDF-' in header:
            result = subprocess.run(['pdftotext', '-enc', 'UTF-8', str(path), '-'],
                                    capture_output=True, timeout=120, check=True)
            text = result.stdout.decode('utf-8', errors='replace')
            if not text.strip():
                return False, 'PDF has no extractable text; OCR required'
            return has_personal_name(text), None
        if zipfile.is_zipfile(path):
            texts = []
            with zipfile.ZipFile(path) as archive:
                for member in archive.infolist():
                    if member.filename.lower().endswith(('.xml', '.rels', '.txt', '.csv', '.py')):
                        if member.file_size > 50 * 1024 * 1024:
                            return False, 'Large embedded text requires review'
                        raw = archive.read(member).decode('utf-8', errors='replace')
                        texts.append(html.unescape(re.sub(r'<[^>]+>', '', raw)))
            if not texts:
                return False, 'Archive has no supported text entries'
            return has_personal_name('\n'.join(texts)), None
        if path.suffix.lower() in {'.txt', '.csv', '.tsv', '.py', '.json', '.md', '.html'}:
            data = path.read_bytes()
            for encoding in ('utf-8-sig', 'utf-16', 'cp1251'):
                try:
                    if has_personal_name(data.decode(encoding)):
                        return True, None
                except UnicodeError:
                    continue
            return False, None
        return False, 'Unsupported file format for content inspection'
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError):
        return False, 'Content inspection failed'
