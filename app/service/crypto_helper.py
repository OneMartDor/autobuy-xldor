import hashlib, os, hmac, base64
from base64 import urlsafe_b64encode, urlsafe_b64decode

XDATA_KEY=os.getenv("XDATA_KEY")
AX_API_SIG_KEY=os.getenv("AX_API_SIG_KEY")
X_API_BASE_SECRET=os.getenv("X_API_BASE_SECRET")
ENCRYPTED_FIELD_KEY=os.getenv("ENCRYPTED_FIELD_KEY")

# ── AES backend: pycryptodome jika ada, fallback pyaes (pure Python) ──
try:
    from Crypto.Cipher import AES as _AES
    from Crypto.Util.Padding import pad as _pad, unpad as _unpad

    def _aes_encrypt_cbc(key: bytes, iv: bytes, data: bytes) -> bytes:
        return _AES.new(key, _AES.MODE_CBC, iv).encrypt(_pad(data, 16, style="pkcs7"))

    def _aes_decrypt_cbc(key: bytes, iv: bytes, data: bytes) -> bytes:
        return _unpad(_AES.new(key, _AES.MODE_CBC, iv).decrypt(data), 16, style="pkcs7")

except ImportError:
    import pyaes

    def _pkcs7_pad(data: bytes, block=16) -> bytes:
        n = block - (len(data) % block)
        return data + bytes([n] * n)

    def _pkcs7_unpad(data: bytes) -> bytes:
        n = data[-1]
        if n == 0 or n > 16:
            raise ValueError("Invalid PKCS7 padding")
        return data[:-n]

    def _aes_encrypt_cbc(key: bytes, iv: bytes, data: bytes) -> bytes:
        aes = pyaes.AESModeOfOperationCBC(key, iv=iv)
        padded = _pkcs7_pad(data)
        return b"".join(aes.encrypt(padded[i:i+16]) for i in range(0, len(padded), 16))

    def _aes_decrypt_cbc(key: bytes, iv: bytes, data: bytes) -> bytes:
        aes = pyaes.AESModeOfOperationCBC(key, iv=iv)
        dec = b"".join(aes.decrypt(data[i:i+16]) for i in range(0, len(data), 16))
        return _pkcs7_unpad(dec)

# ── Fungsi utama (tidak berubah) ───────────────────────────────────────

def derive_iv(xtime_ms: int) -> bytes:
    sha = hashlib.sha256(str(xtime_ms).encode()).hexdigest()
    return sha[:16].encode()

def encrypt_xdata(plaintext: str, xtime_ms: int) -> str:
    iv = derive_iv(xtime_ms)
    return urlsafe_b64encode(
        _aes_encrypt_cbc(XDATA_KEY.encode(), iv, plaintext.encode())
    ).decode()

def decrypt_xdata(xdata: str, xtime_ms: int) -> str:
    iv = derive_iv(xtime_ms)
    ct = urlsafe_b64decode(xdata + "=" * ((4 - len(xdata) % 4) % 4))
    return _aes_decrypt_cbc(XDATA_KEY.encode(), iv, ct).decode()

def make_x_signature(id_token, method, path, sig_time_sec):
    key_str = f"{X_API_BASE_SECRET};{id_token};{method};{path};{sig_time_sec}"
    msg = f"{id_token};{sig_time_sec};".encode("utf-8")
    return hmac.new(key_str.encode("utf-8"), msg, hashlib.sha512).hexdigest()

def make_x_signature_payment(access_token, sig_time_sec, package_code,
                              token_payment, payment_method, payment_for, path):
    key_str = f"{X_API_BASE_SECRET};{sig_time_sec}#ae-hei_9Tee6he+Ik3Gais5=;POST;{path};{sig_time_sec}"
    msg = f"{access_token};{token_payment};{sig_time_sec};{payment_for};{payment_method};{package_code};".encode("utf-8")
    return hmac.new(key_str.encode("utf-8"), msg, hashlib.sha512).hexdigest()

def make_ax_api_signature(ts_for_sign, contact, code, contact_type):
    key_bytes = AX_API_SIG_KEY.encode("ascii")
    preimage = f"{ts_for_sign}password{contact_type}{contact}{code}openid"
    return base64.b64encode(
        hmac.new(key_bytes, preimage.encode("utf-8"), hashlib.sha256).digest()
    ).decode("ascii")

def make_x_signature_bounty(access_token, sig_time_sec, package_code, token_payment):
    path = "api/v8/personalization/bounties-exchange"
    key_str = f"{X_API_BASE_SECRET};{access_token};{sig_time_sec}#ae-hei_9Tee6he+Ik3Gais5=;POST;{path};{sig_time_sec}"
    msg = f"{access_token};{token_payment};{sig_time_sec};{package_code};".encode("utf-8")
    return hmac.new(key_str.encode("utf-8"), msg, hashlib.sha512).hexdigest()

def make_x_signature_loyalty(sig_time_sec, package_code, token_confirmation, path):
    key_str = f"{X_API_BASE_SECRET};{sig_time_sec}#ae-hei_9Tee6he+Ik3Gais5=;POST;{path};{sig_time_sec}"
    msg = f"{token_confirmation};{sig_time_sec};{package_code};".encode("utf-8")
    return hmac.new(key_str.encode("utf-8"), msg, hashlib.sha512).hexdigest()

def decrypt_circle_msisdn(encrypted_msisdn_b64: str) -> str:
    iv_ascii = encrypted_msisdn_b64[-16:]
    b64_part = encrypted_msisdn_b64[:-16]
    key = ENCRYPTED_FIELD_KEY.encode('ascii')
    iv = iv_ascii.encode('ascii')
    padding = len(b64_part) % 4
    if padding:
        b64_part += '=' * (4 - padding)
    try:
        ct = base64.urlsafe_b64decode(b64_part)
        return _aes_decrypt_cbc(key, iv, ct).decode('utf-8')
    except Exception:
        return ""

def encrypt_circle_msisdn(msisdn: str) -> str:
    key = ENCRYPTED_FIELD_KEY.encode('ascii')
    iv_ascii = os.urandom(8).hex()
    iv = iv_ascii.encode('ascii')
    ct = _aes_encrypt_cbc(key, iv, msisdn.encode('utf-8'))
    return base64.urlsafe_b64encode(ct).decode('ascii') + iv_ascii

def make_x_signature_bounty_allotment(sig_time_sec, package_code,
                                       token_confirmation, path, destination_msisdn):
    key_str = f"{X_API_BASE_SECRET};{sig_time_sec}#ae-hei_9Tee6he+Ik3Gais5=;{destination_msisdn};POST;{path};{sig_time_sec}"
    msg = f"{token_confirmation};{sig_time_sec};{destination_msisdn};{package_code};".encode("utf-8")
    return hmac.new(key_str.encode("utf-8"), msg, hashlib.sha512).hexdigest()

def make_x_signature_basic(method, path, sig_time_sec):
    key_str = f"{X_API_BASE_SECRET};{method};{path};{sig_time_sec}"
    msg = f"{sig_time_sec};en;".encode("utf-8")
    return hmac.new(key_str.encode("utf-8"), msg, hashlib.sha512).hexdigest()
