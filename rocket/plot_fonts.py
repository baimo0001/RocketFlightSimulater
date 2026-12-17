"""Skip the first system_profiler scan in the packaged macOS app."""
from pathlib import Path
import sys


def seed(directory, folder):
    """Work in the private cache. Never distribute the builder's system font list."""
    import tempfile
    for path in directory.glob('fontlist-v*.json'):
        target = folder/path.name
        if target.exists():
            continue
        data = path.read_bytes()
        tmp = tempfile.NamedTemporaryFile(dir=folder, delete=False)
        ready = Path(tmp.name)
        try:
            with tmp:
                tmp.write(data)
            # The hard link publishes only a complete file. First process wins.
            target.hardlink_to(ready)
        except FileExistsError:
            pass
        finally:
            ready.unlink(missing_ok=True)


def add_local_fonts():
    if sys.platform!='darwin' or not getattr(sys, 'frozen', False):
        return
    from matplotlib import font_manager as fm
    paths = ['/System/Library/Fonts', '/Library/Fonts', str(Path.home()/'Library/Fonts')]
    known = {entry.fname for entry in fm.fontManager.ttflist}
    prefixes = ('pingfang', 'hiragino sans gb', 'stheiti', 'songti', 'arial unicode',
                'notosanscjk', 'notosanssc', 'sourcehansanscn', 'simhei', 'msyh')
    for file in sorted(fm.findSystemFonts(fontpaths=paths)):
        if file not in known and Path(file).name.casefold().startswith(prefixes):
            try:
                fm.fontManager.addfont(file)
            except (OSError, RuntimeError, ValueError):
                continue
