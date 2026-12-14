"""
Rendezvous and relay for the remake's UDP matches (sadk_lobby/rendezvous.py, docs/rendezvous-protocol.md), over local sockets:
the echo, a host's registration and its owner check, the meeting of a joiner and the host, and a pair relayed both ways with its
rate limit and idle close.

Run:  python tests/test_rendezvous.py
"""
import os
import socket
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

os.environ.setdefault("SADK_STORE_PATH", os.path.join(tempfile.mkdtemp(), "players.json"))  # never touch the real store

from sadk_lobby import config, rendezvous  # noqa: E402


def _free_udp_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start(owners=None, relay=True):
    config.RENDEZVOUS_PORT = _free_udp_port()
    config.RENDEZVOUS_BIND = "127.0.0.1"
    config.ADVERTISED_IP = "127.0.0.1"
    config.RELAY_ENABLED = relay
    config.RELAY_PORT_FIRST = 0
    owners = owners if owners is not None else {42: "127.0.0.1"}
    rendezvous.owner_ip = owners.get
    rendezvous.logged_in = lambda ip: ip == "127.0.0.1"
    rendezvous.start()


def _sock():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(3)
    return s


def _ask(sock, text, to=None):
    sock.sendto(text.encode(), to or ("127.0.0.1", config.RENDEZVOUS_PORT))
    data, _ = sock.recvfrom(2048)
    return data.decode()


def _ep(sock):
    host, port = sock.getsockname()
    return f"{host}:{port}"


def test_echo_says_where_the_sender_is():
    _start()
    try:
        s = _sock()
        assert _ask(s, "SADKU1 ECHO n1") == f"SADKU1 SEEN n1 {_ep(s)}"
    finally:
        rendezvous.stop()


def test_a_host_and_a_joiner_meet_and_their_datagrams_go_through_the_relay():
    _start()
    try:
        host, joiner = _sock(), _sock()
        assert _ask(host, "SADKU1 HOST 42 192.168.1.5:5479") == f"SADKU1 HOSTED 42 {_ep(host)}"
        joiner.sendto(b"SADKU1 MEET 42 abc 10.0.0.9:6000", ("127.0.0.1", config.RENDEZVOUS_PORT))
        to_joiner = joiner.recvfrom(2048)[0].decode().split()
        to_host = host.recvfrom(2048)[0].decode().split()
        assert to_joiner[:6] == ["SADKU1", "PEER", "42", "abc", _ep(host), "192.168.1.5:5479"], to_joiner
        assert to_host[:6] == ["SADKU1", "PEER", "42", "abc", _ep(joiner), "10.0.0.9:6000"], to_host
        relay, token = to_joiner[6], to_joiner[7]
        assert (relay, token) == (to_host[6], to_host[7]) and relay != "-"
        relay_ep = (relay.split(":")[0], int(relay.split(":")[1]))

        # both bind, then whatever one side sends reaches the other unchanged
        host.sendto(f"SADKU1 BIND {token}".encode(), relay_ep)
        joiner.sendto(f"SADKU1 BIND {token}".encode(), relay_ep)
        time.sleep(0.2)
        joiner.sendto(b"\x05connect", relay_ep)
        data, src = host.recvfrom(2048)
        assert (data, src) == (b"\x05connect", relay_ep)
        host.sendto(b"\x06accept", relay_ep)
        assert joiner.recvfrom(2048) == (b"\x06accept", relay_ep)

        # a stranger's datagrams to the relay go nowhere, nor a wrong token's bind
        stranger = _sock()
        stranger.sendto(b"SADKU1 BIND 0000", relay_ep)
        stranger.sendto(b"\x05spam", relay_ep)
        host.settimeout(0.3)
        try:
            host.recvfrom(2048)
            raise AssertionError("the stranger's datagram reached the host")
        except socket.timeout:
            pass
    finally:
        rendezvous.stop()


def test_only_the_owner_hosts_and_a_joiner_needs_a_host():
    _start(owners={42: "10.9.9.9"})
    try:
        s = _sock()
        s.sendto(b"SADKU1 HOST 42 -", ("127.0.0.1", config.RENDEZVOUS_PORT))
        s.settimeout(0.3)
        try:
            s.recvfrom(2048)
            raise AssertionError("a registration of another's game was answered")
        except socket.timeout:
            pass
        s.settimeout(3)
        assert _ask(s, "SADKU1 MEET 42 n2 -") == "SADKU1 REFUSED 42 n2 nohost"
    finally:
        rendezvous.stop()


def test_without_the_relay_the_peers_still_meet():
    _start(relay=False)
    try:
        host, joiner = _sock(), _sock()
        _ask(host, "SADKU1 HOST 42 -")
        reply = _ask(joiner, "SADKU1 MEET 42 n3 -").split()
        assert reply[6:] == ["-", "-"], reply
        assert rendezvous.relays() == []
    finally:
        rendezvous.stop()


def test_the_relay_takes_its_ports_from_its_range():
    _start()
    port = _free_udp_port()
    config.RELAY_PORT_FIRST = config.RELAY_PORT_LAST = port
    try:
        host, first, second = _sock(), _sock(), _sock()
        _ask(host, "SADKU1 HOST 42 -")
        assert _ask(first, "SADKU1 MEET 42 m1 -").split()[6] == f"127.0.0.1:{port}"
        host.recvfrom(2048)
        # the range is one port: the next pair meets without a relay
        assert _ask(second, "SADKU1 MEET 42 m2 -").split()[6:] == ["-", "-"]
    finally:
        config.RELAY_PORT_LAST = 7075 + config.RELAY_MAX_PAIRS - 1
        rendezvous.stop()


def test_a_pair_is_held_to_its_rate():
    config.RELAY_BYTES_PER_SECOND = 4000
    _start()
    try:
        host, joiner = _sock(), _sock()
        _ask(host, "SADKU1 HOST 42 -")
        joiner.sendto(b"SADKU1 MEET 42 n4 -", ("127.0.0.1", config.RENDEZVOUS_PORT))
        reply = joiner.recvfrom(2048)[0].decode().split()
        host.recvfrom(2048)
        relay_ep = (reply[6].split(":")[0], int(reply[6].split(":")[1]))
        for s in (host, joiner):
            s.sendto(f"SADKU1 BIND {reply[7]}".encode(), relay_ep)
        time.sleep(0.2)
        for _ in range(20):
            joiner.sendto(b"x" * 1000, relay_ep)
        host.settimeout(0.5)
        got = 0
        try:
            while True:
                got += len(host.recvfrom(2048)[0])
        except socket.timeout:
            pass
        assert 3000 <= got <= 5000, got
    finally:
        config.RELAY_BYTES_PER_SECOND = 256 * 1024
        rendezvous.stop()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
