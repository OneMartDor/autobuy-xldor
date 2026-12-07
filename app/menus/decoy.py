"""
Menu Decoy Manager
==================
Kelola decoy_data/*.json via CLI.
"""

import json
import os

from app.service.auth import AuthInstance
from app.util import ensure_api_key
from app.menus.util import clear_screen, pause

WIDTH = 58

def _hdr(title: str):
    print("=" * WIDTH)
    print(f"  {title}")
    print("=" * WIDTH)

def _sep():
    print("─" * WIDTH)


def _decoy_manager_menu():
    """Menu Decoy Manager — edit decoy data via CLI."""
    from app.service.decoy_manager import DECOY_SLOTS, load_slot, save_slot, validate_data
    from app.client.engsel import get_family, get_package_details

    # Butuh auth untuk fetch API
    api_key = ensure_api_key()
    tokens  = AuthInstance.get_active_tokens()
    if not tokens:
        print("  ❌ Tidak ada token aktif. Login dulu.")
        pause()
        return

    while True:
        clear_screen(); _hdr("🎭 Decoy Manager")
        print("  Kelola decoy data untuk penyamaran transaksi.\n")

        # Tampilkan semua slot
        for slot, desc in DECOY_SLOTS.items():
            data = load_slot(slot)
            if data:
                opt_name = data.get("option_name", "?")
                price = data.get("price", 0)
                print(f"  {slot:20s} → {opt_name} (Rp {price:,})")
            else:
                print(f"  {slot:20s} → (kosong)")

        print()
        _sep()
        print("  Pilih slot decoy untuk diedit  |  0 = kembali")
        _sep()

        slot_keys = list(DECOY_SLOTS.keys())
        for i, s in enumerate(slot_keys):
            print(f"  {i+1}. {s}")
        print()

        r = input("  Pilihan: ").strip()
        if r == "0": return

        if not r.isdigit() or not (1 <= int(r) <= len(slot_keys)):
            print("  ❌ Tidak valid."); pause(); continue

        slot = slot_keys[int(r) - 1]
        _edit_decoy_slot(slot, api_key, tokens)


def _edit_decoy_slot(slot: str, api_key: str, tokens: dict):
    """Edit satu slot decoy — cari via family code, pilih paket."""
    from app.service.decoy_manager import load_slot, save_slot, validate_data
    from app.client.engsel import get_family, get_package_details

    while True:
        clear_screen(); _hdr(f"🎭 Edit Decoy — {slot}")

        current = load_slot(slot)
        if current:
            print("  Data sekarang:")
            for k, v in current.items():
                print(f"    {k}: {v}")
        else:
            print("  (kosong)")

        print()
        _sep()
        print("  1. Cari paket via family code")
        print("  2. Input manual (JSON)")
        print("  3. Reset ke default")
        print("  0. Kembali")
        _sep()
        c = input("  Pilihan: ").strip()

        if c == "0": return

        elif c == "1":
            # Cari via family code
            fc = input("  Family code: ").strip()
            if not fc:
                continue

            print("  Mencari paket...")
            try:
                family = get_family(api_key, tokens, fc)
                if not family:
                    print("  ❌ Family tidak ditemukan."); pause(); continue

                # get_family return res["data"] — struktur:
                # {
                #   "package_family": {"name": "...", ...},
                #   "package_variants": [
                #     {
                #       "package_variant_code": "...",
                #       "name": "...",
                #       "package_options": [
                #         {"option_name": "...", "order": 1, "price": ...},
                #         ...
                #       ]
                #     }
                #   ]
                # }
                pkg_family = family.get("package_family", {})
                family_name = pkg_family.get("name", "?")

                print(f"  Family: {family_name}")
                variants = family.get("package_variants", [])

                # Kumpulkan semua options dari semua variants
                all_options = []
                for v in variants:
                    vcode = v.get("package_variant_code", "")
                    vname = v.get("name", "")
                    for o in v.get("package_options", []):
                        all_options.append({
                            "variant_code": vcode,
                            "variant_name": vname,
                            "option_name": o.get("name", "?"),
                            "order": o.get("order", 1),
                            "price": o.get("price", 0),
                            "is_enterprise": False,
                            "migration_type": "NONE",
                            "family_code": fc,
                            "family_name": family_name,
                        })

                if not all_options:
                    print("  ❌ Tidak ada paket di family ini."); pause(); continue

                # Tampilkan semua options
                print()
                for i, o in enumerate(all_options):
                    print(f"  {i+1}. {o['option_name']}  (Rp {o['price']:,})")
                print()
                _sep()
                print("  Pilih nomor paket  |  0 = batal")
                _sep()

                r = input("  Pilihan: ").strip()
                if r == "0": continue
                if not r.isdigit() or not (1 <= int(r) <= len(all_options)):
                    print("  ❌ Tidak valid."); pause(); continue

                chosen = all_options[int(r) - 1]

                # Simpan ke decoy slot
                data = {
                    "family_name": chosen["family_name"],
                    "family_code": chosen["family_code"],
                    "is_enterprise": chosen["is_enterprise"],
                    "migration_type": chosen["migration_type"],
                    "variant_code": chosen["variant_code"],
                    "option_name": chosen["option_name"],
                    "order": chosen["order"],
                    "price": chosen["price"],
                }

                errors = validate_data(data)
                if errors:
                    print(f"  ❌ Data tidak valid: {', '.join(errors)}")
                    pause()
                    continue

                if save_slot(slot, data):
                    print(f"  ✅ Decoy '{slot}' diupdate:")
                    print(f"     {data['option_name']} (Rp {data['price']:,})")
                else:
                    print("  ❌ Gagal simpan.")
                pause()

            except Exception as e:
                print(f"  ❌ Error: {e}")
                pause()

        elif c == "2":
            # Input manual JSON
            print("  Paste JSON (satu line):")
            raw = input("  JSON: ").strip()
            try:
                data = json.loads(raw)
                errors = validate_data(data)
                if errors:
                    print(f"  ❌ Data tidak valid: {', '.join(errors)}")
                    pause()
                    continue
                if save_slot(slot, data):
                    print(f"  ✅ Decoy '{slot}' diupdate.")
                else:
                    print("  ❌ Gagal simpan.")
                pause()
            except json.JSONDecodeError as e:
                print(f"  ❌ JSON tidak valid: {e}")
                pause()

        elif c == "3":
            # Reset — hapus file
            from app.service.decoy_manager import _path
            p = _path(slot)
            if os.path.exists(p):
                os.remove(p)
                print(f"  ✅ Decoy '{slot}' direset.")
            else:
                print("  (sudah kosong)")
            pause()
