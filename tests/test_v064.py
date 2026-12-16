"""0.6.4: as chaves dos envios cifrados (troca.gotit) vão pela nuvem cifrada, para todos os aparelhos com o mesmo cofre
(Windows e iPhone) usarem a mesma identidade de troca."""

import os
import shutil
import time

import pytest

from test_v062 import FAST, lib  # noqa: F401 - fixture


def _two_devices(lib, tmp_path):  # noqa: F811
    import nuvem
    import vault
    v, _ = vault.Vault.create(tmp_path / "a", "senha-do-cofre-longa", params=FAST)
    a = lib("a", v)
    b = lib("b")
    root = tmp_path / "iCloudDrive" / "Got It"
    root.parent.mkdir()
    nuvem.Sync(a, root).run()
    with pytest.raises(nuvem.NeedsVault) as exc:
        nuvem.Sync(b, root).run()
    bv = vault.Vault.load(exc.value.keyfile)
    assert bv.unlock_password("senha-do-cofre-longa")
    shutil.copyfile(exc.value.keyfile, vault.Vault.keyfile_in(b.data_dir))
    bv.keyfile = vault.Vault.keyfile_in(b.data_dir)
    b.attach_vault(bv)
    return a, b, root


def _exchange(st):
    import exchange_ui
    import exchange
    v = st.vault
    return exchange.Exchange(exchange_ui.APP, v.vault_id, st.data_dir / exchange_ui.STORE_NAME,
                             seal=lambda x: v.seal_blob(x, "troca"), unseal=lambda x: v.open_blob(x, "troca"))


def _card(app="prumo", vid="00112233445566778899aabbccddeeff"):
    import envelope
    return envelope.Identity.new().card(app, vid)


def test_exchange_keys_travel_with_the_sealed_cloud(lib, tmp_path):  # noqa: F811
    import nuvem
    a, b, root = _two_devices(lib, tmp_path)
    ea = _exchange(a)
    prumo = _card()
    ea.connect(prumo)
    r = nuvem.Sync(a, root).run()
    assert not r.exchange_changed
    cloud = root / "troca.gotit"
    assert cloud.is_file() and b"prumo" not in cloud.read_bytes()      # selado pelo cofre
    r = nuvem.Sync(b, root).run()
    assert r.exchange_changed
    eb = _exchange(b)
    assert eb.my_card() == ea.my_card()                                  # a mesma identidade
    assert eb.partner("prumo")["vault_id"] == prumo["vault_id"]
    # Desconectar em B (gravado depois) vale para A também.
    time.sleep(0.02)
    eb.disconnect(eb.partner("prumo"))
    os.utime(b.data_dir / "troca.gotit")
    nuvem.Sync(b, root).run()
    r = nuvem.Sync(a, root).run()
    assert r.exchange_changed
    assert _exchange(a).partner("prumo") is None


def test_two_identities_converge_to_the_cloud_one(lib, tmp_path):  # noqa: F811
    import nuvem
    a, b, root = _two_devices(lib, tmp_path)
    ea, eb = _exchange(a), _exchange(b)
    ea.connect(_card())
    eb.connect(_card(vid="ffeeddccbbaa99887766554433221100"))
    assert ea.my_card() != eb.my_card()
    nuvem.Sync(a, root).run()                    # a nuvem fica com as chaves de A
    r = nuvem.Sync(b, root).run()
    assert r.exchange_changed
    eb = _exchange(b)
    assert eb.my_card() == ea.my_card()
    assert {p["vault_id"] for p in eb.identity.partners} == {"00112233445566778899aabbccddeeff",
                                                             "ffeeddccbbaa99887766554433221100"}
    nuvem.Sync(a, root).run()
    assert len(_exchange(a).identity.partners) == 2


def test_merge_keeps_cloud_keys_and_latest_pairing():
    import envelope
    import nuvem
    cloud, local = envelope.Identity.new(), envelope.Identity.new()
    c = _card()
    cloud.add_partner(c)
    cloud.partners[0]["paired"] = 10
    local.add_partner(c)
    local.partners[0]["paired"] = 20
    m = nuvem.merge_identities(cloud, local)
    assert m.kx_private == cloud.kx_private and len(m.partners) == 1 and m.partners[0]["paired"] == 20
