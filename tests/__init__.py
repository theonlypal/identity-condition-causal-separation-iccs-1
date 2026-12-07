"""All provider cases in this package are synthetic. Enforce offline test execution."""

import sys


def _network_guard(event, args):
    if event in {
        "socket.connect",
        "socket.connect_ex",
        "socket.getaddrinfo",
        "socket.sendto",
    }:
        raise AssertionError("Offline tests may not contact any network endpoint")


sys.addaudithook(_network_guard)
