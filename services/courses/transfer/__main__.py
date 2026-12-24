import time

from .stage import cleanup, stage

while True:
    for task in (cleanup, stage):
        try:
            task()
        except Exception as exc:  # noqa: BLE001 - isolate independent maintenance jobs
            print("courses maintenance", task.__name__, type(exc).__name__, flush=True)
    time.sleep(2)
