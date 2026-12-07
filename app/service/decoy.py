import os
# Decoy package management
import time
import json

from app.client.engsel import get_package_details
from app.service.auth import AuthInstance

class DecoyPackage:
    _instance_ = None
    _initialized_ = False
    
    decoy_base_path = "decoy_data/decoy-"
    subscriber_id = None
    subscription_type = None
    
    need_prio_decoys = ["PRIORITAS", "PRIOHYBRID", "GO"]
    prefix = "default-"
    
    supported_payment_types = ["balance", "default-balance2", "qris", "qris0"]
    
    decoys = {}
    initial_decoys = {
        "default-balance": {
            "option_code": "",
            "price": 0,
            "last_fetched_at": 0
        },
        "default-balance2": {
            "option_code": "",
            "price": 0,
            "last_fetched_at": 0
        },
        "default-qris": {
            "option_code": "",
            "price": 0,
            "last_fetched_at": 0
        },
        "default-qris0": {
            "option_code": "",
            "price": 0,
            "last_fetched_at": 0
        },
        "prio-balance": {
            "option_code": "",
            "price": 0,
            "last_fetched_at": 0
        },
        "prio-balance2": {
            "option_code": "",
            "price": 0,
            "last_fetched_at": 0
        },
        "prio-qris": {
            "option_code": "",
            "price": 0,
            "last_fetched_at": 0
        },
        "prio-qris0": {
            "option_code": "",
            "price": 0,
            "last_fetched_at": 0
        },
    }
    
    def __new__(cls, *args, **kwargs):
        if not cls._instance_:
            cls._instance_ = super().__new__(cls)
        return cls._instance_
    
    def __init__(self):
        if not self._initialized_:
            self.decoys = self.initial_decoys.copy()
            # Load dari file JSON kalau ada
            self._load_from_files()
            self._initialized_ = True

    def _load_from_files(self):
        """Load decoy data dari decoy_data/*.json kalau ada."""
        import json
        decoy_dir = "decoy_data"
        if not os.path.exists(decoy_dir):
            return

        for filename in os.listdir(decoy_dir):
            if not filename.startswith("decoy-") or not filename.endswith(".json"):
                continue

            # Extract decoy name: decoy-default-balance.json → default-balance
            decoy_name = filename.replace("decoy-", "").replace(".json", "")
            filepath = os.path.join(decoy_dir, filename)

            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    data = json.load(f)

                # Skip kalau kosong
                if not data.get("family_code"):
                    continue

                # Convert ke format internal
                self.decoys[decoy_name] = {
                    "option_code": data.get("variant_code", ""),
                    "price": data.get("price", 0),
                    "last_fetched_at": 0,
                    # Simpan data lengkap untuk referensi
                    "_data": data,
                }
                print(f"Loaded decoy from file: {decoy_name}")
            except Exception as e:
                print(f"Error loading {filename}: {e}")
    
    def check_subscriber_change(self):
        active_user = AuthInstance.get_active_user()
        if active_user is None:
            return
        
        current_subscriber_id = active_user.get("subscriber_id", "")
        current_subscription_type = active_user.get("subscription_type", "")
        if self.subscriber_id != current_subscriber_id:
            print(f"Subscriber ID changed from {self.subscriber_id} to {current_subscriber_id}. Resetting decoy data.")
            self.reset_decoys()
            self.subscriber_id = current_subscriber_id
            self.subscription_type = current_subscription_type
            
            if current_subscription_type in self.need_prio_decoys:
                self.prefix = "prio-"
            else:
                self.prefix = "default-"
    
    def fetch_decoy_data(self, decoy_name):
        active_user = AuthInstance.get_active_user()
        if active_user is None:
            print("No active user. Cannot fetch decoy package.")
            return None
        
        api_key = AuthInstance.api_key
        tokens = active_user["tokens"]
        
        path = self.decoy_base_path + decoy_name + ".json"

        try:
            print(f"Refreshing decoy data for: {decoy_name}")
            
            decoy = {}
            with open(path, "r", encoding="utf-8") as f:
                decoy = json.load(f)
            
            decoy_data = decoy
            decoy_package_detail = get_package_details(
                api_key,
                tokens,
                decoy_data["family_code"],
                decoy_data["variant_code"],
                decoy_data["order"],
                decoy_data["is_enterprise"],
                decoy_data["migration_type"],
            )
            
            self.decoys[decoy_name] = {
                "option_code": decoy_package_detail["package_option"]["package_option_code"],
                "last_fetched_at": int(time.time()),
                "price": decoy_data["price"]
            }
            
            print(f"Decoy data for {decoy_name} refreshed successfully.")
        except Exception as e:
            print(f"Error fetching decoy data: {e}")
    
    def get_decoy(self, payment_type: str):
        self.check_subscriber_change()
        
        if payment_type not in self.supported_payment_types:
            print(f"Unsupported payment type: {payment_type}")
            return None
        
        # Jangan tambah prefix kalau payment_type sudah mengandung prefix
        if payment_type.startswith(self.prefix):
            decoy_name = payment_type
        else:
            decoy_name = self.prefix + payment_type
        
        selected_decoy = self.decoys.get(decoy_name)
        if selected_decoy is None:
            return None
        
        # Refresh decoy data if older than 5 minutes (or force refresh)
        force_refresh = getattr(self, '_force_refresh', False)
        if force_refresh or int(time.time()) - selected_decoy["last_fetched_at"] > 300:
            self.fetch_decoy_data(decoy_name)
            selected_decoy = self.decoys.get(decoy_name)
            
        return selected_decoy
    
    def reset_decoys(self):
        self.decoys = self.initial_decoys.copy()

DecoyInstance = DecoyPackage()
