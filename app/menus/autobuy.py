"""
Menu Auto Buy
"""

import os, json, copy, time
from typing import Optional
from app.menus.util import clear_screen, pause
from app.service.autobuy import AutoBuyInstance, PAYMENT_METHODS
from app.service.auth import AuthInstance
from app.client.engsel import get_family

W = 58
PRESET_FILE = os.path.join(os.path.dirname(__file__), "..", "data", "preset_packages.json")
LOG_FILE = "autobuy.log"

def _sep(): print("─" * W)
def _hdr(t): print("=" * W); print(f"  {t}"); print("=" * W)

def _int(prompt, default):
    r = input(f"  {prompt} [{default}]: ").strip()
    try: return int(r) if r else default
    except ValueError: return default

def _fmt_mb(mb: float) -> str:
    if mb >= 1024: return f"{mb/1024:.2f} GB"
    return f"{mb:.0f} MB"

def _load_presets():
    try:
        with open(PRESET_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

def _save_presets(presets: list):
    os.makedirs(os.path.dirname(PRESET_FILE), exist_ok=True)
    with open(PRESET_FILE, "w", encoding="utf-8") as f:
        json.dump(presets, f, indent=4, ensure_ascii=False)

def _parse_multi(raw: str, max_n: int):
    raw = raw.strip().lower()
    if raw in ("a", "semua"):
        return list(range(max_n))
    result = []
    for tok in raw.split():
        if tok.isdigit() and 1 <= int(tok) <= max_n:
            idx = int(tok) - 1
            if idx not in result:
                result.append(idx)
    return result

def _pick_method(current="balance") -> str:
    methods = list(PAYMENT_METHODS.items())
    print("\n  Metode pembayaran:")
    for i, (k, label) in enumerate(methods):
        mark = " ◀" if k == current else ""
        print(f"    {i+1}. {label}{mark}")
    r = input(f"  Pilih [1-{len(methods)}, Enter=skip]: ").strip()
    if r.isdigit() and 1 <= int(r) <= len(methods):
        return methods[int(r)-1][0]
    return current

# ── Preset ────────────────────────────────────────────────────────

def _presets_menu():
    while True:
        clear_screen()
        presets = _load_presets()
        _hdr("📦 Kelola Preset Paket")
        if not presets:
            print("  (belum ada preset)")
        else:
            for i, p in enumerate(presets):
                print(f"  {i+1}. {p['label']}")
        print()
        _sep()
        print("  1. Tambah preset via family code")
        print("  2. Hapus preset")
        print("  0. Kembali")
        _sep()
        c = input("  Pilihan: ").strip()
        if c == "0": break
        elif c == "1": _add_to_preset()
        elif c == "2":
            if not presets: print("  Tidak ada preset."); pause(); continue
            clear_screen(); _hdr("Hapus Preset")
            for i, p in enumerate(presets):
                print(f"  {i+1}. {p['label']}")
            print(); _sep()
            print("  contoh  1 3  |  A = semua  |  0 = batal")
            _sep()
            r = input("  Pilih: ").strip()
            if r == "0": continue
            idxs = sorted(_parse_multi(r, len(presets)), reverse=True)
            for idx in idxs:
                print(f"  ✅ '{presets.pop(idx)['label']}' dihapus.")
            _save_presets(presets); pause()
        else:
            print("  ❌ Tidak valid."); pause()

def _add_to_preset():
    active = AuthInstance.get_active_user()
    if not active:
        print("  ❌ Tidak ada akun aktif."); pause(); return
    fc = input("  Family code: ").strip()
    if not fc: return
    print("  Mengambil data...")
    data = get_family(AuthInstance.api_key, active["tokens"], fc)
    if not data:
        print("  ❌ Tidak ditemukan."); pause(); return

    fname    = data["package_family"]["name"]
    variants = data["package_variants"]
    clear_screen(); _hdr(fname)
    print(f"  Code: {fc}"); _sep()

    numbered = []
    n = 1
    presets = _load_presets()
    existing = {(p["family_code"], p["order"]) for p in presets}

    for v in variants:
        vname = v["name"]; vcode = v["package_variant_code"]
        print(f"  [{vname}]")
        for opt in v["package_options"]:
            bnames = [b["name"] for b in opt.get("benefits", [])
                      if b.get("data_type") == "DATA" and b.get("name")]
            mark = " ✅" if (fc, opt["order"]) in existing else ""
            print(f"    {n}. {opt['name']}  Rp{opt['price']:,}{mark}")
            numbered.append({
                "label": opt["name"], "family_code": fc,
                "family_name": fname, "variant_code": vcode,
                "variant_name": vname, "option_name": opt["name"],
                "order": opt["order"], "is_enterprise": False,
                "benefit_names": bnames, "price": opt.get("price", 0),
            })
            n += 1
        print()

    _sep()
    print("  contoh  1 3 4  |  A = semua  |  0 = batal")
    _sep()
    r = input("  Pilih: ").strip()
    if r == "0": return
    idxs = _parse_multi(r, len(numbered))
    added = 0
    for idx in idxs:
        pkg = numbered[idx]
        key = (pkg["family_code"], pkg["order"])
        if key in existing:
            print(f"  ⚠ '{pkg['label']}' sudah ada, skip."); continue
        presets.append(pkg); existing.add(key); added += 1
    if added:
        _save_presets(presets)
        print(f"\n  ✅ {added} paket ditambahkan ke preset.")
    pause()

# ── Kelola paket ─────────────────────────────────────────────────

def _packages_menu(number: int):
    while True:
        clear_screen()
        entry = AutoBuyInstance.get_by_number(number)
        if not entry: break
        presets = _load_presets()

        _hdr(f"Paket Auto Buy — {number}")
        pkgs = entry.get("packages", [])

        if not pkgs:
            print("  (belum ada paket)")
        else:
            for i, p in enumerate(pkgs):
                pkg_max = p.get("max_buy", 3)
                pkg_count = p.get("buy_count", 0)
                if pkg_max == 0:
                    status_str = "nonaktif"
                else:
                    status_str = f"maks {pkg_max}x, sudah {pkg_count}x"
                print(f"  {i+1}. {p.get('option_name','?')}  ({status_str})")
        print()
        _sep()
        print("  1. Tambah dari preset")
        print("  2. Tambah via family code")
        print("  3. Hapus paket")
        print("  4. Atur batas beli per paket")
        print("  0. Selesai")
        _sep()
        c = input("  Pilihan: ").strip()

        if c == "0": break
        elif c == "1":
            if not presets:
                print("  Belum ada preset. Tambah dulu via menu Kelola Preset (9).")
                pause(); continue
            clear_screen(); _hdr("Tambah dari Preset")
            for i, p in enumerate(presets):
                already = any(x.get("family_code") == p["family_code"] and
                              x.get("order") == p["order"]
                              for x in pkgs)
                mark = " ✅" if already else ""
                print(f"  {i+1}. {p['label']}{mark}")
            print(); _sep()
            print("  contoh  1 3 4  |  A = semua  |  0 = batal")
            _sep()
            r = input("  Pilih: ").strip()
            if r == "0": continue
            idxs = _parse_multi(r, len(presets))
            added = sum(1 for idx in idxs if AutoBuyInstance.add_package(number, presets[idx]))
            print(f"\n  {added} paket ditambahkan."); pause()

        elif c == "2":
            _add_via_family(number)

        elif c == "3":
            if not pkgs: print("  Tidak ada paket."); pause(); continue
            clear_screen(); _hdr(f"Hapus Paket — {number}")
            for i, p in enumerate(pkgs):
                print(f"  {i+1}. {p.get('option_name','?')}")
            print(); _sep()
            print("  contoh  1 3  |  A = semua  |  0 = batal")
            _sep()
            r = input("  Pilih: ").strip()
            if r == "0": continue
            idxs = sorted(_parse_multi(r, len(pkgs)), reverse=True)
            for idx in idxs: AutoBuyInstance.remove_package(number, idx)
            print(f"\n  {len(idxs)} paket dihapus."); pause()

        elif c == "4":
            if not pkgs: print("  Tidak ada paket."); pause(); continue
            # Loop — stay di menu atur batas beli sampai pilih 0
            while True:
                clear_screen(); _hdr(f"Atur Batas Beli — {number}")
                print("  Tentukan berapa kali maksimal tiap paket bisa dibeli.")
                print("  Shortcut: ketik '<nomor> <batas>' langsung, contoh: 3 5\n")
                for i, p in enumerate(pkgs):
                    pkg_max = p.get("max_buy", 3)
                    pkg_count = p.get("buy_count", 0)
                    if pkg_max == 0:
                        status_str = "nonaktif"
                    else:
                        status_str = f"maks {pkg_max}x, sudah {pkg_count}x"
                    print(f"  {i+1}. {p.get('option_name','?')}  ({status_str})")
                print(); _sep()
                print("  Pilih nomor paket  |  <nomor> <batas> = shortcut")
                print("  R = reset semua counter  |  R<n> = reset counter paket n  |  0 = kembali")
                _sep()
                r = input("  Pilihan: ").strip()
                if r == "0": break

                # Reset semua counter
                if r.upper() == "R":
                    AutoBuyInstance.reset_package_buy_count(number)
                    print("  ✅ Semua counter direset.")
                    pause()
                    continue

                # Reset counter satu paket: "R1", "R2", dst
                if r.upper().startswith("R") and r[1:].isdigit():
                    idx = int(r[1:]) - 1
                    if 0 <= idx < len(pkgs):
                        AutoBuyInstance.reset_package_buy_count(number, idx)
                        print(f"  ✅ Counter {pkgs[idx].get('option_name','?')} direset.")
                    else:
                        print("  ❌ Nomor tidak valid.")
                    pause()
                    continue

                # Shortcut: "<nomor> <batas>"
                parts = r.split()
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    idx = int(parts[0]) - 1
                    new_max = int(parts[1])
                    if not (0 <= idx < len(pkgs)):
                        print("  ❌ Nomor paket tidak valid."); pause(); continue
                    AutoBuyInstance.update_package_max_buy(number, idx, new_max)
                    pkg_name = pkgs[idx].get('option_name','?')
                    if new_max == 0:
                        print(f"  ✅ {pkg_name} dinonaktifkan")
                    else:
                        print(f"  ✅ {pkg_name} → maks {new_max}x")
                    pause()
                    continue

                # Edit biasa
                if not r.isdigit() or not (1 <= int(r) <= len(pkgs)):
                    print("  ❌ Tidak valid."); pause(); continue
                idx = int(r) - 1
                pkg = pkgs[idx]
                print(f"\n  Paket: {pkg.get('option_name','?')}")
                current = pkg.get("max_buy", 3)
                if current == 0:
                    print(f"  Batas sekarang: nonaktif")
                else:
                    print(f"  Batas sekarang: {current}x")
                new_max = input("  Batas baru (0 = nonaktif, kosong = batal): ").strip()
                if new_max == "":
                    continue
                if not new_max.isdigit():
                    print("  ❌ Harus angka."); pause(); continue
                AutoBuyInstance.update_package_max_buy(number, idx, int(new_max))
                if int(new_max) == 0:
                    print(f"  ✅ Paket dinonaktifkan")
                else:
                    print(f"  ✅ Batas → {new_max}x per sesi")
                pause()
        else:
            print("  ❌ Tidak valid."); pause()

def _add_via_family(number: int):
    AuthInstance.set_active_user(number)
    active = AuthInstance.get_active_user()
    if not active:
        print("  ❌ Gagal ambil token."); pause(); return
    fc = input("  Family code: ").strip()
    if not fc: return
    print("  Mengambil data...")
    data = get_family(AuthInstance.api_key, active["tokens"], fc)
    if not data:
        print("  ❌ Tidak ditemukan."); pause(); return

    fname = data["package_family"]["name"]
    variants = data["package_variants"]
    clear_screen(); _hdr(fname)
    print(f"  Code: {fc}"); _sep()

    numbered = []
    n = 1
    for v in variants:
        vname = v["name"]; vcode = v["package_variant_code"]
        print(f"  [{vname}]")
        for opt in v["package_options"]:
            bnames = [b["name"] for b in opt.get("benefits", [])
                      if b.get("data_type") == "DATA" and b.get("name")]
            print(f"    {n}. {opt['name']}  Rp{opt['price']:,}")
            numbered.append({
                "family_code": fc, "family_name": fname,
                "variant_code": vcode, "variant_name": vname,
                "option_name": opt["name"], "order": opt["order"],
                "is_enterprise": False, "benefit_names": bnames,
                "price": opt.get("price", 0),
            })
            n += 1
        print()

    _sep()
    print("  contoh  1 3 4  |  A = semua  |  0 = batal")
    _sep()
    r = input("  Pilih: ").strip()
    if r == "0": return
    idxs  = _parse_multi(r, len(numbered))
    added = sum(1 for idx in idxs if AutoBuyInstance.add_package(number, numbered[idx]))
    print(f"\n  {added} paket ditambahkan."); pause()

# ── Edit konfigurasi ──────────────────────────────────────────────

def _edit_menu(entry: dict):
    number = entry["number"]
    while True:
        clear_screen(); _hdr(f"Edit — {number}")
        m      = PAYMENT_METHODS.get(entry.get("payment_method","balance"),"?")
        status = "AKTIF" if entry.get("active", True) else "NONAKTIF"
        print(f"  1. Status          : {status}")
        print(f"  2. Threshold kuota : {entry.get('threshold_mb',100)} MB")
        print(f"  3. Interval cek    : {entry['interval_minutes']} menit")
        print(f"  4. Jeda antar beli : {entry.get('buy_delay_seconds',18)} detik")
        print(f"  5. Metode bayar    : {m}")
        print(f"  6. Kelola paket")
        print(f"  7. Reset ke default")
        print(f"  0. Selesai")
        _sep()
        c = input("  Pilihan: ").strip()

        if c == "0": break
        elif c == "1":
            AutoBuyInstance.toggle_active(number)
            fresh = AutoBuyInstance.get_by_number(number)
            if fresh: entry["active"] = fresh["active"]
            pause()
        elif c == "2":
            v = max(0, _int("Threshold MB", entry.get("threshold_mb",100)))
            AutoBuyInstance.update_entry(number, threshold_mb=v)
            entry["threshold_mb"] = v; print("  ✅"); pause()
        elif c == "3":
            v = max(1, _int("Interval menit", entry["interval_minutes"]))
            AutoBuyInstance.update_entry(number, interval_minutes=v)
            entry["interval_minutes"] = v; print("  ✅"); pause()
        elif c == "4":
            v = max(0, _int("Jeda detik", entry.get("buy_delay_seconds",18)))
            AutoBuyInstance.update_entry(number, buy_delay_seconds=v)
            entry["buy_delay_seconds"] = v; print("  ✅"); pause()
        elif c == "5":
            nm = _pick_method(entry.get("payment_method","balance"))
            AutoBuyInstance.update_entry(number, payment_method=nm)
            entry["payment_method"] = nm; print(f"  ✅ {PAYMENT_METHODS[nm]}"); pause()
        elif c == "6":
            _packages_menu(number)
        elif c == "7":
            # Reset ke default
            if input("  Reset semua ke default? (y/n): ").strip().lower() == "y":
                AutoBuyInstance.update_entry(number,
                    threshold_mb=100, interval_minutes=5,
                    buy_delay_seconds=18,
                    payment_method="balance")
                entry.update({"threshold_mb":100,"interval_minutes":5,
                              "buy_delay_seconds":18,
                              "payment_method":"balance"})
                print("  ✅ Reset ke default.")
            pause()
        else:
            print("  ❌ Tidak valid."); pause()

# ── Daftar nomor ─────────────────────────────────────────────────

def _register_menu():
    clear_screen(); _hdr("Daftarkan Nomor")
    users = AuthInstance.refresh_tokens
    if not users:
        print("  Belum ada akun. Login dulu."); pause(); return

    for i, u in enumerate(users):
        reg = "✅" if AutoBuyInstance.get_by_number(u["number"]) else "  "
        print(f"  {i+1}. {reg} {u['number']}")
    print("  0. Batal"); _sep()

    r = input("  Pilih: ").strip()
    if not r.isdigit() or int(r) == 0: return
    idx = int(r) - 1
    if not (0 <= idx < len(users)): print("  ❌ Tidak valid."); pause(); return

    number = users[idx]["number"]
    if AutoBuyInstance.get_by_number(number):
        print(f"  {number} sudah terdaftar.")
        if input("  Edit? (y/n): ").strip().lower() == "y":
            _edit_menu(AutoBuyInstance.get_by_number(number))
        return

    print(f"\n  Konfigurasi {number}:\n")
    threshold = max(0, _int("Threshold MB (beli jika kuota <= ini / tidak ada)", 100))
    interval  = max(1, _int("Cek kuota tiap berapa menit", 5))
    delay     = max(0, _int("Jeda antar beli (detik)", 18))
    method    = _pick_method("balance")

    AutoBuyInstance.add_entry(
        number=number, threshold_mb=threshold,
        interval_minutes=interval, buy_delay_seconds=delay,
        payment_method=method,
    )
    print(f"\n  ✅ {number} didaftarkan!")
    if input("  Tambah paket sekarang? (y/n): ").strip().lower() == "y":
        _packages_menu(number)
    else:
        pause()

# ── Beli manual ───────────────────────────────────────────────────

def _browse_family_for_buy(api_key, tokens) -> Optional[dict]:
    """Browse family code → return 1 paket yang dipilih (untuk beli sekali)."""
    fc = input("  Family code: ").strip()
    if not fc: return None
    print("  Mengambil data...")
    data = get_family(api_key, tokens, fc)
    if not data:
        print("  ❌ Tidak ditemukan."); pause(); return None

    fname = data["package_family"]["name"]
    variants = data["package_variants"]
    clear_screen(); _hdr(fname)
    print(f"  Code: {fc}"); _sep()

    numbered = []
    n = 1
    for v in variants:
        vname = v["name"]; vcode = v["package_variant_code"]
        print(f"  [{vname}]")
        for opt in v["package_options"]:
            bnames = [b["name"] for b in opt.get("benefits", [])
                      if b.get("data_type") == "DATA" and b.get("name")]
            print(f"    {n}. {opt['name']}  Rp{opt['price']:,}")
            numbered.append({
                "family_code": fc, "family_name": fname,
                "variant_code": vcode, "variant_name": vname,
                "option_name": opt["name"], "order": opt["order"],
                "is_enterprise": False, "benefit_names": bnames,
                "price": opt.get("price", 0),
            })
            n += 1
        print()

    print("  0. Batal"); _sep()
    r = input("  Pilih nomor paket: ").strip()
    if not r.isdigit() or int(r) == 0: return None
    idx = int(r) - 1
    if not (0 <= idx < len(numbered)):
        print("  ❌ Tidak valid."); pause(); return None
    return numbered[idx]


def _buy_now(entry: dict):
    number = entry["number"]

    AuthInstance.set_active_user(number)
    active = AuthInstance.get_active_user()
    if not active:
        print("  ❌ Gagal ambil token."); return

    api_key = AuthInstance.api_key
    tokens  = active["tokens"]

    while True:
        clear_screen(); _hdr(f"Beli Manual — {number}")

        # Reload entry supaya paket yang baru disimpan ikut muncul
        entry = AutoBuyInstance.get_by_number(number) or entry
        pkgs  = entry.get("packages", [])

        if pkgs:
            # Tampilkan daftar paket tersimpan langsung
            print("  Paket tersimpan:\n")
            for i, p in enumerate(pkgs):
                print(f"  {i+1}. {p.get('option_name','?')}")
            print()
            _sep()
            print("  Pilih nomor paket  |  F = cari via family code")
            print("  D = hapus paket  |  0 = batal")
            _sep()
            r = input("  Pilihan: ").strip()

            if r == "0": return

            if r.upper() == "D":
                # Hapus paket — sama seperti di kelola paket
                clear_screen(); _hdr(f"Hapus Paket — {number}")
                for i, p in enumerate(pkgs):
                    print(f"  {i+1}. {p.get('option_name','?')}")
                print(); _sep()
                print("  contoh  1 3  |  A = semua  |  0 = batal")
                _sep()
                rd = input("  Pilih yang dihapus: ").strip()
                if rd == "0": continue
                idxs = sorted(_parse_multi(rd, len(pkgs)), reverse=True)
                if not idxs: print("  ❌ Tidak valid."); pause(); continue
                for idx in idxs: AutoBuyInstance.remove_package(number, idx)
                print(f"\n  {len(idxs)} paket dihapus."); pause()

                continue

            if r.upper() == "F":
                # Cari via family code
                pkg = _browse_family_for_buy(api_key, tokens)
                if not pkg: continue
                chosen = [pkg]
                # Tawarkan simpan ke daftar paket autobuy
                save_q = input(f"\n  Simpan '{pkg['option_name']}' ke daftar paket? (y/n): ").strip().lower()
                if save_q == "y":
                    ok = AutoBuyInstance.add_package(number, pkg)
                    print(f"  {'✅ Disimpan.' if ok else '⚠ Sudah ada.'}")
                    pause()

            else:
                idxs = _parse_multi(r, len(pkgs))
                if not idxs: print("  ❌ Tidak valid."); pause(); continue
                chosen = [pkgs[i] for i in idxs]
        else:
            # Belum ada paket tersimpan — langsung ke family code
            print("  Belum ada paket tersimpan.")
            print("  F = cari via family code  |  0 = batal")
            _sep()
            r = input("  Pilihan: ").strip()

            if r == "0": return

            if r.upper() == "F":
                pkg = _browse_family_for_buy(api_key, tokens)
                if not pkg: continue
                chosen = [pkg]
                # Tawarkan simpan ke daftar paket autobuy
                save_q = input(f"\n  Simpan '{pkg['option_name']}' ke daftar paket? (y/n): ").strip().lower()
                if save_q == "y":
                    ok = AutoBuyInstance.add_package(number, pkg)
                    print(f"  {'✅ Disimpan.' if ok else '⚠ Sudah ada.'}")
                    pause()
            else:
                print("  ❌ Tidak valid."); pause(); continue

        # Pilih metode bayar
        method = _pick_method(entry.get("payment_method", "balance"))

        # Tanya overwrite harga
        print()
        harga_asli = chosen[0].get("price", 0)
        print(f"  Harga asli: Rp {harga_asli:,}")
        ow = input("  Overwrite harga? (kosong = pakai harga asli): ").strip()
        override_price = None
        if ow.isdigit():
            override_price = int(ow)
            print(f"  → Akan pakai harga: Rp {override_price:,}")

        count = max(1, _int("Berapa kali beli", 1))

        print(f"\n  Paket  : {', '.join(p['option_name'] for p in chosen)}")
        print(f"  Metode : {PAYMENT_METHODS.get(method,'?')}")
        if override_price:
            print(f"  Harga  : Rp {override_price:,} (overwrite)")
        print(f"  Jumlah : {count}x\n")

        temp = copy.copy(entry)
        temp["packages"] = chosen

        done = AutoBuyInstance.do_purchase(
            api_key, tokens, temp, count=count,
            override_method=method, override_price=override_price)
        print(f"\n  {'✅' if done > 0 else '❌'} {done}/{count} berhasil.")
        break

# ── Log ───────────────────────────────────────────────────────────

def _log_menu():
    while True:
        clear_screen(); _hdr("📋 Log Auto Buy")
        has_log = os.path.exists(LOG_FILE)
        print(f"  File : {LOG_FILE}")
        if has_log:
            size = os.path.getsize(LOG_FILE)
            print(f"  Size : {size/1024:.1f} KB")
        print(); _sep()
        print("  1. Lihat log live (Ctrl+C keluar)")
        print("  2. Clear log")
        print("  3. Print isi log ke terminal")
        print("  0. Kembali")
        _sep()
        c = input("  Pilihan: ").strip()
        if c == "0": break
        elif c == "1": _view_log()
        elif c == "2":
            if input("  Yakin hapus semua log? (y/n): ").strip().lower() == "y":
                AutoBuyInstance.clear_log()
                print("  ✅ Log dibersihkan.")
            pause()
        elif c == "3":
            content = AutoBuyInstance.copy_log()
            if content:
                print("\n" + "─"*W)
                print(content)
                print("─"*W)
            else:
                print("  Log kosong.")
            pause()
        else:
            print("  ❌ Tidak valid."); pause()

def _view_log():
    import time as _t
    log_path = os.path.abspath(LOG_FILE)
    try:
        while True:
            clear_screen()
            _hdr("📋 LOG  (Ctrl+C keluar)")
            if os.path.exists(log_path):
                with open(log_path, "r", encoding="utf-8") as f:
                    lines = f.readlines()
                for l in (lines[-30:] if len(lines) > 30 else lines):
                    print(" ", l.rstrip())
            else:
                print("  (log kosong)")
            print(f"\n  Refresh 3s...")
            _t.sleep(3)
    except KeyboardInterrupt:
        print("\n  Keluar dari log viewer.")

# ── Cek kuota ─────────────────────────────────────────────────────

def _cek_kuota_menu(entries):
    """Pilih nomor → tampilkan kuota + expired_at."""
    if not entries:
        print("  Tidak ada nomor terdaftar."); pause(); return

    while True:
        clear_screen(); _hdr("🔍 Cek Kuota")

        # Pilih nomor
        for i, e in enumerate(entries):
            print(f"  {i+1}. {e['number']}")
        print("  A. Semua nomor")
        print("  0. Kembali")
        _sep()
        r = input("  Pilih: ").strip().lower()
        if r == "0": break

        if r == "a":
            targets = list(entries)
        elif r.isdigit() and 1 <= int(r) <= len(entries):
            targets = [entries[int(r)-1]]
        else:
            print("  ❌ Tidak valid."); pause(); continue

        clear_screen(); _hdr("🔍 Hasil Cek Kuota")

        for e in targets:
            number = e["number"]
            print(f"\n  ── {number} ──")
            AuthInstance.set_active_user(number)
            active = AuthInstance.get_active_user()
            if not active:
                print(f"  ❌ Gagal ambil token."); continue

            infos = AutoBuyInstance.get_all_quota_info(
                AuthInstance.api_key, active["tokens"])

            if not infos:
                print(f"  ⚠ Tidak ada kuota DATA / API gagal.")
                e["_quota_cache"] = {}
                continue

            # Update cache
            e["_quota_cache"] = {i["benefit"]: i["mb"] for i in infos if i["mb"] >= 0}

            # Grup per pkg_name, tampilkan per paket
            from collections import defaultdict
            pkg_groups = defaultdict(list)
            for info in infos:
                pkg_groups[info["pkg_name"]].append(info)

            for pkg_name, benefits in pkg_groups.items():
                exp = benefits[0]["expired_at"]
                print(f"  {'='*50}")
                print(f"  🎁 Quota: {pkg_name}")
                print(f"  🍂 Aktif Hingga: {exp}")
                print(f"  {'='*50}")
                for info in benefits:
                    mb_sisa  = info["mb"]
                    mb_total = info.get("mb_total", 0)
                    sisa_str = _fmt_mb(mb_sisa) if mb_sisa > 0 else "Habis"
                    print(f"  🎁 Benefit: {info['benefit']}")
                    print(f"  🎁 Tipe   : DATA")
                    if mb_total > 0:
                        print(f"  🎁 Kuota  : {_fmt_mb(mb_total)}")
                    print(f"  🌲 Sisa   : {sisa_str}")
                    print()

        print()
        _sep()
        print("  Kuota diperbarui di tampilan utama.")
        pause()
        break

# ── Background mode ───────────────────────────────────────────────

def _background_mode():
    clear_screen(); _hdr("🌙 Mode Background")
    if not AutoBuyInstance.is_monitor_running():
        print("  ⚠ Monitor belum jalan.")
        if input("  Mulai monitor sekarang? (y/n): ").strip().lower() == "y":
            AutoBuyInstance.start_monitor()
        else:
            return
    if not AutoBuyInstance.is_refresh_running():
        AutoBuyInstance.start_refresh()

    print()
    print("  ✅ Monitor & Token-refresh jalan di background.")
    print()
    print("  UI ditutup — Termux boleh di-minimize.")
    print("  Monitor tetap jalan selama proses Python tidak dikill.")
    print()
    _sep()
    input("  Tekan Enter untuk kembali ke menu, atau tutup Termux...")

# ── Pilih entry ───────────────────────────────────────────────────

def _pick_entry(entries, action="pilih"):
    if not entries: print("  Tidak ada entry."); pause(); return None
    if len(entries) == 1: return entries[0]
    r = input(f"  Nomor urut ({action}): ").strip()
    if r.isdigit() and 1 <= int(r) <= len(entries):
        return entries[int(r)-1]
    print("  ❌ Tidak valid."); pause(); return None

# ── Main menu ─────────────────────────────────────────────────────

def show_autobuy_menu():
    while True:
        AutoBuyInstance.reload()
        clear_screen(); _hdr("⚡ AUTO BUY")

        entries    = AutoBuyInstance.get_all()
        mon_on     = AutoBuyInstance.is_monitor_running()
        mon_status = AutoBuyInstance.get_monitor_status()

        if not entries:
            print("  Belum ada nomor terdaftar.")
        else:
            for i, e in enumerate(entries):
                number   = e["number"]
                st       = "✅" if e.get("active", True) else "⛔"
                m        = PAYMENT_METHODS.get(e.get("payment_method","balance"),"?")
                pkgs     = len(e.get("packages",[]))
                thr_icon = "🟢" if mon_status.get(number) else "🔴"
                last_at  = e.get("last_buy_at") or "-"
                last_st  = e.get("last_buy_status") or "-"
                quota_cache = e.get("_quota_cache", {})
                print(f"  {i+1}. {st} {number} {thr_icon}")
                if quota_cache:
                    for bn, bm in quota_cache.items():
                        print(f"     📶 {bn}: {_fmt_mb(bm)}")
                print(f"     ⏱ Cek:{e['interval_minutes']}mnt  📦 {pkgs} paket  "
                      f"Threshold:{e.get('threshold_mb',100)}MB")
                if last_at != "-":
                    print(f"     Last: {last_at} {last_st}")
                print()

        _sep()
        print("  1. Daftarkan nomor baru")
        print("  2. Edit konfigurasi")
        print("  3. Hapus nomor")
        print("  4. Kelola paket")
        print("  5. Beli sekarang (manual)")
        _sep()
        print(f"  6. {'Hentikan' if mon_on else 'Mulai'} Monitor")
        print(f"  7. 🔍 Cek kuota")
        print(f"  8. 📋 Log")
        print(f"  9. 📦 Kelola Preset")
        print("  0. Kembali")
        _sep()
        c = input("  Pilihan: ").strip()

        if c == "0": break
        elif c == "1": _register_menu()
        elif c == "2":
            e = _pick_entry(entries, "edit")
            if e: _edit_menu(e)
        elif c == "3":
            e = _pick_entry(entries, "hapus")
            if e:
                if input(f"  Hapus {e['number']}? (y/n): ").strip().lower() == "y":
                    AutoBuyInstance.remove_entry(e["number"])
                    print("  ✅ Dihapus.")
            pause()
        elif c == "4":
            e = _pick_entry(entries, "kelola paket")
            if e: _packages_menu(e["number"])
        elif c == "5":
            e = _pick_entry(entries, "beli")
            if e: _buy_now(e); pause()
        elif c == "6":
            if mon_on: AutoBuyInstance.stop_monitor()
            else:      AutoBuyInstance.start_monitor()
            pause()
        elif c == "7":
            _cek_kuota_menu(entries)
        elif c == "8":
            _log_menu()
        elif c == "9":
            _presets_menu()
        else:
            print("  ❌ Tidak valid."); pause()


def _decoy_manager_menu():
    """Menu Decoy Manager — edit decoy data via CLI."""
    from app.service.decoy_manager import DECOY_SLOTS, load_slot, save_slot, validate_data
    from app.client.engsel import get_family, get_package_details

    # Butuh auth untuk fetch API
    api_key = ensure_api_key()
    tokens  = AuthInstance.get_active_user_token()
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

                print(f"  Family: {family.get('family_name', '?')}")
                variants = family.get("variants", [])

                # Kumpulkan semua options dari semua variants
                all_options = []
                for v in variants:
                    vcode = v.get("variant_code", "")
                    vname = v.get("variant_name", "")
                    for o in v.get("options", []):
                        all_options.append({
                            "variant_code": vcode,
                            "variant_name": vname,
                            "option_name": o.get("option_name", "?"),
                            "order": o.get("order", 1),
                            "price": o.get("price", 0),
                            "is_enterprise": family.get("is_enterprise", False),
                            "migration_type": family.get("migration_type", "NONE"),
                            "family_code": fc,
                            "family_name": family.get("family_name", "?"),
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
