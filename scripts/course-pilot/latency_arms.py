"""Feature switches for the isolated latency experiment."""
import sys

ARMS = {
    "A": ("baseline", 0, 0),
    "B": ("candidate", 1, 0),
    "C": ("candidate", 0, 1),
    "D": ("candidate", 1, 1),
}


def flags(arm):
    if arm not in ARMS:
        raise ValueError("Unknown arm")
    return ARMS[arm]


if __name__ == "__main__":
    print(*flags(sys.argv[1]))
