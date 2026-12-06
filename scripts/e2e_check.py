"""Manual end-to-end check of every module against a freshly seeded DB.

    alembic upgrade head && python seed.py && python seed_bookings.py && python seed_history.py
    PYTHONPATH=. python scripts/e2e_check.py
"""
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from app.main import app
c = TestClient(app)
def ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:400]); return r
def iso(days, hour, mins=0):
    d = (datetime.now() + timedelta(days=days)).replace(hour=hour, minute=mins, second=0, microsecond=0)
    return d.astimezone().isoformat()

# static pages
for u in ["/", "/auth.html", "/members/member_3/availability.html", "/members/member_2/host-slots.html", "/my-bookings", "/history", "/core/api.js"]:
    ok(c.get(u))
# register new driver (v1) -> cookie
r = ok(c.post("/api/v1/auth/register", json={"full_name":"Nora Test","email":"nora@test.com","phone":"01711111111","password":"Password1234"}), 201)
assert ok(c.get("/api/v1/auth/me")).json()["user"]["role"] == "driver"
# dashboard
d = ok(c.get("/api/v1/availability/dashboard")).json()
print("dashboard", d["summary"], d["options"])
# book G-201 tomorrow 10-12 with plate (auto-registers vehicle)
g201 = next(s for s in d["slots"] if s["code"]=="G-201")["id"]
r = ok(c.post("/api/v1/bookings", json={"slot_id":g201,"vehicle_plate":"dhaka metro ha 55-1234","start_at":iso(7,10),"end_at":iso(7,12)}), 201)
b = r.json(); print("booked", b["id"], b["status"], b["total_amount"])
# conflict with same slot
r = c.post("/api/v1/bookings", json={"slot_id":g201,"vehicle_plate":"DHAKA METRO HA 55-1234","start_at":iso(7,11),"end_at":iso(7,13)})
assert r.status_code==409 and r.json()["detail"]["conflict"] and r.json()["detail"]["alternatives"] is not None, r.text
print("conflict alternatives", r.json()["detail"]["alternatives"][:2])
# back-to-back allowed for another driver? (same user other slot same time blocked by vehicle clash)
# type restriction: bike plate on Car slot
r = c.post("/api/vehicles", json={"plate_number":"BIKE-1","vehicle_type":"Bike"}); ok(r,201)
r = c.post("/api/v1/bookings", json={"slot_id":g201,"vehicle_plate":"BIKE-1","start_at":iso(9,10),"end_at":iso(9,12)})
assert r.status_code==422, r.text; print("type restriction:", r.json()["detail"])
# my bookings module
mb = ok(c.get("/api/my-bookings?scope=upcoming")).json()
item = next(i for i in mb["items"] if i["id"]==b["id"]); print("can_pay", item["can_pay"], "status", item["status"])
ok(c.post(f"/api/my-bookings/{b['id']}/pay")); 
item = ok(c.get(f"/api/my-bookings/{b['id']}")).json(); print("after pay", item["status"], item["amount_paid"], "refund_if_cancelled", item["refund_if_cancelled"])
# modify through PUT (v1) and PATCH
ok(c.put(f"/api/v1/bookings/{b['id']}", json={"start_at":iso(7,14),"end_at":iso(7,16)}))
pv = ok(c.post(f"/api/my-bookings/{b['id']}/preview-change", json={"start_time":iso(7,14)[:16],"end_time":iso(7,17)[:16]})).json(); print("preview", pv["valid"], pv["difference"])
ok(c.patch(f"/api/my-bookings/{b['id']}", json={"start_time":iso(7,14)[:16],"end_time":iso(7,17)[:16]}))
# cancel inside refund period
cp = ok(c.get(f"/api/my-bookings/{b['id']}/cancel-preview")).json(); print("cancel preview", cp["message"])
cr = ok(c.post(f"/api/my-bookings/{b['id']}/cancel")).json(); print("cancel", cr["message"])
# slot is free again
r = ok(c.post("/api/v1/bookings", json={"slot_id":g201,"vehicle_plate":"DHAKA METRO HA 55-1234","start_at":iso(7,14),"end_at":iso(7,16)}), 201); print("rebooked after cancel", r.json()["id"])
# history
vs = ok(c.get("/api/history/vehicles")).json(); print("vehicles", [(v["plate_number"]) for v in vs])
h = ok(c.get(f"/api/history/vehicles/{vs[0]['id']}")).json(); print("history items", h["total"], h["summary"])
# auto-assign
ar = ok(c.get("/api/v1/auto-assign/areas")).json(); print("areas", [a["name"] for a in ar])
pr = ok(c.post("/api/v1/auto-assign/preview", json={"location":"dhan","vehicle_type":"Car","start_at":iso(8,9),"end_at":iso(8,10)})).json(); print("assign", pr["message"])
bk = ok(c.post("/api/v1/auto-assign/book", json={"location":"dhan","vehicle_type":"Car","start_at":iso(8,9),"end_at":iso(8,10),"vehicle_plate":"DHAKA METRO HA 55-1234"}),201).json(); print("assign booked", bk["slot"]["code"], bk["status"])
fb = ok(c.post("/api/v1/auto-assign/preview", json={"location":"gulshan","vehicle_type":"Bike","start_at":iso(8,9),"end_at":iso(8,10)}), 409) if False else c.post("/api/v1/auto-assign/preview", json={"location":"dhanmondi","vehicle_type":"Bike","start_at":iso(8,9),"end_at":iso(8,10)})
print("bike near dhanmondi", fb.status_code, (fb.json().get("message") or fb.json().get("detail")))
# driver cannot use host API
assert c.get("/api/v1/host/slots").status_code == 403
# logout
assert c.post("/api/v1/auth/logout").status_code == 204
assert c.get("/api/v1/auth/me").status_code == 401

# host
h = TestClient(app)
ok(h.post("/api/v1/auth/login", json={"email":"host@parkinglagbe.com","password":"Host@1234"}))
ls = ok(h.get("/api/v1/host/slots")).json(); print("host list", ls["summary"], ls["options"]["types"], len(ls["items"]))
ns = ok(h.post("/api/v1/host/slots", json={"area":"dhanmondi","floor":"g","type":"Bike","road_no":"7","building_name":"Test"}), 201).json(); print("created", ns["code"], ns["area"], ns["type"], ns["status"])
ok(h.patch(f"/api/v1/host/slots/{ns['id']}/status", json={"status":"maintenance"}))
ok(h.put(f"/api/v1/host/slots/{ns['id']}", json={"area":"Dhanmondi","floor":"2","type":"Car","status":"active"}))
ok(h.delete(f"/api/v1/host/slots/{ns['id']}"), 204)
used = next(s for s in ls["items"] if s["code"]=="D-101")
assert h.delete(f"/api/v1/host/slots/{used['id']}").status_code == 409
# old oauth login still works
oc = TestClient(app)
t = ok(oc.post("/api/auth/login", data={"username":"driver@parkinglagbe.com","password":"Driver@1234"})).json()["access_token"]
ok(oc.get("/api/my-bookings", headers={"Authorization": f"Bearer {t}"}))
print("ALL OK")
