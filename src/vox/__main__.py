import sys

from vox.cli import main

# La guardia serve: la finestra nativa di NiceGUI (Windows) ri-importa il modulo principale.
if __name__ == "__main__":
    sys.exit(main())
