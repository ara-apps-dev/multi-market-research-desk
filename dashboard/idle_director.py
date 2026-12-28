"""Let the local Qwen model choose one bounded visual break."""

import json


ROLES = ("data", "zone", "entry", "qwen")
DESTINATIONS = ("coffee", "water", "snack", "stretch")


def choose_break(model, available_roles, recent):
    """Return one validated idle role and shared break-station destination."""
    available = [role for role in ROLES if role in set(available_roles)]
    if not available:
        return None
    recent_counts = {role: sum(item.get("role") == role for item in recent[-6:])
                     for role in available}
    least_served = min(recent_counts.values())
    available = [role for role in available if recent_counts[role] == least_served]
    schema = {
        "type": "object", "required": ["role", "destination"],
        "additionalProperties": False,
        "properties": {
            "role": {"type": "string", "enum": available},
            "destination": {"type": "string", "enum": list(DESTINATIONS)},
        },
    }
    recent_text = ", ".join(f"{item['role']}→{item['destination']}" for item in recent[-4:]) or "belum ada"
    response = model._request("/api/chat", {
        "model": model.model,
        "stream": False,
        "think": False,
        "keep_alive": "30s",
        "format": schema,
        "options": {"temperature": 0.45, "num_predict": 80},
        "messages": [
            {"role": "system", "content":
             "Kamu mengatur jeda visual kantor virtual. Pilih tepat satu karakter yang sedang siaga "
             "dan satu tempat: coffee, water, snack, atau stretch. Buat giliran terasa alami dan "
             "hindari kombinasi terbaru bila pilihan lain tersedia. Ini hanya animasi, bukan analisis "
             "pasar atau keputusan transaksi. Balas JSON sesuai schema."},
            {"role": "user", "content": json.dumps({
                "available_roles": available, "recent_breaks": recent_text,
            }, ensure_ascii=False)},
        ],
    })
    message = response.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise ValueError("Qwen tidak memberi rencana jeda dalam teks.")
    choice = json.loads(content)
    if (not isinstance(choice, dict) or set(choice) != {"role", "destination"}
            or choice["role"] not in available or choice["destination"] not in DESTINATIONS):
        raise ValueError("Pilihan jeda Qwen di luar batas dashboard.")
    return choice
