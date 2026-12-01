"""Build a static catalog; publish large originals as GitHub release assets."""
import argparse
import concurrent.futures
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from urllib.parse import quote
from material_reader import build_reader
from material_exclusions import is_excluded, inspect_content, EXCLUDED_RELEASE_ASSETS


def command(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--materials', type=Path, default=Path('library-input'))
    parser.add_argument('--output', type=Path, default=Path('library-site'))
    parser.add_argument('--assets', type=Path, default=Path('library-assets'))
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    repo = os.environ.get('GITHUB_REPOSITORY', 'Wo1gmi/skolkovo-calendar')
    args.output.mkdir(parents=True, exist_ok=True)
    previews = args.output / 'previews'
    previews.mkdir(exist_ok=True)
    shutil.copyfile(Path(__file__).with_name('pdf-viewer.html'), args.output / 'pdf-viewer.html')
    shutil.copytree(Path(__file__).with_name('vendor'), args.output / 'vendor', dirs_exist_ok=True)
    courses = []
    descriptions = json.loads(Path(__file__).with_name('course_descriptions.json').read_text(encoding='utf-8'))
    by_year = {}
    tasks = []
    reading_tasks = []
    file_count = 0
    excluded_assets = set(EXCLUDED_RELEASE_ASSETS)
    inspection_cache = {}
    inspection_issues = []
    removed_materials = []
    if not shutil.which('pdftoppm'):
        raise RuntimeError('PDF renderer pdftoppm is required')
    for folder in sorted(args.materials.iterdir()):
        if not folder.is_dir() or not (folder / 'manifest.json').exists():
            continue
        course_id, title = folder.name.split(' - ', 1)
        year_match = re.search(r'20(?:24|25|26)', title)
        if not year_match:
            raise RuntimeError('Course has no supported year: ' + course_id)
        year = year_match[0]
        asset_dir = args.assets / year
        asset_dir.mkdir(parents=True, exist_ok=True)
        base = 'https://github.com/' + repo + '/releases/download/materials-' + year + '/'
        records = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        retained = []
        for record in records:
            name = record.get('file', '')
            if not name:
                retained.append(record)
                continue
            source = folder / name
            if not source.is_file() or source.parent != folder:
                raise RuntimeError('Missing source file')
            digest = sha(source)
            matched = is_excluded(name)
            issue = None
            if not matched:
                if digest not in inspection_cache:
                    inspection_cache[digest] = inspect_content(source)
                matched, issue = inspection_cache[digest]
            if matched:
                excluded_assets.add((year, digest + source.suffix.lower()))
                removed_materials.append({'course': course_id, 'file': name})
                source.unlink()
                continue
            if issue:
                inspection_issues.append({'course': course_id, 'file': name, 'reason': issue})
            retained.append(record)
        records = retained
        (folder / 'manifest.json').write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf-8')
        course = {'id': course_id, 'title': title, 'year': year, 'files': [],
                  'errors': sum('error' in record for record in records)}
        course['description'] = descriptions.get(course_id)
        for record in records:
            if 'file' not in record:
                continue
            source = folder / record['file']
            if not source.is_file() or source.parent != folder:
                raise RuntimeError('Missing source file')
            digest = sha(source)
            asset_name = digest + source.suffix.lower()
            target = asset_dir / asset_name
            if not target.exists():
                shutil.copyfile(source, target)
            item = {'name': re.sub(r'^[a-f0-9]{12} - ', '', source.name),
                    'bytes': source.stat().st_size, 'url': base + asset_name,
                    'previews': []}
            reading_tasks.append((source, digest, item))
            if source.suffix.lower() == '.pdf':
                tasks.append((source, digest, item))
            course['files'].append(item)
            file_count += 1
        archive_name = 'course-' + course_id + '.zip'
        with zipfile.ZipFile(asset_dir / archive_name, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for record in records:
                if 'file' in record:
                    archive.write(folder / record['file'], arcname=record['file'])
            archive.write(folder / 'manifest.json', arcname='manifest.json')
        course['archive'] = base + archive_name
        courses.append(course)
        by_year.setdefault(year, []).append(course)

    def render(task):
        source, digest, item = task
        try:
            # Dedicated first pages, outside HTML: pages load only when needed.
            subprocess.run(['pdftoppm', '-f', '1', '-l', '6', '-scale-to', '560',
                            '-jpeg', '-jpegopt', 'quality=55', str(source), str(previews / digest)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
            item['previews'] = [p.relative_to(args.output).as_posix()
                                for p in sorted(previews.glob(digest + '-*.jpg'))]
        except (subprocess.SubprocessError, OSError):
            item['preview_error'] = True

    # Render once per content hash; duplicates share images and release originals.
    unique = {}
    for task in tasks:
        unique.setdefault(task[1], task)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(render, unique.values()))
    for _, digest, item in tasks:
        reference = unique[digest][2]
        item['previews'] = reference['previews']
        if reference.get('preview_error'):
            item['preview_error'] = True
    reading_unique = {}
    for source, digest, item in reading_tasks:
        reading_unique.setdefault(digest, (source, digest))
    def prepare_reading(task):
        source, digest = task
        return digest, build_reader(source, digest, args.output)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        reading_results = dict(pool.map(prepare_reading, reading_unique.values()))
    for source, digest, item in reading_tasks:
        item['reader'] = reading_results[digest]
    site_bytes = sum(p.stat().st_size for p in args.output.rglob('*') if p.is_file())
    if site_bytes > 850_000_000:
        from PIL import Image
        for page in (args.output / 'reading').rglob('page-*.jpg'):
            with Image.open(page) as image:
                image.thumbnail((1000, 1000))
                image.save(page, quality=45, optimize=True)
        site_bytes = sum(p.stat().st_size for p in args.output.rglob('*') if p.is_file())
    if site_bytes > 900_000_000:
        raise RuntimeError('Reading copies exceed the 900 MB site budget')
    print('Reading copies:', sum(bool(i['reader']) for c in courses for i in c['files']),
          'Site bytes:', site_bytes, flush=True)
    if not courses or not file_count:
        raise RuntimeError('No material files found')
    (args.output / 'catalog.json').write_text(json.dumps(courses, ensure_ascii=False), encoding='utf-8')
    (args.output / 'inspection-issues.json').write_text(json.dumps(inspection_issues, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Content inspection issues:', json.dumps(inspection_issues, ensure_ascii=False))
    print('Excluded materials:', json.dumps(removed_materials, ensure_ascii=False))
    template = Path(__file__).with_name('lms_library.html').read_text(encoding='utf-8')
    template = template.replace('CATALOG_JSON', json.dumps(courses, ensure_ascii=False).replace('<', '\\u003c'))
    (args.output / 'index.html').write_text(template, encoding='utf-8')
    (args.output / '.nojekyll').touch()
    with (args.output / 'CONTENTS.md').open('w', encoding='utf-8') as stream:
        stream.write('# Материалы LMS\n\n')
        for course in courses:
            stream.write('## ' + course['title'] + '\n\n')
            for item in course['files']:
                stream.write('- [' + item['name'].replace('[', '(').replace(']', ')') + '](' + item['url'] + ')\n')
            stream.write('\n')
    for year, year_courses in by_year.items():
        asset_dir = args.assets / year
        with zipfile.ZipFile(asset_dir / ('materials-' + year + '.zip'), 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for course in year_courses:
                folder = args.materials / (course['id'] + ' - ' + course['title'])
                records = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
                for record in records:
                    if 'file' in record:
                        archive.write(folder / record['file'], arcname=folder.name + '/' + record['file'])
                archive.write(folder / 'manifest.json', arcname=folder.name + '/manifest.json')
        shutil.copyfile(args.output / 'CONTENTS.md', asset_dir / 'CONTENTS.md')
        if args.publish:
            tag = 'materials-' + year
            view = subprocess.run(['gh', 'release', 'view', tag, '--repo', repo], capture_output=True)
            if view.returncode:
                command('gh', 'release', 'create', tag, '--repo', repo,
                        '--target', os.environ.get('GITHUB_SHA', 'main'), '--title', 'Материалы ' + year,
                        '--notes', 'Учебные материалы по предметам. ZIP по году и по предметам; отдельные оригиналы. Каталог: https://wo1gmi.github.io/skolkovo-calendar/ . Выгрузка частичная: список ошибок в manifest.json архивов предметов.')
            # Upload in batches to keep command lengths bounded. Existing names are updated.
            assets = sorted(asset_dir.iterdir())
            existing_release = json.loads(command('gh', 'api', 'repos/' + repo + '/releases/tags/' + tag))
            existing = {a['name']: a.get('digest') for a in existing_release['assets']}
            changed = [p for p in assets if existing.get(p.name) != 'sha256:' + sha(p)]
            for start in range(0, len(changed), 20):
                command('gh', 'release', 'upload', tag, '--repo', repo, '--clobber',
                        *(str(path) for path in changed[start:start + 20]))
            remote = json.loads(command('gh', 'release', 'view', tag, '--repo', repo, '--json', 'assets'))
            remote_names = {a['name'] for a in remote['assets']}
            if not {p.name for p in assets} <= remote_names:
                raise RuntimeError('Release asset verification failed')
    if args.publish:
        for year, name in sorted(excluded_assets):
            release = json.loads(command('gh', 'api', 'repos/' + repo + '/releases/tags/materials-' + year))
            if any(asset['name'] == name for asset in release['assets']):
                command('gh', 'release', 'delete-asset', 'materials-' + year,
                        name, '--repo', repo, '--yes')
        # Old artifacts contain either originals, old manifests, or page previews.
        # Remove historical exports after the clean permanent releases are ready.
        pages = json.loads(command('gh', 'api', '--paginate', '--slurp',
                                   'repos/' + repo + '/actions/artifacts?per_page=100'))
        exact = {'lms-materials', 'lms-materials-with-contents', 'lms-contents',
                 'public-library-site', 'github-pages'}
        removed = 0
        for page in pages:
            for artifact in page.get('artifacts', []):
                name = artifact['name']
                if name in exact or name in {'lms-course-152', 'lms-course-231', 'lms-course-354',
                                            'lms-course-937', 'lms-course-940', 'lms-course-943'} or name in {'lms-course-' + m['course'] for m in removed_materials}:
                    if str(artifact.get('workflow_run', {}).get('id')) == os.environ.get('GITHUB_RUN_ID'):
                        continue
                    command('gh', 'api', '--method', 'DELETE',
                            'repos/' + repo + '/actions/artifacts/' + str(artifact['id']))
                    removed += 1
        print('Historical export artifacts removed:', removed)
    preview_count = len(list(previews.glob('*.jpg')))
    print(json.dumps({'courses': len(courses), 'files': file_count, 'preview_images': preview_count,
                      'site_bytes': sum(p.stat().st_size for p in args.output.rglob('*') if p.is_file()),
                      'years': sorted(by_year)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
