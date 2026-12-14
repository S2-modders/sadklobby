# Rendezvous and relay for the remake's UDP matches

The remake (sadk-remake) plays its matches over UDP (`docs/remake/multiplayer.md` §2 there). For a lobby game a joiner tries three
ways to the host, the first that connects wins (§3 there):

1. **Direct**: the address the game's 170 descriptor carries (the host's address as the lobby sees it, with the game port the host
   mapped on its router by UPnP or forwarded by hand).
2. **Hole punching**: both sides learn the other's outside address from this module and send to each other at once from their game
   sockets until one datagram gets through; works through the common NATs, not between two symmetric ones.
3. **Relay**: the datagrams go through a socket of this module for the pair.

`sadk_lobby/rendezvous.py`, started with the server; the original game never speaks it (its matches are TinCat over TCP: the
host bridge, `bridge-protocol.md`, is theirs).

## Messages

One UDP socket, `config.RENDEZVOUS_PORT` (7074); one ASCII datagram per message, `SADKU1 <verb> ...`. `<locals>` is a
comma-separated list of `ip:port`, a side's own network addresses (two players behind one NAT reach each other there), or `-`.

| From | Datagram | Answer |
|---|---|---|
| anyone | `ECHO <nonce>` | `SEEN <nonce> <ip:port>`: the sender's address as seen from here |
| a host's game socket, every few seconds while its room is open | `HOST <game id> <locals>` | `HOSTED <game id> <ip:port>`; nothing when the sender is not the game's owner |
| a joiner's game socket | `MEET <game id> <nonce> <locals>` | to the joiner `PEER <game id> <nonce> <host's address> <host's locals> <relay> <token>`, to the host `PEER <game id> <nonce> <joiner's address> <joiner's locals> <relay> <token>`; or `REFUSED <game id> <nonce> login\|nohost` |

`<relay>` is `ip:port` of a relay socket made for the pair, `-` when the relay is off (`SADK_RELAY=0`) or full. Its port comes from
`config.RELAY_PORT_FIRST`..`RELAY_PORT_LAST` (7075–7138, one per pair), so a server behind a router forwards UDP 7074–7138.

**Who may use it.** A `HOST` counts only from the IP of the lobby connection that owns the game (`registry.games`); a `MEET` only
from the IP of a logged-in lobby connection. A host's registration lasts 30 s without a new `HOST`.

## Relay

A relay socket serves one pair. Each side first sends `SADKU1 BIND <token>` to it from its game socket, which also opens its NAT for
the relay's datagrams; the relay tells the sides apart by their IPs. From then on every other datagram from one side goes to the
other unchanged, so the remake's UDP link (LiteNetLib) runs over it as over a direct path. Limits (`config.py`): 64 pairs at once,
8 per game, 256 KiB/s per pair (a lockstep needs a few kB/s; a map or mod transfer more, which is slower relayed), closed after
60 s without traffic.

## Tests

`tests/test_rendezvous.py`: the echo, the owner check, a meeting and a pair relayed both ways (a stranger's datagrams and a wrong
token go nowhere), the meeting without the relay, the rate limit.
