"""Builds docs/media/architecture.svg, the system diagram in the README.

Edit the layout here and re-run:  python3 docs/media/architecture.py
(stdlib only). Hand-drawn SVG rather than Mermaid so it can show real
devices, the cloud and the other stores; it renders on GitHub as an image.
"""
from pathlib import Path

OUT = Path(__file__).resolve().parent / "architecture.svg"
W, H = 1280, 1030
GREEN, CB_RED, INK, MUTED = "#00704A", "#EA2328", "#1d2733", "#5b6672"
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"

parts: list[str] = []
add = parts.append


def text(x, y, s, size=13, weight=400, fill=INK, anchor="start", extra=""):
    add(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}" '
        f'text-anchor="{anchor}" {extra}>{s}</text>')


def card(x, y, w, h, fill="#fff", stroke="#d5dde3", rx=12, extra=""):
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" {extra}/>')


def pill(x, y, label, fill, color, size=10.5):
    w = 7 + len(label) * size * 0.58
    add(f'<rect x="{x}" y="{y}" width="{w:.0f}" height="19" rx="9.5" fill="{fill}"/>')
    text(x + w / 2, y + 13.2, label, size, 500, color, "middle",
         'font-family="SFMono-Regular, Menlo, Consolas, monospace"')
    return w


def cylinder(cx, cy, w, h, fill, stroke):
    rx, ry = w / 2, h * 0.16
    add(f'<path d="M{cx-rx},{cy-h/2+ry} v{h-2*ry} a{rx},{ry} 0 0 0 {w},0 v{-(h-2*ry)}" fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>')
    add(f'<ellipse cx="{cx}" cy="{cy-h/2+ry}" rx="{rx}" ry="{ry}" fill="#fff" stroke="{stroke}" stroke-width="1.5"/>')
    add(f'<path d="M{cx-rx},{cy} a{rx},{ry} 0 0 0 {w},0" fill="none" stroke="{stroke}" stroke-width="1.2" opacity=".6"/>')


# ---------------------------------------------------------------- devices
def screen(x, y, w, h):
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5" fill="#26303b"/>')
    add(f'<rect x="{x+4}" y="{y+4}" width="{w-8}" height="{h-8}" rx="2" fill="#f4f7f5"/>')


def dev_register(cx, cy):
    screen(cx - 38, cy - 34, 62, 44)
    for i in range(3):
        for j in range(2):
            col = ["#b8d8c8", "#e9c9a5", "#c9d5e6"][i]
            add(f'<rect x="{cx-31+i*17}" y="{cy-27+j*17}" width="14" height="13" rx="2" fill="{col}"/>')
    add(f'<path d="M{cx-12},{cy+10} h10 l5,14 h-20 z" fill="#3a4551"/>')
    add(f'<rect x="{cx-22}" y="{cy+23}" width="40" height="5" rx="2.5" fill="#3a4551"/>')
    # card reader
    add(f'<rect x="{cx+30}" y="{cy-2}" width="16" height="28" rx="3" fill="#3a4551"/>')
    add(f'<rect x="{cx+33}" y="{cy+1}" width="10" height="8" rx="1" fill="#9fd3bd"/>')
    for k in range(3):
        add(f'<circle cx="{cx+38}" cy="{cy+14+k*4}" r="1.2" fill="#c7d0d8"/>')


def dev_label(cx, cy):
    # label coming out
    add(f'<rect x="{cx-17}" y="{cy-34}" width="34" height="26" rx="2" fill="#fff" stroke="#c5cdd4"/>')
    for k, wd in enumerate([3, 1, 2, 1, 3, 2, 1, 3, 1, 2]):
        add(f'<rect x="{cx-13+k*2.7}" y="{cy-30}" width="{wd*0.7:.1f}" height="9" fill="#26303b"/>')
    add(f'<rect x="{cx-13}" y="{cy-17}" width="20" height="2.5" rx="1" fill="#9aa5af"/>')
    add(f'<rect x="{cx-13}" y="{cy-12}" width="14" height="2.5" rx="1" fill="#9aa5af"/>')
    # printer body
    add(f'<rect x="{cx-36}" y="{cy-10}" width="72" height="36" rx="8" fill="#3a4551"/>')
    add(f'<rect x="{cx-22}" y="{cy-10}" width="44" height="4" rx="2" fill="#1d252e"/>')
    add(f'<circle cx="{cx+24}" cy="{cy+12}" r="3" fill="#3ddc97"/>')
    add(f'<rect x="{cx-26}" y="{cy+9}" width="30" height="5" rx="2.5" fill="#566270"/>')


def dev_kds(cx, cy, accent):
    screen(cx - 45, cy - 30, 90, 56)
    for i in range(3):
        x = cx - 39 + i * 27
        add(f'<rect x="{x}" y="{cy-24}" width="24" height="44" rx="2" fill="#fff" stroke="#dbe2e7"/>')
        add(f'<rect x="{x}" y="{cy-24}" width="24" height="7" rx="2" fill="{accent}"/>')
        for k in range(3):
            add(f'<rect x="{x+3}" y="{cy-13+k*7}" width="{18-k*4}" height="3" rx="1.5" fill="#b9c2ca"/>')
    add(f'<rect x="{cx-4}" y="{cy+26}" width="8" height="6" fill="#3a4551"/>')


def dev_pickup(cx, cy):
    screen(cx - 50, cy - 32, 100, 58)
    text(cx - 40, cy - 14, "READY", 9, 700, GREEN, extra='letter-spacing="1"')
    for k, wd in enumerate([46, 36, 52]):
        add(f'<circle cx="{cx-38}" cy="{cy-3+k*9}" r="2.5" fill="{GREEN}"/>')
        add(f'<rect x="{cx-32}" y="{cy-5+k*9}" width="{wd}" height="4" rx="2" fill="#c2cbd2"/>')
    add(f'<rect x="{cx-22}" y="{cy+26}" width="44" height="4" rx="2" fill="#3a4551"/>')


def dev_manager(cx, cy):
    add(f'<rect x="{cx-38}" y="{cy-32}" width="76" height="48" rx="5" fill="#26303b"/>')
    add(f'<rect x="{cx-34}" y="{cy-28}" width="68" height="40" rx="2" fill="#f4f7f5"/>')
    for k, hgt in enumerate([12, 20, 15, 27, 22]):
        add(f'<rect x="{cx-27+k*11}" y="{cy+8-hgt}" width="7" height="{hgt}" rx="1" fill="{GREEN}" opacity="{0.55+k*0.09:.2f}"/>')
    add(f'<path d="M{cx-48},{cy+17} h96 l-6,9 h-84 z" fill="#3a4551"/>')


# ---------------------------------------------------------------- background
add(f'<rect width="{W}" height="{H}" rx="20" fill="#ffffff"/>')

# ============ CAPELLA (top) ============
card(20, 20, 880, 250, "#eef4fb", "#c3d4e8", 18)
cx0, cy0 = 42, 34
add(f'<path d="M{cx0+8},{cy0+26} a9,9 0 0 1 1,-18 a12,12 0 0 1 22,-4 a9,9 0 0 1 9,13 a6,6 0 0 1 -2,9 z" fill="#2a7de1"/>')
text(86, 54, "Couchbase Capella", 17, 700)
text(254, 54, "cloud · system of record for every store", 12, 400, MUTED)

# App Services (left, directly above the store)
card(44, 74, 470, 176, "#fff", "#e3c3c4", 12)
ax, ay = 86, 114
add(f'<circle cx="{ax}" cy="{ay}" r="21" fill="#fdecec" stroke="{CB_RED}" stroke-width="1.5"/>')
add(f'<path d="M{ax-10},{ay-3} a11,11 0 0 1 19,-6 M{ax+9},{ay-13} v5 h-5" fill="none" stroke="{CB_RED}" stroke-width="2.2" stroke-linecap="round"/>')
add(f'<path d="M{ax+10},{ay+3} a11,11 0 0 1 -19,6 M{ax-9},{ay+13} v-5 h5" fill="none" stroke="{CB_RED}" stroke-width="2.2" stroke-linecap="round"/>')
text(122, 108, "App Services", 15, 700)
text(122, 127, "App Endpoint  pos", 12, 400, MUTED)
text(64, 162, "sync functions route every document to channels:", 11.5, 500, INK)
xx = 64
for ch in ["store-10492", "store-10492-espresso", "store-10492-warming"]:
    xx += pill(xx, 174, ch, "#e5f1ea", "#0b5a3c") + 6
xx = 64
for ch, f, c in [("store-10492-staff", "#e5f1ea", "#0b5a3c"), ("public-menu", "#e6eefa", "#1d4f91"),
                 ("user-{customerId}", "#f1ebf8", "#5b3a8c"), ("store-20873 …", "#eef0f2", "#7a8591")]:
    xx += pill(xx, 200, ch, f, c) + 6

# import arrow
add(f'<path d="M514,160 H556" stroke="{INK}" stroke-width="2" marker-start="url(#arr)" marker-end="url(#arr)"/>')
text(535, 150, "import", 10.5, 500, MUTED, "middle")

# cluster (right)
card(558, 74, 318, 176, "#fff", "#e3c3c4", 12)
for k in range(3):
    cylinder(604 + k * 40, 124, 30, 40, "#fdecec", CB_RED)
text(582, 180, "Capella cluster", 15, 700)
text(582, 199, "bucket  brew  ·  scope  pos  ·  8 collections", 12, 400, MUTED)
text(582, 217, "every store's data, indexes, SQL++", 12, 400, MUTED)
text(582, 235, "provisioned and seeded by admin tooling", 11, 400, MUTED)

# ============ ADMIN TOOLING (top right) ============
card(930, 20, 330, 250, "#fafbfc", "#d5dde3", 14)
tx, ty = 954, 44
add(f'<rect x="{tx}" y="{ty}" width="86" height="64" rx="7" fill="#26303b"/>')
add(f'<circle cx="{tx+8}" cy="{ty+8}" r="2.4" fill="#ff5f56"/><circle cx="{tx+16}" cy="{ty+8}" r="2.4" fill="#ffbd2e"/><circle cx="{tx+24}" cy="{ty+8}" r="2.4" fill="#27c93f"/>')
text(tx + 8, ty + 32, "$ make seed", 10, 600, "#3ddc97", extra='font-family="Menlo, monospace"')
add(f'<rect x="{tx+8}" y="{ty+41}" width="52" height="3.5" rx="1.7" fill="#6b7785"/>')
add(f'<rect x="{tx+8}" y="{ty+50}" width="34" height="3.5" rx="1.7" fill="#6b7785"/>')
text(954, 140, "Admin tooling", 15, 700)
text(954, 159, "Makefile + Python scripts", 12, 400, MUTED)
text(954, 176, "Couchbase Server SDK", 12, 400, MUTED)
text(954, 202, "provision · seed · simulate traffic", 11, 400, MUTED)
text(954, 218, "connection + sync health checks", 11, 400, MUTED)
text(954, 240, "never on the live request path", 11, 600, INK)
add(f'<path d="M930,160 H880" stroke="{INK}" stroke-width="2" marker-end="url(#arr)"/>')

# ============ REPLICATION (cloud <-> store) ============
add(f'<path d="M250,252 V352" fill="none" stroke="{GREEN}" stroke-width="4" '
    f'marker-start="url(#arrG)" marker-end="url(#arrG)" class="sync"/>')
card(40, 272, 196, 60, "#fff", "#c9dcd1", 10)
text(52, 292, "continuous two-way sync", 12, 700, GREEN)
text(52, 309, "WSS · store 10492's channels", 11, 400, MUTED)
text(52, 325, "queues offline, then resumes", 11, 400, MUTED)

# other stores: dashed bus up into App Services
add(f'<path d="M1095,400 V300 H440 V252" fill="none" stroke="#9aa7b4" stroke-width="2.5" '
    f'marker-end="url(#arrM)" class="sync"/>')
add(f'<path d="M1095,400 V300" fill="none" stroke="#9aa7b4" stroke-width="2.5" marker-start="url(#arrM)"/>')

# ============ STORE ============
card(20, 346, 880, 664, "#f3f8f5", "#c9dcd1", 18)
sx, sy = 44, 364
add(f'<path d="M{sx},{sy+8} l4,-8 h24 l4,8 z" fill="{GREEN}"/>')
add(f'<rect x="{sx+2}" y="{sy+8}" width="28" height="18" fill="#fff" stroke="{GREEN}" stroke-width="2"/>')
add(f'<rect x="{sx+12}" y="{sy+14}" width="8" height="12" fill="{GREEN}"/>')
text(86, 378, "Store 10492", 17, 700)
text(86, 395, "in-store network (LAN) · keeps working without internet", 12, 400, MUTED)

# Edge Server
card(44, 414, 832, 170, "#fff", "#e3c3c4", 14)
add(f'<rect x="44" y="414" width="7" height="170" rx="3" fill="{CB_RED}"/>')
cylinder(96, 458, 44, 50, "#fdecec", CB_RED)
text(134, 450, "Couchbase Edge Server", 17, 700)
text(134, 469, "local database  store  ·  scope  pos  ·  Docker  :59840", 12, 400, MUTED)
cols = ["stores", "menu_items", "modifiers", "employees",
        "customers", "orders", "order_status_events", "stock_levels"]
xx = 74
for c in cols:
    xx += pill(xx, 500, c, "#f6e3e3", "#a3161b") + 7
add(f'<path d="M74,534 H852" stroke="#eee3e3"/>')
text(74, 556, "users.json — each device's read / write access per collection", 11.5, 500, INK)
text(74, 573, "e.g. Label Station: read orders, write status events only", 11, 400, MUTED)

add(f'<path d="M460,632 V588" stroke="{INK}" stroke-width="2" marker-end="url(#arr)"/>')

# proxy
card(255, 634, 410, 58, "#fff", "#d5dde3", 12)
lx, ly = 277, 648
add(f'<rect x="{lx}" y="{ly+11}" width="22" height="17" rx="3" fill="#2a7de1"/>')
add(f'<path d="M{lx+5},{ly+11} v-4 a6,6 0 0 1 12,0 v4" fill="none" stroke="#2a7de1" stroke-width="2.5"/>')
text(311, 659, "Caddy reverse proxy", 14, 600)
text(311, 677, ":8443  ·  TLS  ·  HTTP/2  ·  CORS headers", 11.5, 400, MUTED)
text(653, 668, "Docker", 10.5, 600, "#2a7de1", "end")

add(f'<path d="M460,734 V696" stroke="{INK}" stroke-width="2" marker-end="url(#arr)"/>')
text(474, 720, "HTTPS  ·  REST + SQL++ queries  ·  SSE live changes feed", 11, 500, MUTED)

text(44, 752, "DEVICES  ·  one React web app, one role per browser tab", 11, 700, GREEN, extra='letter-spacing=".6"')
devices = [
    ("Register", "orders · payment", dev_register),
    ("Label Station", "prints cup labels", dev_label),
    ("KDS · Espresso", "espresso bar · drinks", lambda cx, cy: dev_kds(cx, cy, GREEN)),
    ("KDS · Warming", "warming station · food", lambda cx, cy: dev_kds(cx, cy, "#d9822b")),
    ("Pickup Board", "ready for pickup", dev_pickup),
    ("Manager", "live sales dashboard", dev_manager),
]
for i, (name, sub, draw) in enumerate(devices):
    col, row = i % 3, i // 3
    x, y = 44 + col * 280, 764 + row * 122
    card(x, y, 272, 114)
    draw(x + 70, y + 57)
    text(x + 140, y + 52, name, 14, 600)
    text(x + 140, y + 71, sub, 11.5, 400, MUTED)

# ============ OTHER STORES (right) ============
for i, name in enumerate(["Store 10499", "Store 20873"]):
    y = 400 + i * 122
    card(930, y, 330, 106, "#f7f8f9", "#cfd6dc", 14, 'stroke-dasharray="5 4"')
    cylinder(972, y + 50, 30, 38, "#f1f3f5", "#9aa7b4")
    text(1002, y + 40, name, 14, 700, "#5b6672")
    text(1002, y + 58, "its own Edge Server + devices", 11, 400, MUTED)
    text(1002, y + 74, "syncs only its own channels", 11, 400, MUTED)
add(f'<path d="M1095,506 V522" stroke="#9aa7b4" stroke-width="2.5"/>')
text(1095, 660, "Each store is independent:", 12, 600, INK, "middle")
text(1095, 678, "an outage at one store", 11.5, 400, MUTED, "middle")
text(1095, 694, "never affects another", 11.5, 400, MUTED, "middle")

# ============ LEGEND ============
card(930, 764, 330, 246, "#fafbfc", "#d5dde3", 14)
text(954, 794, "LEGEND", 11, 700, MUTED, extra='letter-spacing=".8"')
add(f'<path d="M954,822 H1010" stroke="{GREEN}" stroke-width="4" class="sync"/>')
text(1024, 826, "Capella ⇄ Edge Server replication", 12, 400, INK)
add(f'<path d="M954,856 H1010" stroke="#9aa7b4" stroke-width="2.5" class="sync"/>')
text(1024, 860, "other stores' replication", 12, 400, INK)
add(f'<path d="M954,890 H1004" stroke="{INK}" stroke-width="2" marker-end="url(#arr)"/>')
text(1024, 894, "request / write", 12, 400, INK)
add(f'<rect x="954" y="914" width="56" height="22" rx="5" fill="#fff" stroke="#e3c3c4"/><rect x="954" y="914" width="5" height="22" rx="2" fill="{CB_RED}"/>')
text(1024, 930, "Couchbase product", 12, 400, INK)
add(f'<rect x="954" y="950" width="56" height="22" rx="5" fill="#f3f8f5" stroke="#c9dcd1"/>')
text(1024, 966, "runs in the store (LAN)", 12, 400, INK)
add(f'<rect x="954" y="980" width="56" height="18" rx="5" fill="#eef4fb" stroke="#c3d4e8"/>')
text(1024, 994, "runs in the cloud", 12, 400, INK)

defs = f'''<defs>
  <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{INK}"/></marker>
  <marker id="arrG" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{GREEN}"/></marker>
  <marker id="arrM" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#9aa7b4"/></marker>
  <style>
    .sync {{ stroke-dasharray: 10 7; animation: flow 1.4s linear infinite; }}
    @keyframes flow {{ to {{ stroke-dashoffset: -34; }} }}
    @media (prefers-reduced-motion: reduce) {{ .sync {{ animation: none; }} }}
  </style>
</defs>'''

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
       f'font-family="{FONT}" role="img" aria-label="BrewPOS architecture: store devices talk to a local '
       f'Couchbase Edge Server through a Caddy proxy; Edge Server syncs store 10492\'s channels with '
       f'Capella App Services and the Capella cluster.">\n{defs}\n' + "\n".join(parts) + "\n</svg>\n")
OUT.write_text(svg)
print(OUT, len(svg) // 1024, "KB")
