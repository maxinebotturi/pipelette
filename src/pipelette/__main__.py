# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the command line with `python -m pipelette`."""

import sys

from .cli import main

sys.exit(main())
