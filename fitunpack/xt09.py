"""Exact XTool 0.9 reconstruction profile for LEGO 2K Drive."""

from .safety import metadata_digest


METHOD = "xt"
SETUP = "537feb26d64c0222983d152159bc509a16e9b4271bac8d539680f66e2d21ff50"
ARCHIVE = "13f1961d60ad1d1abfb42cadf7921726281b6772b8823c303c540be7960cf209"
SOLID = "335db9a4680c9e4c60be4002ce188d789a6db93bc1ce0b11f69fc106cd111399"
COMMAND = "xtool-restore-profile"


def matches(setup_id, info):
    return setup_id == SETUP and metadata_digest(info) == ARCHIVE
