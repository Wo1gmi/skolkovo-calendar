"""Create same-origin, lazy-loaded reading copies without changing originals."""
import html
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path


def build_reader(source, digest, output):
    root = output / 'reading' / digest
    root.mkdir(parents=True, exist_ok=True)
    manifest = root / 'document.json'
    if manifest.exists():
        return manifest.relative_to(output).as_posix()
    try:
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            with source.open('rb') as stream:
                pdf = b'%PDF-' in stream.read(1024)
            document = source
            if not pdf:
                suffix = source.suffix.lower()
                if zipfile.is_zipfile(source):
                    with zipfile.ZipFile(source) as archive:
                        names = archive.namelist()
                        if any(n.startswith('word/') for n in names): suffix = '.docx'
                        elif any(n.startswith('ppt/') for n in names): suffix = '.pptx'
                        elif any(n.startswith('xl/') for n in names): suffix = '.xlsx'
                if suffix in {'.doc', '.docx', '.ppt', '.pptx', '.xls', '.xlsx', '.odt', '.rtf'}:
                    converted = temporary / ('material' + suffix)
                    shutil.copyfile(source, converted)
                    subprocess.run(['libreoffice', '-env:UserInstallation=file://' + str(temporary / 'profile'),
                                    '--headless', '--convert-to', 'pdf', '--outdir', str(temporary), str(converted)],
                                   check=True, capture_output=True, timeout=180)
                    document = temporary / 'material.pdf'
                    if not document.exists(): raise RuntimeError('Office conversion produced no PDF')
                elif suffix in {'.txt', '.md', '.csv', '.tsv', '.py', '.r', '.ipynb', '.json', '.html'}:
                    raw = source.read_bytes()
                    try: text = raw.decode('utf-8-sig')
                    except UnicodeDecodeError: text = raw.decode('cp1251', errors='replace')
                    manifest.write_text(json.dumps({'text': text}, ensure_ascii=False), encoding='utf-8')
                    return manifest.relative_to(output).as_posix()
                elif suffix == '.zip':
                    with zipfile.ZipFile(source) as archive:
                        text = 'Содержимое архива\n\n' + '\n'.join(archive.namelist())
                    manifest.write_text(json.dumps({'text': text}, ensure_ascii=False), encoding='utf-8')
                    return manifest.relative_to(output).as_posix()
                else:
                    raise RuntimeError('Unsupported reading format: ' + suffix)
            target = root / 'document.pdf'
            shutil.copyfile(document, target)
            if document.stat().st_size > 2_000_000:
                optimized = temporary / 'optimized.pdf'
                try:
                    subprocess.run(['gs', '-sDEVICE=pdfwrite', '-dCompatibilityLevel=1.6',
                                    '-dPDFSETTINGS=/ebook', '-dNOPAUSE', '-dBATCH', '-dQUIET',
                                    '-dDetectDuplicateImages=true', '-dColorImageResolution=110',
                                    '-dGrayImageResolution=110', '-sOutputFile=' + str(optimized),
                                    str(document)], check=True, capture_output=True, timeout=180)
                    if optimized.stat().st_size < target.stat().st_size:
                        shutil.copyfile(optimized, target)
                except (subprocess.SubprocessError, OSError):
                    pass
            manifest.write_text(json.dumps({'pdf': target.relative_to(output).as_posix()}), encoding='utf-8')
        return manifest.relative_to(output).as_posix()
    except Exception as error:
        shutil.rmtree(root, ignore_errors=True)
        print('Reading copy unavailable:', source.name, str(error), flush=True)
        return None
