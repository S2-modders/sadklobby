"""
Rendezvous and relay for the remake's UDP matches (sadk-remake docs/remake/multiplayer.md §3; docs/rendezvous-protocol.md).

The remake plays its matches over UDP. A host tries to be reachable directly (UPnP or a forwarded port); for a lobby game a joiner
that cannot reach it directly punches through both NATs with the help of this module, and when that fails too, its datagrams go
through a relay here. Only lobby games: a joiner must be logged in, and a host must be the owner of the game it registers.

One UDP socket (config.RENDEZVOUS_PORT), one ASCII datagram per message, "SADKU1 <verb> ...":
  ECHO <nonce>                       -> SEEN <nonce> <ip:port>                 the sender's address as seen from here (STUN-like)
  HOST <game id> <locals>            -> HOSTED <game id> <ip:port>             a host registers (and keeps registering) its socket
  MEET <game id> <nonce> <locals>    -> PEER <game id> <nonce> <host's outside> <host's locals> <relay> <token>  to the joiner,
                                        PEER <game id> <nonce> <joiner's outside> <joiner's locals> <relay> <token>  to the host,
                                        or REFUSED <game id> <nonce> <reason>
<locals> is a comma-separated list of ip:port (the sides' own network addresses, for two players behind one NAT) or "-"; <relay> is
ip:port of a relay socket for the pair, or "-" when the relay is off or full.

A relay socket serves one pair: each side sends "SADKU1 BIND <token>" to it from its game socket first (so its NAT lets the relay's
datagrams in), then every other datagram from one side goes to the other unchanged, so the remake's UDP link runs over it as over a
direct path. Rate-limited per pair, closed after config.RELAY_IDLE_SECONDS without traffic.
"""
import secrets
import selectors
import socket
import threading
import time

from . import config, registry
from .log import log

PREFIX = b"SADKU1 "
MAX_DATAGRAM = 2048
HOST_TTL = 30.0               # a host's registration lasts this long without a new HOST

_lock = threading.Lock()
_hosts = {}                   # game id -> (outside (ip, port), locals text, time)
_pairs = {}                   # relay socket -> Pair
_selector = None
_main = None
_stop = threading.Event()
_thread = None

# who may use the rendezvous; replaced in tests
owner_ip = None               # game id -> the IP of the lobby connection that owns the game, or None
logged_in = None              # ip -> whether a logged-in lobby connection comes from it


class Pair:
    def __init__(self, sock, token, game_id, host_ip, joiner_ip):
        self.sock, self.token, self.game_id = sock, token, game_id
        self.host_ip, self.joiner_ip = host_ip, joiner_ip
        self.host = None           # the host's endpoint at this socket, from its BIND
        self.joiner = None
        self.last = time.monotonic()
        self.allowance = float(config.RELAY_BYTES_PER_SECOND)
        self.stamp = time.monotonic()
        self.forwarded = 0

    def admit(self, size):
        """The token bucket: whether `size` more bytes may pass now."""
        now = time.monotonic()
        rate = float(config.RELAY_BYTES_PER_SECOND)
        self.allowance = min(rate, self.allowance + (now - self.stamp) * rate)
        self.stamp = now
        if self.allowance < size:
            return False
        self.allowance -= size
        return True


def _default_owner_ip(game_id):
    from . import dispatch
    game = registry.games.get(game_id)
    if game is None:
        return None
    owners = dispatch._find_live(lambda c: c.id == game.get("_owner"))
    return owners[0].addr[0] if owners else None


def _default_logged_in(ip):
    from . import dispatch
    return bool(dispatch._find_live(lambda c: getattr(c, "logged_in", False) and c.addr[0] == ip))


def _endpoint(ep):
    return f"{ep[0]}:{ep[1]}"


def _valid_locals(text):
    if text == "-":
        return True
    for part in text.split(",")[:8]:
        ip, _, port = part.rpartition(":")
        try:
            socket.inet_aton(ip)
            if not 0 < int(port) < 65536:
                return False
        except (OSError, ValueError):
            return False
    return True


def _send(sock, text, to):
    try:
        sock.sendto(text.encode("ascii"), to)
    except OSError as e:
        log(f"  [RV] send to {_endpoint(to)} failed: {e}")


def _handle(data, src):
    words = data[len(PREFIX):].decode("ascii", "replace").split()
    if not words:
        return
    verb, args = words[0], words[1:]
    if verb == "ECHO" and len(args) == 1:
        _send(_main, f"SADKU1 SEEN {args[0]} {_endpoint(src)}", src)
    elif verb == "HOST" and len(args) == 2 and args[0].isdigit() and _valid_locals(args[1]):
        gid = int(args[0])
        if (owner_ip or _default_owner_ip)(gid) != src[0]:
            log(f"  [RV] HOST {gid} from {_endpoint(src)} refused: not the game's owner")
            return
        with _lock:
            fresh = gid not in _hosts or _hosts[gid][0] != src
            _hosts[gid] = (src, args[1], time.monotonic())
        if fresh:
            log(f"  [RV] game {gid} hosted at {_endpoint(src)} (locals {args[1]})")
        _send(_main, f"SADKU1 HOSTED {gid} {_endpoint(src)}", src)
    elif verb == "MEET" and len(args) == 3 and args[0].isdigit() and _valid_locals(args[2]):
        gid, nonce, locals_ = int(args[0]), args[1][:32], args[2]
        if not (logged_in or _default_logged_in)(src[0]):
            _send(_main, f"SADKU1 REFUSED {gid} {nonce} login", src)
            return
        with _lock:
            host = _hosts.get(gid)
        if host is None or time.monotonic() - host[2] > HOST_TTL:
            _send(_main, f"SADKU1 REFUSED {gid} {nonce} nohost", src)
            return
        relay, token = _allocate(gid, host[0][0], src[0])
        relay_text = f"{config.ADVERTISED_IP}:{relay}" if relay else "-"
        log(f"  [RV] game {gid}: {_endpoint(src)} meets the host at {_endpoint(host[0])}, relay {relay_text}")
        _send(_main, f"SADKU1 PEER {gid} {nonce} {_endpoint(host[0])} {host[1]} {relay_text} {token}", src)
        _send(_main, f"SADKU1 PEER {gid} {nonce} {_endpoint(src)} {locals_} {relay_text} {token}", host[0])


def _allocate(game_id, host_ip, joiner_ip):
    """A relay socket for the pair, or (None, "-") when the relay is off or full."""
    if not config.RELAY_ENABLED:
        return None, "-"
    with _lock:
        if len(_pairs) >= config.RELAY_MAX_PAIRS or sum(1 for p in _pairs.values() if p.game_id == game_id) >= config.RELAY_MAX_PAIRS_PER_GAME:
            return None, "-"
        sock = _bind_relay()
        if sock is None:
            return None, "-"
        sock.setblocking(False)
        token = secrets.token_hex(8)
        _pairs[sock] = Pair(sock, token, game_id, host_ip, joiner_ip)
        _selector.register(sock, selectors.EVENT_READ)
        return sock.getsockname()[1], token


def _bind_relay():
    """A socket on a free port of the relay's range (forwarded on the server's router), or None when every one is taken."""
    first = config.RELAY_PORT_FIRST
    for port in range(first, config.RELAY_PORT_LAST + 1) if first else [0]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((config.RENDEZVOUS_BIND, port))
            return sock
        except OSError:
            sock.close()
    return None


def _relay(pair, data, src):
    pair.last = time.monotonic()
    if data.startswith(PREFIX + b"BIND "):
        if data[len(PREFIX) + 5:].strip().decode("ascii", "replace") != pair.token:
            return
        # the side is told by its address: the host's IP, else the joiner's (two players behind one NAT do not need the relay)
        if src[0] == pair.host_ip and pair.host is None and src != pair.joiner:
            pair.host = src
        elif src[0] == pair.joiner_ip and pair.joiner is None and src != pair.host:
            pair.joiner = src
        return
    to = pair.joiner if src == pair.host else pair.host if src == pair.joiner else None
    if to is None or not pair.admit(len(data)):
        return
    try:
        pair.sock.sendto(data, to)
        pair.forwarded += len(data)
    except OSError:
        pass


def _close(pair):
    _selector.unregister(pair.sock)
    pair.sock.close()
    log(f"  [RV] relay for game {pair.game_id} closed after {pair.forwarded} bytes")


def _loop():
    last_sweep = time.monotonic()
    while not _stop.is_set():
        for key, _ in _selector.select(timeout=0.5):
            sock = key.fileobj
            try:
                data, src = sock.recvfrom(MAX_DATAGRAM)
            except (BlockingIOError, ConnectionResetError, OSError):
                continue
            if sock is _main:
                if data.startswith(PREFIX):
                    try:
                        _handle(data, src)
                    except Exception as e:  # noqa: BLE001 - one bad datagram must not end the service
                        log(f"  [RV] {_endpoint(src)}: {e}")
            else:
                with _lock:
                    pair = _pairs.get(sock)
                if pair is not None:
                    _relay(pair, data, src)
        now = time.monotonic()
        if now - last_sweep > 1.0:
            last_sweep = now
            with _lock:
                idle = [p for p in _pairs.values() if now - p.last > config.RELAY_IDLE_SECONDS]
                for p in idle:
                    del _pairs[p.sock]
                for gid in [g for g, h in _hosts.items() if now - h[2] > HOST_TTL]:
                    del _hosts[gid]
            for p in idle:
                _close(p)


def start():
    """Opens the rendezvous socket and its thread (and the relay sockets as pairs meet)."""
    global _selector, _main, _thread
    _stop.clear()
    _selector = selectors.DefaultSelector()
    _main = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    _main.bind((config.RENDEZVOUS_BIND, config.RENDEZVOUS_PORT))
    _main.setblocking(False)
    _selector.register(_main, selectors.EVENT_READ)
    _thread = threading.Thread(target=_loop, name="rendezvous", daemon=True)
    _thread.start()
    log(f"  rendezvous on UDP {config.RENDEZVOUS_PORT} (relay {'on' if config.RELAY_ENABLED else 'off'})")


def stop():
    """Ends the thread and closes every socket (tests)."""
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=2)
    with _lock:
        for p in list(_pairs.values()):
            _selector.unregister(p.sock)
            p.sock.close()
        _pairs.clear()
        _hosts.clear()
    if _main is not None:
        _selector.unregister(_main)
        _main.close()


def relays():
    """The open relay pairs (tests and the log)."""
    with _lock:
        return list(_pairs.values())
