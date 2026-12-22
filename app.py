"""The packed download's program: kinoko-search <ghosts> searches, kinoko-search check [ghosts] checks the setup,
kinoko-search game [disc image or folder] sets up the game's files."""

import sys


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "check":
        del sys.argv[1]
        import check
        return check.main()
    if len(sys.argv) > 1 and sys.argv[1] == "game":
        del sys.argv[1]
        import gamefiles
        return gamefiles.main()
    import cpu_beam
    return cpu_beam.main()


if __name__ == "__main__":
    sys.exit(main())
