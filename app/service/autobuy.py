"""
AutoBuy Service — Safe Edition
================================
Proteksi:
  - RuntimeError dict changed size → snapshot sebelum iterasi
  - API quota mati → skip beli (tidak beli kalau tidak tahu kondisi kuota)
  - Double order → per-number buy lock
  - Token salah nomor → verifikasi sebelum beli
"""

import json, os, time, threading
from typing import List, Dict, Optional
from random import randint

from app.client.engsel import get_package_details, get_package, send_api_request
from app.client.purchase.balance import settlement_balance
from app.client.purchase.qris import settlement_qris, show_qris_payment
from app.service.decoy import DecoyInstance
from app.type_dict import PaymentItem

AUTOBUY_FILE = "autobuy.json"
LOG_FILE     = "autobuy.log"   # set None untuk zero-write mode
LOG_MAX      = 500

TOKEN_REFRESH_INTERVAL_MIN = 55

PAYMENT_METHODS = {
    "balance":        "Pulsa (langsung)",
    "balance_decoy":  "Pulsa + Decoy V1",
    "balance_decoy2": "Pulsa + Decoy V2",
    "balance_decoy3": "Pulsa + Decoy V3 (2 decoy)",
    "qris":           "QRIS",
    "qris_decoy":     "QRIS + Decoy (+Rp1K)",
    "qris_decoy0":    "QRIS + Decoy (Rp0)",
}

_log_lock = threading.Lock()

def _log(msg: str):
    ts   = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    if not LOG_FILE:
        return
    with _log_lock:
        try:
            lines = []
            if os.path.exists(LOG_FILE):
                with open(LOG_FILE, "r", encoding="utf-8") as f:
                    lines = f.readlines()
            lines.append(line + "\n")
            if len(lines) > LOG_MAX:
                lines = lines[-LOG_MAX:]
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.writelines(lines)
        except Exception:
            pass


class AutoBuyService:
    _instance_    = None
    _initialized_ = False

    def __new__(cls, *a, **kw):
        if not cls._instance_:
            cls._instance_ = super().__new__(cls)
        return cls._instance_

    def __init__(self):
        if not self._initialized_:
            self.entries: List[Dict] = []
            self._lock = threading.Lock()

            # Monitor: satu thread per nomor (paralel)
            self._mon_threads: Dict[int, threading.Thread] = {}
            self._mon_stops:   Dict[int, threading.Event]  = {}

            # Per-nomor buy lock (cegah double order)
            self._buy_locks:   Dict[int, threading.Lock]   = {}

            # Refresh thread
            self._ref_thread: Optional[threading.Thread] = None
            self._ref_stop = threading.Event()

            self._load()
            self._initialized_ = True

    # ── persistence ──────────────────────────────────────────────

    def _load(self):
        if os.path.exists(AUTOBUY_FILE):
            try:
                with open(AUTOBUY_FILE, "r", encoding="utf-8") as f:
                    self.entries = json.load(f)
                self._migrate()
            except Exception as e:
                print(f"[AutoBuy] Gagal load: {e}")
                self.entries = []
        else:
            self.entries = []
            self._save()

    def _migrate(self):
        changed = False
        defs = {
            "active": True, "threshold_mb": 100,
            "interval_minutes": 5, "buy_delay_seconds": 18,
            "payment_method": "balance", "packages": [],
            "last_buy_at": None, "last_buy_status": None,
        }
        remove_old = {"last_reset_date", "use_decoy", "max_buy", "buy_count_session"}
        for e in self.entries:
            if "use_decoy" in e and "payment_method" not in e:
                e["payment_method"] = "balance_decoy" if e["use_decoy"] else "balance"
                changed = True
            for k in remove_old:
                if k in e:
                    del e[k]; changed = True
            for k, v in defs.items():
                if k not in e:
                    e[k] = v; changed = True
            # Migrate paket lama — tambah max_buy dan buy_count
            for p in e.get("packages", []):
                if "max_buy" not in p:
                    p["max_buy"] = 3; changed = True
                if "buy_count" not in p:
                    p["buy_count"] = 0; changed = True
        if changed:
            self._save()

    def _save(self):
        skip = {"_quota_cache"}
        data = [{k: v for k, v in e.items() if k not in skip} for e in self.entries]
        with open(AUTOBUY_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)

    def reload(self):
        with self._lock:
            prev_counts = {e["number"]: e.get("buy_count_session", 0)
                           for e in self.entries}
            prev_cache  = {e["number"]: e.get("_quota_cache")
                           for e in self.entries}
            self._load()
            for e in self.entries:
                e["buy_count_session"] = prev_counts.get(e["number"], 0)
                if prev_cache.get(e["number"]):
                    e["_quota_cache"] = prev_cache[e["number"]]

    # ── CRUD ─────────────────────────────────────────────────────

    def get_all(self) -> List[Dict]:
        return list(self.entries)

    def get_by_number(self, number: int) -> Optional[Dict]:
        return next((e for e in self.entries if e["number"] == number), None)

    def add_entry(self, number: int, threshold_mb=100,
                  interval_minutes=5, buy_delay_seconds=18,
                  payment_method="balance") -> bool:
        if self.get_by_number(number):
            return False
        self.entries.append({
            "number": number, "active": True,
            "threshold_mb": threshold_mb,
            "interval_minutes": interval_minutes,
            "buy_delay_seconds": buy_delay_seconds,
            "payment_method": payment_method if payment_method in PAYMENT_METHODS else "balance",
            "packages": [],
            "last_buy_at": None, "last_buy_status": None,
        })
        self._save()
        return True

    def remove_entry(self, number: int) -> bool:
        before = len(self.entries)
        self.entries = [e for e in self.entries if e["number"] != number]
        if len(self.entries) < before:
            self._save(); return True
        return False

    def update_entry(self, number: int, **kw) -> bool:
        e = self.get_by_number(number)
        if not e: return False
        allowed = {"threshold_mb", "interval_minutes",
                   "buy_delay_seconds", "payment_method", "active"}
        for k, v in kw.items():
            if k in allowed: e[k] = v
        self._save(); return True

    def toggle_active(self, number: int) -> bool:
        e = self.get_by_number(number)
        if not e: return False
        e["active"] = not e["active"]
        self._save()
        return True

    def add_package(self, number: int, pkg: Dict) -> bool:
        e = self.get_by_number(number)
        if not e: return False
        clean = {k: pkg.get(k, d) for k, d in {
            "family_code": "", "family_name": "", "variant_code": "",
            "variant_name": "", "option_name": "", "order": 1,
            "is_enterprise": False, "benefit_names": [], "price": 0,
            "max_buy": 3,  # batas beli per paket (default 3x)
            "buy_count": 0,  # counter per paket
        }.items()}
        key = (clean["family_code"], clean["order"])
        if any((p["family_code"], p["order"]) == key for p in e["packages"]):
            return False
        e["packages"].append(clean)
        self._save(); return True

    def update_package_max_buy(self, number: int, idx: int, max_buy: int) -> bool:
        """Update max_buy per paket. 0 = disabled, tidak akan dibeli."""
        e = self.get_by_number(number)
        if not e: return False
        pkgs = e["packages"]
        if not (0 <= idx < len(pkgs)): return False
        pkgs[idx]["max_buy"] = max(0, max_buy)
        self._save()
        return True

    def reset_package_buy_count(self, number: int, idx: int = None) -> bool:
        """Reset buy_count per paket. idx=None = reset semua."""
        e = self.get_by_number(number)
        if not e: return False
        pkgs = e["packages"]
        if idx is not None:
            if not (0 <= idx < len(pkgs)): return False
            pkgs[idx]["buy_count"] = 0
        else:
            for p in pkgs:
                p["buy_count"] = 0
        self._save()
        return True

    def remove_package(self, number: int, idx: int) -> bool:
        e = self.get_by_number(number)
        if not e: return False
        pkgs = e["packages"]
        if not (0 <= idx < len(pkgs)): return False
        removed = pkgs.pop(idx)
        self._save()
        _log(f"[AutoBuy] '{removed.get('option_name','?')}' dihapus dari {number}.")
        return True

    # ── quota ─────────────────────────────────────────────────────

    def get_quota_details(self, api_key: str, tokens: dict) -> Optional[list]:
        """Ambil raw quota list. Return None jika API gagal."""
        path    = "api/v8/packages/quota-details"
        payload = {"is_enterprise": False, "lang": "en", "family_member_id": ""}
        try:
            res = send_api_request(api_key, path, payload, tokens["id_token"], "POST")
            if res.get("status") != "SUCCESS":
                return None
            return res["data"]["quotas"]
        except Exception as e:
            _log(f"[AutoBuy] Error API quota: {e}")
            return None

    def get_quota_mb(self, api_key: str, tokens: dict, entry: dict) -> Optional[float]:
        """
        Return None  → API gagal → monitor SKIP beli
        Return 0.0   → paket tidak ada / habis → beli
        Return float → sisa kuota MB
        """
        quotas = self.get_quota_details(api_key, tokens)
        if quotas is None:
            return None

        pkgs = entry.get("packages", [])
        if not pkgs:
            return 0.0

        target_pairs    = {(p["family_code"], p["variant_code"])
                           for p in pkgs if p.get("family_code") and p.get("variant_code")}
        target_families = {p["family_code"] for p in pkgs if p.get("family_code")}
        keywords: set   = set()
        for p in pkgs:
            bnames = p.get("benefit_names", [])
            if bnames:
                keywords.update(b.lower().strip() for b in bnames if b)
            else:
                first = p.get("option_name", "").split()
                if first: keywords.add(first[0].lower().strip())

        matched, found = 0, False
        for q in quotas:
            fc    = q.get("package_family", {}).get("package_family_code", "")
            vc    = q.get("package_variants", {}).get("package_variant_code", "")
            qname = q.get("name", "").lower()
            bns   = [b.get("name", "").lower() for b in q.get("benefits", [])]

            hit = False
            if fc and vc and (fc, vc) in target_pairs: hit = True
            elif fc and fc in target_families: hit = True
            elif keywords:
                texts = {qname} | set(bns)
                if any(kw and t and (kw in t or t in kw)
                       for kw in keywords for t in texts):
                    hit = True

            if hit:
                matched += sum(b.get("remaining", 0) for b in q.get("benefits", [])
                               if b.get("data_type") == "DATA")
                found = True

        return (matched / (1024 ** 2)) if found else 0.0

    def get_all_quota_info(self, api_key: str, tokens: dict) -> List[Dict]:
        """
        Ambil semua paket aktif + kuota DATA + expired_at + total.
        Return list of {pkg_name, benefit, mb, mb_total, expired_at}
        """
        import datetime
        quotas = self.get_quota_details(api_key, tokens)
        if not quotas:
            return []
        result = []
        for q in quotas:
            pkg_name   = q.get("name", "").strip()
            expired_ts = q.get("end_date") or q.get("expired_at") or q.get("recurring_date") or 0
            try:
                exp_str = datetime.datetime.fromtimestamp(int(expired_ts)).strftime("%d-%m-%Y") \
                    if expired_ts else "-"
            except Exception:
                exp_str = "-"

            for b in q.get("benefits", []):
                if b.get("data_type") == "DATA":
                    ben_name = b.get("name", "").strip()
                    label    = ben_name if ben_name else pkg_name
                    mb       = b.get("remaining", 0) / (1024 ** 2)
                    mb_total = b.get("total", 0) / (1024 ** 2)
                    result.append({
                        "pkg_name":   pkg_name,
                        "benefit":    label,
                        "mb":         mb,
                        "mb_total":   mb_total,
                        "expired_at": exp_str,
                    })
        return result

    def get_all_quota_mb(self, api_key: str, tokens: dict) -> Dict[str, float]:
        """Return {benefit_label: mb} untuk semua kuota DATA > 0."""
        infos = self.get_all_quota_info(api_key, tokens)
        result = {}
        for i in infos:
            if i["mb"] > 0:
                result[i["benefit"]] = result.get(i["benefit"], 0) + i["mb"]
        return result

    # ── purchase ──────────────────────────────────────────────────

    def do_purchase(self, api_key: str, tokens: dict,
                    entry: Dict, count: int = 1,
                    override_method: str = None,
                    override_price: int = None) -> int:
        """
        Beli paket.
        override_method: pakai method ini, bukan yang di entry
        override_price:  overwrite harga settlement
        Double order dicegah via per-number lock.
        2 nomor berbeda → lock berbeda → aman berjalan paralel.
        """
        pkgs   = entry.get("packages", [])
        if not pkgs:
            _log(f"[AutoBuy] [{entry['number']}] Tidak ada paket."); return 0

        number = entry["number"]
        method = override_method or entry.get("payment_method", "balance")
        delay  = max(int(entry.get("buy_delay_seconds", 18)), 0)

        # Lock per nomor → double order dari thread berbeda dicegah
        # 2 nomor berbeda punya lock sendiri → paralel aman
        if number not in self._buy_locks:
            self._buy_locks[number] = threading.Lock()
        lock = self._buy_locks[number]

        if not lock.acquire(blocking=False):
            _log(f"[AutoBuy] [{number}] ⚠ Beli sedang berjalan, skip.")
            return 0

        success = 0
        try:
            for i in range(count):
                if i > 0:
                    _log(f"[AutoBuy] Jeda {delay}s...")
                    time.sleep(delay)

                bought = False
                for pi, pkg in enumerate(pkgs):
                    if pi > 0:
                        _log(f"[AutoBuy] Jeda {delay}s...")
                        time.sleep(delay)
                    try:
                        label = pkg.get("option_name", "?")
                        _log(f"[AutoBuy] [{number}] #{i+1} {label} via {PAYMENT_METHODS.get(method,method)}")
                        target = get_package_details(
                            api_key, tokens,
                            pkg["family_code"], pkg["variant_code"],
                            pkg["order"], pkg.get("is_enterprise", False), None
                        )
                        if not target:
                            _log(f"[AutoBuy] Gagal fetch detail, skip."); continue

                        ok = self._pay(api_key, tokens, method, target,
                                       override_price=override_price)
                        if ok:
                            _log(f"[AutoBuy] ✅ {label} berhasil.")

                            success += 1; bought = True; break
                        _log(f"[AutoBuy] ❌ {label} gagal.")

                    except Exception as ex:
                        _log(f"[AutoBuy] Exception: {ex}"); continue

                if not bought:
                    _log(f"[AutoBuy] [{number}] Semua paket gagal #{i+1}.")
                    break
        finally:
            lock.release()

        return success

    def _pay(self, api_key, tokens, method, target,
             override_price: int = None) -> bool:
        opt        = target["package_option"]
        orig_price = opt["price"]                        # harga asli dari API
        price      = override_price if override_price is not None else orig_price
        _log(f"[AutoBuy] _pay: opt.price={orig_price:,}, override={override_price}, final={price:,}")
        # item_price di PaymentItem pakai override_price supaya amount match,
        # tapi original_price tetap pakai harga asli
        main  = PaymentItem(
            item_code=opt["package_option_code"], product_type="",
            item_price=price,
            item_name=f"{randint(1000,9999)} {opt['name']}",
            tax=0, token_confirmation=target["token_confirmation"],
        )
        # Simpan harga asli untuk referensi original_price
        main["_original_price"] = orig_price

        if method == "balance":
            res = settlement_balance(api_key, tokens, [main], "BUY_PACKAGE",
                                     False, overwrite_amount=price,
                                     token_confirmation_idx=0)
            return self._ok(res)

        elif method in ("balance_decoy", "balance_decoy2", "balance_decoy3"):
            decoy = DecoyInstance.get_decoy("balance")
            if not decoy or not decoy.get("option_code"):
                _log("[AutoBuy] Decoy tidak ada, fallback pulsa biasa.")
                res = settlement_balance(api_key, tokens, [main], "BUY_PACKAGE",
                                         False, overwrite_amount=price,
                                         token_confirmation_idx=0)
                return self._ok(res)
            dd = get_package(api_key, tokens, decoy["option_code"])
            if not dd: return False
            do_ = dd["package_option"]
            di  = PaymentItem(
                item_code=do_["package_option_code"], product_type="",
                item_price=do_["price"],
                item_name=f"{randint(1000,9999)} {do_['name']}",
                tax=0, token_confirmation=dd["token_confirmation"],
            )

            # balance_decoy3 — tambah decoy kedua
            di2 = None
            if method == "balance_decoy3":
                decoy2 = DecoyInstance.get_decoy("default-balance2")
                if decoy2 and decoy2.get("option_code"):
                    _log(f"[AutoBuy] Decoy2: {decoy2.get('option_name')} (Rp {decoy2.get('price', 0):,})")
                    dd2 = get_package(api_key, tokens, decoy2["option_code"])
                    if dd2:
                        do2_ = dd2["package_option"]
                        di2 = PaymentItem(
                            item_code=do2_["package_option_code"], product_type="",
                            item_price=do2_["price"],
                            item_name=f"{randint(1000,9999)} {do2_['name']}",
                            tax=0, token_confirmation=dd2["token_confirmation"],
                        )
                        _log(f"[AutoBuy] Decoy2 fetched: {do2_['name']} (Rp {do2_['price']:,})")
                    else:
                        _log("[AutoBuy] ⚠ Decoy2 fetch gagal, fallback ke 1 decoy")
                else:
                    _log("[AutoBuy] ⚠ Decoy2 kosong, fallback ke 1 decoy (V1)")

            items = [main, di] + ([di2] if di2 else [])
            tc    = 1 if method == "balance_decoy2" else 0
            pfor  = "🤑" if method == "balance_decoy" else "🤫"
            total = price + do_["price"] + (di2["item_price"] if di2 else 0)
            _log(f"[AutoBuy] Total: paket {price:,} + decoy1 {do_['price']:,} + decoy2 {di2['item_price'] if di2 else 0:,} = {total:,}")
            res   = settlement_balance(api_key, tokens, items, pfor,
                                       False, overwrite_amount=total,
                                       token_confirmation_idx=tc)
            if res and "Bizz-err.Amount.Total" in res.get("message", ""):
                try:
                    valid = int(res["message"].split("=")[1].strip())
                    _log(f"[AutoBuy] Retry dengan amount valid: {valid:,}")
                    res   = settlement_balance(api_key, tokens, items, "SHARE_PACKAGE",
                                               False, overwrite_amount=valid,
                                               token_confirmation_idx=-1)
                except Exception as e:
                    _log(f"[AutoBuy] Retry gagal: {e}")
            return self._ok(res)

        elif method == "qris":
            result = show_qris_payment(api_key, tokens, [main], "BUY_PACKAGE",
                                       False, overwrite_amount=price,
                                       token_confirmation_idx=0)
            if result: _log(f"[AutoBuy] QRIS OK"); return True
            return False

        elif method in ("qris_decoy", "qris_decoy0"):
            dtype = "qris" if method == "qris_decoy" else "qris0"
            decoy = DecoyInstance.get_decoy(dtype)
            if not decoy or not decoy.get("option_code"): return False
            dd = get_package(api_key, tokens, decoy["option_code"])
            if not dd: return False
            do_ = dd["package_option"]
            di  = PaymentItem(
                item_code=do_["package_option_code"], product_type="",
                item_price=do_["price"],
                item_name=f"{randint(1000,9999)} {do_['name']}",
                tax=0, token_confirmation=dd["token_confirmation"],
            )
            result = show_qris_payment(api_key, tokens, [main, di], "SHARE_PACKAGE",
                                        False, token_confirmation_idx=1)
            if result: _log(f"[AutoBuy] QRIS+Decoy OK"); return True
            return False

        _log(f"[AutoBuy] Method tidak dikenal: {method}"); return False

    @staticmethod
    def _ok(res) -> bool:
        if res and res.get("status") == "SUCCESS": return True
        if res: _log(f"[AutoBuy] Resp: {res.get('message','?')}")
        return False

    # ── monitor per nomor (paralel) ───────────────────────────────

    def _monitor_one(self, number: int, stop_event: threading.Event):
        from app.service.auth import AuthInstance
        _log(f"[AutoBuy] [{number}] ▶ Thread dimulai.")

        while not stop_event.is_set():
            self.reload()
            entry = self.get_by_number(number)

            if not entry or not entry.get("active", True):
                _log(f"[AutoBuy] [{number}] Nonaktif, thread berhenti.")
                break

            interval = max(entry.get("interval_minutes", 5), 1) * 60

            # Verifikasi token milik nomor ini
            rt = next((r for r in AuthInstance.refresh_tokens
                       if r["number"] == number), None)
            if not rt:
                _log(f"[AutoBuy] [{number}] Tidak ada token, skip.")
                stop_event.wait(interval); continue

            prev = AuthInstance.active_user
            try:
                AuthInstance.set_active_user(number)
                active = AuthInstance.get_active_user()
                if not active:
                    stop_event.wait(interval); continue

                # Verifikasi token sesuai nomor
                token_number = active.get("number")
                if token_number and token_number != number:
                    _log(f"[AutoBuy] [{number}] ⚠ Token mismatch ({token_number}), skip.")
                    stop_event.wait(interval); continue

                api_key   = AuthInstance.api_key
                tokens    = active["tokens"]
                threshold = entry.get("threshold_mb", 100)

                quota_mb = self.get_quota_mb(api_key, tokens, entry)

                # API mati → skip beli
                if quota_mb is None:
                    _log(f"[AutoBuy] [{number}] ⚠ API quota gagal, skip beli.")
                    stop_event.wait(interval); continue

                pkg_label = ", ".join(
                    p.get("option_name", "?") for p in entry.get("packages", [])
                ) or "?"

                if quota_mb > threshold:
                    _log(f"[AutoBuy] [{number}] ✅ {quota_mb:.0f}MB > {threshold}MB aman.")
                    stop_event.wait(interval); continue

                # Cek max_buy per paket — filter paket yang masih bisa dibeli
                # max_buy = 0 → disabled, tidak akan dibeli
                pkgs_to_buy = []
                for p in entry.get("packages", []):
                    pkg_max = p.get("max_buy", 3)
                    pkg_count = p.get("buy_count", 0)
                    if pkg_max > 0 and pkg_count < pkg_max:
                        pkgs_to_buy.append(p)

                if not pkgs_to_buy:
                    _log(f"[AutoBuy] [{number}] Semua paket sudah max buy.")
                    stop_event.wait(interval); continue

                reason = "tidak ada" if quota_mb == 0.0 else f"sisa {quota_mb:.0f}MB"
                _log(f"[AutoBuy] [{number}] ⚠ {reason} → BELI [{pkg_label}]")

                # Beli 1x per cycle — monitor thread akan cek lagi
                # di interval berikutnya, kalau masih kurang threshold
                # baru beli lagi (sampai max_buy tercapai)
                temp_entry = dict(entry)
                temp_entry["packages"] = pkgs_to_buy
                bought = self.do_purchase(api_key, tokens, temp_entry, count=1)

                # Update counter per paket yang berhasil dibeli
                if bought > 0 and pkgs_to_buy:
                    for p in entry.get("packages", []):
                        if p in pkgs_to_buy:
                            p["buy_count"] = p.get("buy_count", 0) + bought
                            break

                ts_now = time.strftime("%Y-%m-%d %H:%M:%S")
                entry["last_buy_at"]     = ts_now
                entry["last_buy_status"] = f"✅ {bought}x berhasil" if bought > 0 else "❌ Gagal"
                self._save()

                if bought > 0:
                    _log(f"[AutoBuy] [{number}] 🎉 {bought}x berhasil!")
                else:
                    _log(f"[AutoBuy] [{number}] ❌ Gagal.")

            except Exception as e:
                _log(f"[AutoBuy] [{number}] Error: {e}")
            finally:
                if prev and prev["number"] != number:
                    try: AuthInstance.set_active_user(prev["number"])
                    except Exception: pass

            stop_event.wait(interval)

        _log(f"[AutoBuy] [{number}] ■ Thread berhenti.")
        with self._lock:
            self._mon_threads.pop(number, None)
            self._mon_stops.pop(number, None)

    # ── refresh thread ────────────────────────────────────────────

    def _refresh_loop(self):
        from app.service.auth import AuthInstance
        from app.client.ciam import get_new_token
        interval = TOKEN_REFRESH_INTERVAL_MIN * 60
        _log(f"[AutoBuy] ▶ Token-refresh dimulai (tiap {TOKEN_REFRESH_INTERVAL_MIN} mnt).")
        self._ref_stop.wait(60)

        while not self._ref_stop.is_set():
            self.reload()
            entries_snap = list(self.entries)
            for entry in entries_snap:
                if self._ref_stop.is_set(): break
                number = entry["number"]
                rt = next((r for r in AuthInstance.refresh_tokens
                           if r["number"] == number), None)
                if not rt: continue
                try:
                    _log(f"[Refresh] [{number}] Refreshing...")
                    new = get_new_token(AuthInstance.api_key,
                                       rt["refresh_token"],
                                       rt.get("subscriber_id", ""))
                    if new and "refresh_token" in new:
                        rt["refresh_token"] = new["refresh_token"]
                        AuthInstance.write_tokens_to_file()
                        if (AuthInstance.active_user and
                                AuthInstance.active_user["number"] == number):
                            AuthInstance.active_user["tokens"] = new
                        _log(f"[Refresh] [{number}] ✅ OK")
                    else:
                        _log(f"[Refresh] [{number}] ⚠ Gagal, skip.")
                except Exception as e:
                    _log(f"[Refresh] [{number}] ⚠ {e}")
                self._ref_stop.wait(3)
            self._ref_stop.wait(interval)

        _log("[AutoBuy] ■ Token-refresh berhenti.")

    # ── public control ────────────────────────────────────────────

    def start_monitor(self):
        self.reload()
        started = 0
        for entry in list(self.entries):
            if not entry.get("active", True): continue
            number = entry["number"]
            if self._mon_threads.get(number) and self._mon_threads[number].is_alive():
                continue
            stop_ev = threading.Event()
            t = threading.Thread(
                target=self._monitor_one,
                args=(number, stop_ev),
                daemon=True, name=f"AutoBuy-{number}"
            )
            self._mon_threads[number] = t
            self._mon_stops[number]   = stop_ev
            t.start()
            started += 1
        if started:
            _log(f"[AutoBuy] ▶ Monitor dimulai untuk {started} nomor.")
        return started

    def stop_monitor(self):
        stops   = dict(self._mon_stops)
        threads = dict(self._mon_threads)
        for ev in stops.values():
            ev.set()
        for t in threads.values():
            t.join(timeout=3)
        self._mon_threads.clear()
        self._mon_stops.clear()
        _log("[AutoBuy] ■ Monitor dihentikan.")

    def start_refresh(self):
        if self._ref_thread and self._ref_thread.is_alive(): return
        self._ref_stop.clear()
        self._ref_thread = threading.Thread(
            target=self._refresh_loop, daemon=True, name="AutoBuyRefresh")
        self._ref_thread.start()

    def stop_refresh(self):
        self._ref_stop.set()
        if self._ref_thread: self._ref_thread.join(timeout=5)
        _log("[AutoBuy] ■ Token-refresh dihentikan.")

    def start_all(self):
        self.start_monitor(); self.start_refresh()

    def stop_all(self):
        self.stop_monitor(); self.stop_refresh()

    def is_monitor_running(self) -> bool:
        return any(t.is_alive() for t in dict(self._mon_threads).values())

    def is_refresh_running(self) -> bool:
        return bool(self._ref_thread and self._ref_thread.is_alive())

    def get_monitor_status(self) -> Dict[int, bool]:
        return {n: t.is_alive() for n, t in dict(self._mon_threads).items()}

    def clear_log(self):
        if LOG_FILE and os.path.exists(LOG_FILE):
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.write("")
        _log("[AutoBuy] Log dibersihkan.")

    def copy_log(self) -> Optional[str]:
        if not LOG_FILE or not os.path.exists(LOG_FILE): return None
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            return f.read()


AutoBuyInstance = AutoBuyService()
