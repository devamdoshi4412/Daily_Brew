from __future__ import annotations

import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def generate(seed: int = 20261211) -> tuple[int, int]:
    """Deterministically generate 1,000 orders and 80 tickets CSV fixtures."""
    DATA.mkdir(exist_ok=True)
    random.seed(seed)
    names = ["Asha R", "Rohit K", "Meera S", "Kabir P", "Isha M", "Arjun D", "Neha V", "Vivaan T", "Sara J", "Dev P"]
    phones = [f"987650{n:04d}" for n in range(1, 151)]
    phone_to_name = {phone: random.choice(names) for phone in phones}
    # Preserve canonical customer identities for the supplied sample phone numbers.
    phone_to_name["9876500011"] = "Asha R"
    phone_to_name["9876500022"] = "Rohit K"
    phone_to_name["9876500033"] = "Meera S"

    pincodes = ["560034", "400050", "110017", "380015", "411001", "600042", "700091", "500081"]
    products = ["Cold Brew 6-pack x1", "Beans 250g x2", "Instant Coffee x3", "Classic Cold Brew x2", "Hazelnut Cold Brew x1"]
    statuses = ["packed", "shipped", "delivered", "returned"]
    couriers = ["Delhivery", "BlueDart", "DTDC", "Ecom Express"]
    now = datetime(2026, 12, 11, 9, 0, 0)

    orders = []
    for i in range(1000):
        created = now - timedelta(days=random.randint(0, 35), hours=random.randint(0, 23), minutes=random.randint(0, 59))
        status = random.choices(statuses, weights=[18, 27, 48, 7])[0]
        courier = random.choice(couriers) if status in ("shipped", "delivered", "returned") else ""
        awb = (courier[:2].upper() + str(700000 + i)) if courier else ""
        phone = random.choice(phones)
        orders.append(
            {
                "order_id": f"DB{10235 + i}",
                "customer_phone": phone,
                "customer_name": phone_to_name[phone],
                "created_at": created.isoformat(timespec="seconds"),
                "status": status,
                "courier": courier,
                "awb": awb,
                "pincode": random.choice(pincodes),
                "items": random.choice(products),
                "total": random.choice([540, 798, 747, 1080, 399]),
            }
        )

    # Include the assignment's supplied sample rows exactly as recognizable fixtures.
    orders[:4] = [
        {"order_id": "DB10231", "customer_phone": "9876500011", "customer_name": "Asha R", "created_at": "2026-11-20T10:12:00", "status": "shipped", "courier": "Delhivery", "awb": "DL883201", "pincode": "560034", "items": "Cold Brew 6-pack x1", "total": 540},
        {"order_id": "DB10232", "customer_phone": "9876500022", "customer_name": "Rohit K", "created_at": "2026-11-21T14:40:00", "status": "delivered", "courier": "BlueDart", "awb": "BD772110", "pincode": "400050", "items": "Beans 250g x2", "total": 798},
        {"order_id": "DB10233", "customer_phone": "9876500011", "customer_name": "Asha R", "created_at": "2026-11-25T09:05:00", "status": "packed", "courier": "", "awb": "", "pincode": "560034", "items": "Instant Coffee x3", "total": 747},
        {"order_id": "DB10234", "customer_phone": "9876500033", "customer_name": "Meera S", "created_at": "2026-11-18T18:22:00", "status": "returned", "courier": "Delhivery", "awb": "DL883355", "pincode": "110017", "items": "Cold Brew 6-pack x1", "total": 540},
    ]
    with (DATA / "orders.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(orders[0]))
        w.writeheader()
        w.writerows(orders)

    tickets = [
        {"ticket_id": "T501", "customer_phone": "9876500011", "created_at": "2026-11-26T11:00:00", "channel": "whatsapp", "message": "where is my order??", "status": "open"},
        {"ticket_id": "T502", "customer_phone": "9876500033", "created_at": "2026-11-26T12:30:00", "channel": "email", "message": "I never got my coffee, refund please", "status": "open"},
    ]
    for i in range(3, 81):
        tickets.append(
            {
                "ticket_id": f"T{501 + i}",
                "customer_phone": random.choice(phones),
                "created_at": (now - timedelta(days=random.randint(0, 20))).isoformat(timespec="minutes"),
                "channel": random.choice(["whatsapp", "email", "web"]),
                "message": random.choice(["Please share my tracking update", "My parcel is delayed", "I need help with my order"]),
                "status": random.choice(["open", "open", "closed"]),
            }
        )
    with (DATA / "tickets.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(tickets[0]))
        w.writeheader()
        w.writerows(tickets)

    print(f"Generated {len(orders)} orders and {len(tickets)} tickets in {DATA}")
    return len(orders), len(tickets)


if __name__ == "__main__":
    generate()
