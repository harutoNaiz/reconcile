"""Send one signed Razorpay test-mode event to a deployed service, twice, to check signature and idempotency.

    RECONCILE_URL=https://... RAZORPAY_WEBHOOK_SECRET=... python scripts/post_test_webhook.py

Expected: 200 {"outcome": ...} the first time and a duplicate outcome the second time. The payment has no known
invoice, so it lands in suspense; that is harmless test data.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from reconcile import gateway


def post(url, body, sig, event_id):
    req = urllib.request.Request(url + "/webhooks/razorpay", data=body, method="POST", headers={
        "X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": event_id, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def main():
    url = os.environ["RECONCILE_URL"].rstrip("/")
    secret = os.environ["RAZORPAY_WEBHOOK_SECRET"]
    stamp = int(time.time())
    event_id = f"evt_deploycheck_{stamp}"
    body = json.dumps(gateway.payment_event(f"pay_deploycheck_{stamp}", 100, None)).encode()
    sig = gateway.sign(body, secret)
    for label, s in (("first delivery", sig), ("duplicate", sig), ("bad signature", "0" * 64)):
        print(label, *post(url, body, s, event_id))


if __name__ == "__main__":
    sys.exit(main())
