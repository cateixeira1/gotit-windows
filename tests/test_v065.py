"""0.6.5: decisões do Caio na auditoria de 16/12 (A-6): uma desconexão do Prumo vale contra a nuvem."""

import os
import time

from test_v062 import FAST, lib  # noqa: F401 - fixture
from test_v064 import _card, _exchange, _two_devices


def test_old_copy_put_back_in_the_cloud_does_not_reconnect(lib, tmp_path):  # noqa: F811
    import nuvem
    a, b, root = _two_devices(lib, tmp_path)
    ea = _exchange(a)
    ea.connect(_card())
    nuvem.Sync(a, root).run()
    nuvem.Sync(b, root).run()
    cloud = root / "troca.gotit"
    old = cloud.read_bytes()                                     # quem tem a conta guarda esta cópia
    ea = _exchange(a)
    ea.disconnect(ea.partner("prumo"))
    nuvem.Sync(a, root).run()
    nuvem.Sync(b, root).run()
    assert _exchange(b).partner("prumo") is None
    # a cópia antiga volta à nuvem, com data nova
    cloud.write_bytes(old)
    future = time.time() + 3600
    os.utime(cloud, (future, future))
    for st in (a, b):
        nuvem.Sync(st, root).run()
        assert _exchange(st).partner("prumo") is None
    # e a nuvem volta a ter a desconexão
    import envelope
    ident = envelope.Identity.from_bytes(a.vault.open_blob(cloud.read_bytes(), "troca"))
    assert ident.partner("00112233445566778899aabbccddeeff") is None and ident.removed


def test_reconnecting_after_a_disconnection_wins(lib, tmp_path):  # noqa: F811
    import nuvem
    a, b, root = _two_devices(lib, tmp_path)
    ea = _exchange(a)
    ea.connect(_card())
    nuvem.Sync(a, root).run()
    nuvem.Sync(b, root).run()
    eb = _exchange(b)
    eb.disconnect(eb.partner("prumo"))
    nuvem.Sync(b, root).run()
    nuvem.Sync(a, root).run()
    assert _exchange(a).partner("prumo") is None
    ea = _exchange(a)
    ea.connect(_card())                                          # conectar de novo, de propósito
    nuvem.Sync(a, root).run()
    nuvem.Sync(b, root).run()
    assert _exchange(b).partner("prumo") is not None


def test_merge_rules_and_clock_behind():
    import envelope
    vid = "00112233445566778899aabbccddeeff"
    x = envelope.Identity.new()
    x.add_partner(_card())
    x.partners[0]["paired"] = 2_000_000_000                       # pareado com o relógio adiantado
    old = envelope.Identity.from_bytes(x.to_bytes())
    x.remove_partner(vid, "prumo")
    assert x.removed[0]["at"] > 2_000_000_000                       # a desconexão fica depois do pareamento
    m = envelope.Identity.merge(old, x)
    assert m.partner(vid) is None and m.kx_private == old.kx_private
    assert envelope.Identity.merge(x, old).partner(vid) is None
    x.add_partner(_card())
    assert x.partners[0]["paired"] > 2_000_000_000 and not x.removed
    assert envelope.Identity.merge(old, x).partner(vid) is not None


def test_old_records_keep_their_bytes_and_bad_removals_are_refused():
    import json
    import pytest
    import envelope
    x = envelope.Identity.new()
    x.add_partner(_card())
    raw = x.to_bytes()
    assert b"removed" not in raw and envelope.Identity.from_bytes(raw).to_bytes() == raw
    d = json.loads(raw)
    d["removed"] = [{"vault_id": "../x", "app": "prumo", "at": 1}]
    with pytest.raises(envelope.EnvelopeError):
        envelope.Identity.from_bytes(json.dumps(d).encode())
