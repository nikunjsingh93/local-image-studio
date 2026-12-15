"""Looks for the builder's user folder (C:\\Users\\<name>, with either slash) in every file of a release zip, zips inside it too.

    python check_zip.py <zip> <user folder>

Prints each file that has it and ends with 1, or ends with 0 when there is none.
"""
import io
import re
import sys
import zipfile


def files(archive, prefix=''):
    for entry in archive.infolist():
        data = archive.read(entry)
        yield prefix + entry.filename, data
        if entry.filename.lower().endswith('.zip'):
            yield from files(zipfile.ZipFile(io.BytesIO(data)), prefix + entry.filename + '/')


def main(path, home):
    parts = [re.escape(part) for part in re.split(r'[\\/]', home.rstrip('\\/'))]
    pattern = re.compile(r'[\\/]+'.join(parts).encode(), re.IGNORECASE)
    wide = home.rstrip('\\/').lower().encode('utf-16-le')  # Windows' own strings
    found = 0
    for name, data in files(zipfile.ZipFile(path)):
        hits = len(pattern.findall(data)) + data.lower().count(wide)
        if hits:
            print(f'{name}: {hits}')
            found += 1
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:3]))
