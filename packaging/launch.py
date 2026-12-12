# PyInstaller entry point: steamart/__main__.py uses relative imports, so it can't be the script itself.
import sys

from steamart.__main__ import main

sys.exit(main())
