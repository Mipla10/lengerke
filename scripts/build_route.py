#!/usr/bin/env python3
"""Lee el GPX completo de la Expedición Caminos de Lengerke y genera data/route.json.

Un solo track (Los Santos → Zapatoca). Calcula, sobre la elevación suavizada:
distancia, D+, D−, altura mín/máx, pendiente cada ~50 m y, por etapa, la
pendiente máxima sostenida y una dificultad. Agrega los pueblos (ubicados en
el punto del track más cercano) y los datos del itinerario.

Uso: python3 scripts/build_route.py   (sólo librería estándar)
"""
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GPX = ROOT / "gpx/lengerke-completo.gpx"
NS = {"g": "http://www.topografix.com/GPX/1/1"}

STEP_M = 50            # remuestreo de la traza
SMOOTH_M = 250         # ventana del promedio móvil de la elevación
GRADE_WIN_M = 200      # ventana para calcular la pendiente
HYSTERESIS_M = 3.0     # umbral para contar subida/bajada

# Pendiente (valor absoluto, %) → clase de dificultad
GRADE_CLASSES = [
    {"max": 8, "label": "Suave", "range": "< 8 %", "color": "#3ddc84"},
    {"max": 15, "label": "Moderada", "range": "8–15 %", "color": "#ffd23d"},
    {"max": 25, "label": "Fuerte", "range": "15–25 %", "color": "#ff8a3d"},
    {"max": 999, "label": "Muy fuerte", "range": "> 25 %", "color": "#ff3d5a"},
]

# Coordenadas aproximadas (lat, lon); se usa el punto del track más cercano.
VILLANUEVA = (6.672146, -73.174005)   # camping del día 1
BARICHARA = (6.6354, -73.2234)
GUANE = (6.678214, -73.240098)
BUCARAMANGA = (7.1193, -73.1227)

STAGES = [
    {"day": 1, "title": "Los Santos → Jordán → Villanueva",
     "end": VILLANUEVA, "time": "7–8 h", "night": "Camping en Villanueva",
     "plan": "Salir a las 5:00 a.m. con frontal. Llegar a Jordán hacia las 8, "
             "piscina, almuerzo liviano y descanso. Arrancar la subida a más "
             "tardar a las 2:30 p.m.",
     "note": "Bajada fuerte al fondo del cañón del Chicamocha y subida larga y "
             "expuesta al sol. Es el día más caliente."},
    {"day": 2, "title": "Villanueva → Barichara",
     "end": BARICHARA, "time": "2,5–3 h", "night": "Hotel en Barichara (2 noches)",
     "plan": "Etapa corta por la meseta. Día 3 libre en Barichara para "
             "recuperar piernas.",
     "note": "Terreno ondulado y tranquilo."},
    {"day": 4, "title": "Barichara → Guane → Zapatoca",
     "end": None, "time": "10–12 h", "night": "Camping en Zapatoca",
     "plan": "Salir a media mañana a Guane y pasar ahí las horas de calor. "
             "Bajar al río Suárez hacia las 2–3 p.m. con luz; el final de la "
             "subida a Zapatoca se hace de noche con frontal.",
     "note": "La etapa más dura: bajada al río Suárez y ~1.300 m de subida "
             "casi continua hasta Zapatoca."},
]
EXTRA_DAYS = [
    {"day": 3, "title": "Descanso en Barichara", "note": "Sin caminata."},
    {"day": 5, "title": "Betulia y regreso", "note": "Bus a Bucaramanga (~70 km). Sin track."},
]


def haversine(a, b):
    r = 6371008.8
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = (math.sin((la2 - la1) / 2) ** 2
         + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(h))


def read_gpx(path):
    root = ET.parse(path).getroot()
    pts = [(float(p.get("lat")), float(p.get("lon")), float(p.find("g:ele", NS).text))
           for p in root.iterfind(".//g:trkpt", NS) if p.find("g:ele", NS) is not None]
    meta = root.find("g:metadata", NS)
    author = meta.find("g:author", NS)
    credit = {
        "title": meta.findtext("g:name", "", NS),
        "author": author.findtext("g:name", "", NS),
        "author_url": author.find("g:link", NS).get("href"),
        "track_url": meta.find("g:link", NS).get("href"),
    }
    wpts = [{"name": w.findtext("g:name", "", NS), "lat": float(w.get("lat")),
             "lon": float(w.get("lon"))} for w in root.iterfind("g:wpt", NS)]
    return pts, credit, wpts


def resample(pts):
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + haversine(a, b))
    total = cum[-1]
    n = int(total // STEP_M) + 1
    xs = [min(k * STEP_M, total) for k in range(n)] + ([total] if total % STEP_M else [])
    out, j = [], 0
    for x in xs:
        while j < len(cum) - 2 and cum[j + 1] < x:
            j += 1
        span = cum[j + 1] - cum[j] or 1
        t = min(max((x - cum[j]) / span, 0), 1)
        out.append([x] + [pts[j][c] + t * (pts[j + 1][c] - pts[j][c]) for c in range(3)])
    return out  # [dist_m, lat, lon, ele]


def smooth(vals, half):
    return [sum(vals[max(0, i - half): i + half + 1]) / len(vals[max(0, i - half): i + half + 1])
            for i in range(len(vals))]


def gain_loss(ele):
    up = down = 0.0
    ref = ele[0]
    for e in ele[1:]:
        d = e - ref
        if d >= HYSTERESIS_M:
            up += d; ref = e
        elif d <= -HYSTERESIS_M:
            down -= d; ref = e
    return up, down


def nearest(rs, target):
    return min(range(len(rs)), key=lambda i: haversine((rs[i][1], rs[i][2]), target))


def difficulty(km, gain, max_grade):
    effort = km + gain / 100            # km-esfuerzo: 100 m de subida ≈ 1 km plano
    levels = ["Fácil", "Moderada", "Difícil", "Muy difícil"]
    lvl = 0 if effort < 12 else 1 if effort < 22 else 2 if effort < 35 else 3
    if max_grade > 25:
        lvl = min(lvl + 1, 3)
    return levels[lvl], round(effort, 1)


def main():
    pts, credit, wpts = read_gpx(GPX)
    rs = resample(pts)
    ele = smooth([r[3] for r in rs], int(SMOOTH_M / STEP_M / 2))
    w = int(GRADE_WIN_M / STEP_M / 2)
    grade = []
    for i in range(len(rs)):
        a, b = max(0, i - w), min(len(rs) - 1, i + w)
        dx = rs[b][0] - rs[a][0] or 1
        grade.append((ele[b] - ele[a]) / dx * 100)

    track = [[round(r[2], 5), round(r[1], 5), round(r[0] / 1000, 3), round(e), round(g, 1)]
             for r, e, g in zip(rs, ele, grade)]
    km_at = lambda i: track[i][2]

    # Cortes de etapa
    cuts = [0]
    for s in STAGES:
        cuts.append(nearest(rs, s["end"]) if s["end"] else len(rs) - 1)

    stages = []
    for s, a, b in zip(STAGES, cuts, cuts[1:]):
        e = ele[a: b + 1]
        g = grade[a: b + 1]
        up, down = gain_loss(e)
        dist = km_at(b) - km_at(a)
        mg = max(abs(x) for x in g)
        steep = sum(1 for x in g if abs(x) > 15) * STEP_M / 1000
        diff, effort = difficulty(dist, up, mg)
        stages.append({
            "day": s["day"], "title": s["title"], "time": s["time"],
            "night": s["night"], "plan": s["plan"], "note": s["note"],
            "i0": a, "i1": b, "km0": km_at(a), "km1": km_at(b),
            "distance_km": round(dist, 1),
            "gain_m": round(up / 10) * 10, "loss_m": round(down / 10) * 10,
            "min_ele_m": round(min(e)), "max_ele_m": round(max(e)),
            "max_grade": round(mg), "steep_km": round(steep, 1),
            "difficulty": diff, "effort_km": effort,
        })

    # Lugares
    s1, s4 = stages[0], stages[2]
    jordan = min(range(s1["i0"], s1["i1"] + 1), key=ele.__getitem__)
    ruedas = min(range(s4["i0"], s4["i1"] + 1), key=ele.__getitem__)
    top = max(range(len(ele)), key=ele.__getitem__)
    guane = nearest(rs, GUANE)

    def place(name, kind, i, note, label=True):
        return {"name": name, "type": kind, "lon": track[i][0], "lat": track[i][1],
                "km": round(km_at(i), 1), "ele": track[i][3], "note": note, "town": label}

    places = [
        place("Los Santos", "pueblo", 0, "Inicio del trekking"),
        place("Jordán", "pueblo", jordan, "Fondo del cañón del Chicamocha · el punto más caliente · recargar agua"),
        place("Villanueva", "camping", s1["i1"], "Camping · noche 1"),
        place("Barichara", "hotel", stages[1]["i1"], "Hotel · noches 2 y 3"),
        place("Guane", "pueblo", guane, "Recargar agua y descansar en las horas de calor"),
        place("Puente sobre el río Suárez", "clave", ruedas, "Punto más bajo de la ruta · cruzar con luz de día", False),
        place("Zapatoca", "camping", len(track) - 1, "Camping · noche 4 · fin del trekking"),
    ]
    if top != len(track) - 1:
        places.append(place("Punto más alto", "clave", top, "Llegando a Zapatoca", False))
    for wp in wpts:
        i = nearest(rs, (wp["lat"], wp["lon"]))
        if wp["name"].lower() == "fountain":
            places.append(place("Fuente de agua", "agua", i, "Marcada por el autor del track · confirmar en el camino", False))
        elif wp["name"].lower() == "summit":
            places.append(place("Alto antes de Villanueva", "clave", i, "Cima de la subida desde Jordán", False))
    places.sort(key=lambda p: p["km"])

    up, down = gain_loss(ele)
    summary = {
        "km": round(km_at(len(track) - 1), 1),
        "gain_m": round(up / 10) * 10, "loss_m": round(down / 10) * 10,
        "min_ele_m": round(min(ele)), "max_ele_m": round(max(ele)),
        "days": 5, "nights": 4,
    }

    out = {
        "generated_by": "scripts/build_route.py",
        "method": {"step_m": STEP_M, "smooth_m": SMOOTH_M, "grade_window_m": GRADE_WIN_M,
                   "hysteresis_m": HYSTERESIS_M},
        "summary": summary,
        "credit": credit,
        "grade_classes": GRADE_CLASSES,
        "stages": stages,
        "extra_days": EXTRA_DAYS,
        "places": places,
        "bucaramanga": [BUCARAMANGA[1], BUCARAMANGA[0]],
        "track": track,  # [lon, lat, km, ele, pendiente %]
    }
    (ROOT / "data").mkdir(exist_ok=True)
    payload = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    (ROOT / "data/route.json").write_text(payload)
    # Copia como script: permite abrir index.html con doble clic (file://).
    (ROOT / "data/route.js").write_text(f"window.ROUTE_DATA={payload};\n")

    print(summary, len(track), "pts")
    for s in stages:
        print(f"Día {s['day']}: km {s['km0']:.1f}–{s['km1']:.1f}  {s['distance_km']} km  "
              f"+{s['gain_m']} / -{s['loss_m']}  [{s['min_ele_m']}–{s['max_ele_m']}]  "
              f"máx {s['max_grade']} %  >15 %: {s['steep_km']} km  {s['difficulty']} ({s['effort_km']})")
    for p in places:
        print(f"  km {p['km']:>5}  {p['ele']:>5} m  {p['name']}")


if __name__ == "__main__":
    main()
