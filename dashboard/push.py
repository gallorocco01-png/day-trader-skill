"""Web Push from the VPS to the installed web app (phone and PC), no third-party bot.

The standard Web Push protocol: a VAPID key pair made on first use
(trader/state/vapid.pem), each browser's subscription saved in
trader/state/push.json, messages encrypted with RFC 8291 (aes128gcm) and
sent straight to the browser's push service (Google, Mozilla, Apple).
Needs the `cryptography` package (Debian/Ubuntu: apt install python3-cryptography).
"""

import base64
import datetime
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

KEY_PATH = "trader/state/vapid.pem"
SUBS_PATH = "trader/state/push.json"
# Apple rejects a mailto on a non-public domain like localhost: use a real https URL or address
CONTACT = os.environ.get("DASH_PUSH_CONTACT") or "https://github.com/gallorocco01-png/day-trader-skill"


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def available():
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


def _key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    if os.path.exists(KEY_PATH):
        with open(KEY_PATH, "rb") as fh:
            return serialization.load_pem_private_key(fh.read(), None)
    k = ec.generate_private_key(ec.SECP256R1())
    os.makedirs(os.path.dirname(KEY_PATH), exist_ok=True)
    with open(KEY_PATH, "wb") as fh:
        fh.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()))
    os.chmod(KEY_PATH, 0o600)
    return k


def _raw_pub(pub):
    from cryptography.hazmat.primitives import serialization
    return pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def public_key():
    """The VAPID public key the browser needs (base64url, uncompressed point)."""
    return _b64(_raw_pub(_key().public_key()))


def _vapid_header(endpoint):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    k = _key()
    u = urllib.parse.urlparse(endpoint)
    head = _b64(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    body = _b64(json.dumps({"aud": "%s://%s" % (u.scheme, u.netloc), "exp": int(time.time()) + 12 * 3600,
                            "sub": CONTACT}).encode())
    r, s = decode_dss_signature(k.sign(("%s.%s" % (head, body)).encode(), ec.ECDSA(hashes.SHA256())))
    jwt = "%s.%s.%s" % (head, body, _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big")))
    return "vapid t=%s, k=%s" % (jwt, _b64(_raw_pub(k.public_key())))


def encrypt(sub_keys, payload):
    """RFC 8291 aes128gcm body for one subscription's p256dh and auth keys."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    ua_pub_raw = _unb64(sub_keys["p256dh"])
    auth = _unb64(sub_keys["auth"])
    ua_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub_raw)
    eph = ec.generate_private_key(ec.SECP256R1())
    as_pub_raw = _raw_pub(eph.public_key())
    shared = eph.exchange(ec.ECDH(), ua_pub)
    ikm = HKDF(hashes.SHA256(), 32, auth, b"WebPush: info\x00" + ua_pub_raw + as_pub_raw).derive(shared)
    salt = os.urandom(16)
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    ct = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack(">IB", 4096, len(as_pub_raw)) + as_pub_raw + ct


def subscriptions():
    return (common.read_json(SUBS_PATH, {}) or {}).get("subs", [])


def subscribe(sub, label="", app="azioni"):
    if not isinstance(sub, dict) or not str(sub.get("endpoint", "")).startswith("https://") \
            or not (sub.get("keys") or {}).get("p256dh") or not (sub.get("keys") or {}).get("auth"):
        raise ValueError("iscrizione non valida")
    subs = [s for s in subscriptions() if s["endpoint"] != sub["endpoint"]]
    subs.append({"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"], "auth": sub["keys"]["auth"]},
                 "label": str(label)[:80], "app": "forex" if app == "forex" else "azioni", "added": common.iso_z(common.utcnow())})
    common.write_json(SUBS_PATH, {"subs": subs})
    return len(subs)


def send(title, body, url="/", tag=None, urgent=False, app="azioni", ttl=3600):
    """Push to the devices of one app: the stock dashboard ("azioni", also for subscriptions saved before the
    split) or the separate Forex app ("forex"). Drops subscriptions the push service says are gone."""
    if not available():
        return {"sent": 0, "errors": ["manca il pacchetto python3-cryptography"]}
    payload = json.dumps({"title": title, "body": body, "url": url, "tag": tag,
                          "icon": "/icon-forex-192.png" if app == "forex" else None}).encode()
    keep, sent, errors = [], 0, []
    for s in subscriptions():
        if (s.get("app") == "forex") != (app == "forex"):
            keep.append(s)
            continue
        try:
            data = encrypt(s["keys"], payload)
            req = urllib.request.Request(s["endpoint"], data=data, method="POST", headers={
                "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(int(ttl)),
                "Urgency": "high" if urgent else "normal", "Authorization": _vapid_header(s["endpoint"])})
            urllib.request.urlopen(req, timeout=15).read()
            sent += 1
            keep.append(s)
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                continue  # the browser unsubscribed: forget it
            errors.append("HTTP %d" % e.code)
            keep.append(s)
        except Exception as e:  # never let a notification stop the caller
            errors.append(str(e))
            keep.append(s)
    if len(keep) != len(subscriptions()):
        common.write_json(SUBS_PATH, {"subs": keep})
    _log(title, app, sent, errors)
    return {"sent": sent, "errors": errors}


LOG_PATH = "trader/state/pushlog.json"


def _log(title, app, sent, errors):
    """Every notification is written down (when, which app, how many devices accepted it): a missing one can be traced."""
    try:
        rows = (common.read_json(LOG_PATH, {"log": []}) or {"log": []}).get("log", [])
        rows.append({"at": common.iso_z(datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)),
                     "title": title[:80], "app": app, "sent": sent, "errors": errors[:3]})
        common.write_json(LOG_PATH, {"log": rows[-100:]})
    except Exception:  # the log must never stop a notification
        pass
