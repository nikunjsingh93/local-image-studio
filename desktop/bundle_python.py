"""Copies a private Python into the app (`python` beside the program), so the studio runs where no Python is installed.

    python bundle_python.py <installed Python folder> <destination>

Only what a standard-library program needs: the interpreter and its DLLs, the standard library compiled into python314.zip
(without tests, IDLE, Tk, pip and site-packages), and a ._pth file so it ignores any other Python on the machine.
"""
import py_compile
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

SKIP_LIB = {'site-packages', 'test', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'venv', 'pydoc_data', 'lib2to3',
            '__pycache__', 'unittest', 'sqlite3', 'curses', 'dbm', '_pyrepl'}
SKIP_DLLS = ('_test', 'tcl', 'tk', '_tkinter', 'sqlite', '_sqlite3', 'libtommath', '_ctypes_test', '.ico', '.cat', '_remote_debugging')


def main(home, dest):
    home, dest = Path(home), Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    tag = f'python{sys.version_info.major}{sys.version_info.minor}'
    for name in ('python.exe', 'pythonw.exe', 'python3.dll', f'{tag}.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt'):
        shutil.copy2(home / name, dest / name)
    for path in (home / 'DLLs').iterdir():
        if not path.name.lower().startswith(SKIP_DLLS) and not path.name.lower().endswith(('.ico', '.cat')):
            shutil.copy2(path, dest / path.name)
    # Each file is compiled under its name inside the zip (json/__init__.py), not the path it was compiled from: that path
    # would carry the builder's user name into every .pyc.
    lib = home / 'Lib'
    with tempfile.TemporaryDirectory() as scratch, zipfile.ZipFile(dest / f'{tag}.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
        for source in python_files(lib):
            name = source.relative_to(lib).as_posix()
            compiled = Path(scratch) / 'x.pyc'
            try:
                py_compile.compile(str(source), str(compiled), dfile=name, doraise=True, optimize=1)
            except py_compile.PyCompileError as error:
                print(f'skipped {name}: {error.msg.splitlines()[-1]}')
                continue
            archive.write(compiled, name[:-3] + '.pyc')
    (dest / f'{tag}._pth').write_text(f'{tag}.zip\n.\n', encoding='utf-8')
    size = sum(p.stat().st_size for p in dest.rglob('*') if p.is_file())
    print(f'Python {sys.version.split()[0]} copied to {dest} ({size / 2**20:.0f} MB)')


def python_files(folder):
    """The .py files in a folder and in its packages (folders with an __init__.py, all the way down)."""
    for path in sorted(folder.iterdir()):
        if path.name in SKIP_LIB:
            continue
        if path.suffix == '.py':
            yield path
        elif path.is_dir() and (path / '__init__.py').is_file():
            yield from python_files(path)


if __name__ == '__main__':
    main(*sys.argv[1:3])
