"""FreeArc ``4x4:bNmb:bcm`` streams, decoded by the bundled BCM 1.25 worker."""

import re

_METHOD = re.compile(r"4x4:b[0-9]+mb:bcm")


def handles(method):
    return bool(_METHOD.fullmatch(method))
