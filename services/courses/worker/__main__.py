import time

import psycopg

from ..lesson import apply
from . import tick

while True:
    try:
        if not tick(apply):
            time.sleep(0.3)
    except psycopg.OperationalError:
        # A lease left behind during an outage is reclaimed via its receipt.
        time.sleep(3)
