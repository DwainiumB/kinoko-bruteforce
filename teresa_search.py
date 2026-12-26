"""The searches from a command line, and what the desktop app starts.

    teresa-search race GHOST.rkg ...         whole race (optimizer.py)
    teresa-search section GHOST.rkg ...      an ending, a section or a walk back (section_search.py)
    teresa-search game DISC_IMAGE            set up the game files (gamefiles.py)
    teresa-search check [GHOSTS]             see whether everything is in place (check.py)

Add --help after race or section for all options. From the source: python teresa_search.py race ..."""
import subprocess
import sys


def main():
    name, sys.argv[1:] = (sys.argv + [''])[1], sys.argv[2:]
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8', errors='replace', line_buffering=True)
    if name == 'section':
        import section_search
        try:
            return section_search.main()
        except (ValueError, OSError, RuntimeError) as error:
            return f'ERROR: {error}'
    if name == 'race':
        import optimizer
        try:
            return optimizer.run(optimizer.options())
        except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
            return str(error)
    if name == 'game':
        import gamefiles
        return gamefiles.main()
    if name == 'check':
        import check
        return check.main()
    print(__doc__)
    return 0 if name in ('', '-h', '--help') else 2


if __name__ == '__main__':
    sys.exit(main())
